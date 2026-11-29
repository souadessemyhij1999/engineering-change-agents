"""The LangGraph workflow.

    requirements -> research -> risk -> planning -> reporting -> gate
        gate: needs a human?  no  -> finalize
                              yes -> human_review (interrupt) -> approve/reject -> finalize
                                                              -> request changes -> reporting (again)
    any step that fails on every strategy -> failed

Each agent node runs an ordered list of strategies through
`run_with_fallback` (retries, timeouts, fallbacks). The run-time context
(fault plan) is passed per run in `config["configurable"]`, not in the
checkpointed state.
"""
from __future__ import annotations

import operator
import time
import uuid
from collections.abc import Callable
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .agents import claude as C
from .agents import rules as R
from .config import get_settings
from .faults import NO_FAULTS, FaultPlan
from .resilience import StepFailed, run_with_fallback
from .schemas import ChangeRequest, Plan, Research, RiskAssessment
from .tools import LocalTools, MCPTools
from .tracing import Tracer

MAX_REVIEW_ROUNDS = 2


class State(TypedDict, total=False):
    run_id: str
    ecr: dict
    mode: str
    request: dict
    research: dict
    assessment: dict
    plan: dict
    report: dict
    review: dict
    review_round: int
    review_comment: str | None
    status: str                 # running | awaiting_review | approved | rejected | completed | failed
    error: str
    trace: Annotated[list, operator.add]
    strategies: Annotated[list, operator.add]     # [(node, strategy)] which strategy produced each output


def _ctx(config) -> tuple[FaultPlan, str, bool]:
    c = (config or {}).get("configurable", {})
    return c.get("faults", NO_FAULTS), c.get("mode") or get_settings().mode, c.get("resilience", True)


def _strategies(node: str, mode: str, tracer: Tracer, faults: FaultPlan,
                rule_fn: Callable[[MCPTools], Any], llm_fn: Callable[[MCPTools, Any], Any] | None) -> list:
    s = get_settings()
    out = []
    if mode == "llm" and llm_fn is not None:
        from .llm import LLMClient
        for label, model in (("claude:primary", s.primary_model), ("claude:fallback", s.fallback_model)):
            out.append((f"{label}:{model}",
                        lambda m=model: llm_fn(MCPTools(tracer, faults), LLMClient(m, tracer, faults))))
    out.append(("rules", lambda: rule_fn(MCPTools(tracer, faults))))
    # last resort: same rules, knowledge read directly because the MCP server keeps failing
    out.append(("rules:local-data", lambda: rule_fn(LocalTools(tracer, NO_FAULTS))))
    return out


def _agent_node(name: str, rule_fn, llm_fn, output_key: str, build):
    """Wrap an agent step: strategies, retries, a node span, and the outputs."""
    def node(state: State, config=None) -> dict:
        faults, mode, resilient = _ctx(config)
        tr = Tracer(state["run_id"], name)
        s = get_settings()
        try:
            with tr.span("node", name) as sp:
                strategies = _strategies(name, mode, tr, faults, lambda tools: rule_fn(state, tools),
                                         (lambda tools, llm: llm_fn(state, tools, llm)) if llm_fn else None)
                if not resilient:             # baseline for the reliability evaluation: one try, no fallback
                    strategies = strategies[:1]
                result, used = run_with_fallback(tr, strategies, retries=s.retries if resilient else 0,
                                                 timeout_s=s.node_timeout_s,
                                                 faults=faults, backoff_s=0.05 if faults.active else 0.5)
                sp["attrs"]["strategy"] = used
        except StepFailed as e:
            return {"status": "failed", "error": f"{name}: {e}", "trace": tr.spans}
        return {output_key: build(result), "trace": tr.spans, "strategies": [[name, used]]}
    node.__name__ = name
    return node


def _ecr(state):
    return state["ecr"]


def _req(state):
    return ChangeRequest.model_validate(state["request"])


def _res(state):
    return Research.model_validate(state["research"])


def _ra(state):
    return RiskAssessment.model_validate(state["assessment"])


def _plan(state):
    return Plan.model_validate(state["plan"])


dump = lambda m: m.model_dump()

requirements_node = _agent_node(
    "requirements", lambda st, t: R.requirements(_ecr(st), t), lambda st, t, llm: C.requirements(_ecr(st), t, llm),
    "request", dump)
research_node = _agent_node(
    "research", lambda st, t: R.research(_ecr(st), _req(st), t),
    lambda st, t, llm: C.research(_ecr(st), _req(st), t, llm), "research", dump)
risk_node = _agent_node(
    "risk", lambda st, t: R.risk(_ecr(st), _req(st), _res(st)),
    lambda st, t, llm: C.risk(_ecr(st), _req(st), _res(st), llm), "assessment", dump)
planning_node = _agent_node(
    "planning", lambda st, t: R.planning(_ecr(st), _req(st), _ra(st), t),
    lambda st, t, llm: C.planning(_ecr(st), _req(st), _ra(st), _res(st), t, llm), "plan", dump)
reporting_node = _agent_node(
    "reporting", lambda st, t: R.report(_ecr(st), _req(st), _res(st), _ra(st), _plan(st), t, st.get("review_comment")),
    lambda st, t, llm: C.report(_ecr(st), _req(st), _res(st), _ra(st), _plan(st), llm, st.get("review_comment")),
    "report", dump)


def gate(state: State) -> dict:
    """Decide whether a person has to look at this before it's released.
    The rule is checked here in code, on top of what the risk agent said,
    so a model that forgets to flag a Class A change can't skip the review."""
    ra, req = _ra(state), _req(state)
    reasons = list(ra.review_reasons)
    if ra.change_class == "A" and not any("Class A" in r for r in reasons):
        reasons.append("Class A change")
    if (req.cost_eur or 0) > get_settings().review_cost_threshold_eur and not any("cost" in r for r in reasons):
        reasons.append("cost above the review threshold")
    needs = ra.needs_human_review or bool(reasons)
    return {"assessment": {**state["assessment"], "needs_human_review": needs, "review_reasons": reasons},
            "status": "awaiting_review" if needs else "completed"}


def human_review(state: State) -> dict:
    """Pause the graph until a reviewer decides. The API resumes it with
    Command(resume={"decision": ..., "reviewer": ..., "comment": ...})."""
    t0 = time.time()
    decision = interrupt({"run_id": state["run_id"], "ecr_id": state["ecr"].get("id"),
                          "title": state["ecr"]["title"], "reasons": state["assessment"]["review_reasons"],
                          "recommendation": state["report"]["decision"], "report": state["report"]["markdown"]})
    d = decision if isinstance(decision, dict) else {"decision": str(decision)}
    review = {"decision": d.get("decision", "approve"), "reviewer": d.get("reviewer", "unknown"),
              "comment": d.get("comment", ""), "waited_s": round(time.time() - t0, 1)}
    span = {"id": uuid.uuid4().hex[:12], "run_id": state["run_id"], "node": "human_review",
            "kind": "review", "name": review["decision"], "start": time.time(), "duration_ms": 0.0, "status": "ok",
            "error": None, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "attrs": review}
    out = {"review": review, "review_round": state.get("review_round", 0) + 1, "trace": [span]}
    if review["decision"] == "request_changes":
        out["review_comment"] = review["comment"]
        out["status"] = "running"
    return out


def finalize(state: State) -> dict:
    review = state.get("review")
    if review:
        status = {"approve": "approved", "reject": "rejected"}.get(review["decision"], "approved")
    else:
        status = "completed"
    return {"status": status}


def failed(state: State) -> dict:
    return {"status": "failed"}


def _ok(next_node: str):
    return lambda s: "failed" if s.get("status") == "failed" else next_node


def _after_gate(s: State) -> str:
    return "human_review" if s["assessment"].get("needs_human_review") else "finalize"


def _after_review(s: State) -> str:
    if s["review"]["decision"] == "request_changes" and s.get("review_round", 0) <= MAX_REVIEW_ROUNDS:
        return "reporting"
    return "finalize"


def build_graph(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("requirements", requirements_node), ("research", research_node), ("risk", risk_node),
                     ("planning", planning_node), ("reporting", reporting_node), ("gate", gate),
                     ("human_review", human_review), ("finalize", finalize), ("failed", failed)]:
        g.add_node(name, fn)
    g.add_edge(START, "requirements")
    chain = ["requirements", "research", "risk", "planning", "reporting"]
    for a, b in zip(chain, chain[1:] + ["gate"]):
        g.add_conditional_edges(a, _ok(b), {b: b, "failed": "failed"})
    g.add_conditional_edges("gate", _after_gate, {"human_review": "human_review", "finalize": "finalize"})
    g.add_conditional_edges("human_review", _after_review, {"reporting": "reporting", "finalize": "finalize"})
    g.add_edge("finalize", END)
    g.add_edge("failed", END)
    return g.compile(checkpointer=checkpointer)
