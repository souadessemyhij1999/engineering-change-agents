"""Automated evaluation of the agents on the labelled change requests.

Every agent is scored against the gold labels in data/eval/change_requests.jsonl:

  requirements  part F1, change-type F1, cost exact
  research      recall of the guideline sections that the gold tasks come from
  risk          category precision / recall / F1, change class accuracy
  gate          human-review recall (a missed review is the worst error) and precision
  planning      task F1, valid dependency order
  reporting     decision accuracy, approval F1, citation validity
  end to end    completion, latency, tokens, cost, how often a fallback produced the output

The reliability evaluation runs the same set while injecting failures into
tool calls and agent steps, with and without the retry/fallback layer.
"""
from __future__ import annotations

import json
import re
import statistics
import uuid
from collections import Counter

from . import knowledge as kb
from .config import get_settings
from .faults import NO_FAULTS, FaultPlan
from .tracing import summarise


def load_ecrs() -> list[dict]:
    path = get_settings().path("data", "eval", "change_requests.jsonl")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def prf(pred, gold) -> dict:
    p, g = set(pred), set(gold)
    if not p and not g:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0}
    tp = len(p & g)
    prec = tp / len(p) if p else 0.0
    rec = tp / len(g) if g else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": prec, "recall": rec, "f1": f1}


def plan_valid(plan: dict) -> bool:
    """Every prerequisite that is in the plan comes first, and no cycles."""
    from .agents.rules import schedule
    from .schemas import Plan
    try:
        p = Plan.model_validate(plan)
        schedule(p.tasks)
    except Exception:
        return False
    return True


CITE_RE = re.compile(r"\[([a-z0-9-]+#[^\]]+)\]")


def citations_valid(markdown: str) -> float:
    ids = {s.id for s in kb.sections()}
    cites = CITE_RE.findall(markdown)
    return sum(c in ids for c in cites) / len(cites) if cites else 1.0


def score(ecr: dict, state: dict) -> dict:
    g = ecr["gold"]
    req = state.get("request") or {}
    res = state.get("research") or {}
    ra = state.get("assessment") or {}
    plan = state.get("plan") or {}
    rep = state.get("report") or {}
    m: dict = {"completed": float(state.get("status") not in ("failed", None) and bool(rep))}
    if not m["completed"]:
        return m
    m["parts_f1"] = prf(req.get("parts", []), g["parts"])["f1"]
    m["change_type_f1"] = prf(req.get("change_types", []), g["change_types"])["f1"]
    m["cost_exact"] = float(req.get("cost_eur") == g["cost_eur"] or (
        req.get("cost_eur") is not None and g["cost_eur"] is not None and abs(req["cost_eur"] - g["cost_eur"]) < 1))
    found = {e["id"] for e in res.get("evidence", [])}
    m["evidence_recall"] = prf(found, g["docs"])["recall"]
    m["evidence_count"] = float(len(found))
    r = prf([x["category"] for x in ra.get("risks", [])], g["risks"])
    m.update(risk_precision=r["precision"], risk_recall=r["recall"], risk_f1=r["f1"])
    m["class_correct"] = float(ra.get("change_class") == g["change_class"])
    m["review_pred"] = float(bool(ra.get("needs_human_review")))
    m["review_gold"] = float(g["needs_human_review"])
    t = prf([x["type"] for x in plan.get("tasks", [])], g["tasks"])
    m.update(task_precision=t["precision"], task_recall=t["recall"], task_f1=t["f1"])
    m["plan_valid"] = float(plan_valid(plan))
    m["plan_weeks"] = float(plan.get("total_weeks", 0))
    m["decision_correct"] = float(rep.get("decision") == g["decision"])
    m["approvals_f1"] = prf(rep.get("approvals", []), g["approvals"])["f1"]
    m["citations_valid"] = citations_valid(rep.get("markdown", ""))
    tot = summarise(state.get("trace", []))["total"]
    m["latency_s"] = sum(s["duration_ms"] for s in state.get("trace", []) if s["kind"] == "node") / 1e3
    m["cost_usd"] = tot["cost_usd"]
    m["tokens"] = float(tot["input_tokens"] + tot["output_tokens"])
    m["tool_calls"] = float(tot["tool_calls"])
    m["failed_attempts"] = float(sum(1 for s in state.get("trace", []) if s["kind"] == "attempt" and s["status"] == "error"))
    used = [u for _, u in state.get("strategies", [])]
    m["steps_on_fallback"] = float(sum(1 for u in used if "fallback" in u or u.startswith("rules")) if
                                   state.get("mode") == "llm" else sum(1 for u in used if u != "rules"))
    return m


def run_eval(mode: str = "offline", faults: FaultPlan = NO_FAULTS, resilience: bool = True, ids: list[str] | None = None,
             url: str | None = None, log=print, auto_review: str = "approve") -> dict:
    """Run every change request; when the graph stops for a human review,
    the automatic reviewer `auto_review` answers so the run can finish."""
    from .service import review, start_run
    ecrs = [e for e in load_ecrs() if not ids or e["id"] in ids]
    rows = []
    for e in ecrs:
        run_id = f"eval-{uuid.uuid4().hex[:10]}"
        try:
            st = start_run(e, mode=mode, faults=faults, run_id=run_id, url=url, resilience=resilience)
            gate_fired = st.get("status") == "awaiting_review"
            if gate_fired:
                st = review(run_id, auto_review, "auto-eval", "", url=url, faults=faults, resilience=resilience)
        except Exception as ex:          # a crash of the graph itself is a failed run, not a crashed evaluation
            st, gate_fired = {"status": "failed", "error": str(ex)}, False
        m = score(e, st)
        m["gate_fired"] = float(gate_fired)
        rows.append({"id": e["id"], "title": e["title"], "class": e["gold"]["change_class"], "metrics": m,
                     "decision": (st.get("report") or {}).get("decision"), "gold_decision": e["gold"]["decision"],
                     "status": st.get("status"), "error": st.get("error"), "run_id": run_id,
                     "strategies": st.get("strategies", [])})
        log(f"  {e['id']}: {st.get('status')} {rows[-1]['decision']}")
    return {"mode": mode, "faults": {k: v for k, v in vars(faults).items() if not k.startswith("_")},
            "resilience": resilience, "n": len(rows), "summary": summarise_eval(rows), "items": rows}


def summarise_eval(rows: list[dict]) -> dict:
    keys = Counter(k for r in rows for k in r["metrics"])
    out = {}
    for k in keys:
        vals = [r["metrics"][k] for r in rows if k in r["metrics"]]
        out[k] = round(statistics.fmean(vals), 4) if vals else None
    done = [r for r in rows if r["metrics"].get("completed")]
    tp = sum(1 for r in done if r["metrics"]["review_pred"] and r["metrics"]["review_gold"])
    fn = sum(1 for r in done if not r["metrics"]["review_pred"] and r["metrics"]["review_gold"])
    fp = sum(1 for r in done if r["metrics"]["review_pred"] and not r["metrics"]["review_gold"])
    out["review_recall"] = round(tp / (tp + fn), 4) if tp + fn else None
    out["review_precision"] = round(tp / (tp + fp), 4) if tp + fp else None
    out["missed_reviews"] = fn
    if done:
        lat = sorted(r["metrics"]["latency_s"] for r in done)
        out["latency_p50_s"] = round(lat[len(lat) // 2], 3)
        out["latency_p95_s"] = round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 3)
        out["cost_total_usd"] = round(sum(r["metrics"]["cost_usd"] for r in done), 4)
    out.pop("review_pred", None)
    out.pop("review_gold", None)
    return out


HEADLINE = ["completed", "parts_f1", "change_type_f1", "cost_exact", "evidence_recall", "risk_precision", "risk_recall",
            "class_correct", "review_recall", "review_precision", "missed_reviews", "task_precision", "task_recall",
            "plan_valid", "decision_correct", "approvals_f1", "citations_valid", "latency_p50_s", "cost_total_usd",
            "steps_on_fallback"]
