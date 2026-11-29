"""Claude agents. Same inputs and outputs as the rule-based ones in
`rules.py`, so the graph can swap one for the other as a fallback."""
from __future__ import annotations

import json

from pydantic import BaseModel, Field

from .. import knowledge as kb
from ..config import get_settings
from ..llm import LLMClient, extract_json
from ..schemas import (
    ChangeRequest,
    Decision,
    Evidence,
    Plan,
    Report,
    Research,
    RiskAssessment,
)
from ..tools import MCPTools
from . import rules


def _prompt(name: str) -> str:
    return get_settings().path("configs", "prompts", f"{name}.txt").read_text(encoding="utf-8")


def _ecr_text(ecr: dict) -> str:
    return f"<change_request id=\"{ecr.get('id', '')}\">\nTitle: {ecr['title']}\n\n{ecr['description']}\n</change_request>"


def _evidence_text(res: Research) -> str:
    secs = "\n\n".join(f"[{e.id}] {e.heading}: {e.text}" for e in res.evidence)
    parts = "\n".join(json.dumps(p) for p in res.part_records)
    return f"<guideline_sections>\n{secs}\n</guideline_sections>\n<part_records>\n{parts}\n</part_records>"


# ------------------------------------------------------------------ 1
def requirements(ecr: dict, tools: MCPTools, llm: LLMClient) -> ChangeRequest:
    found = tools.find_parts(f"{ecr['title']}. {ecr['description']}")
    hint = "\n".join(f"{p['part_id']}: {p['name']}" for p in found) or "(none found)"
    return llm.structured(_prompt("requirements"), f"{_ecr_text(ecr)}\n\n<find_parts_results>\n{hint}\n"
                                                   "</find_parts_results>", ChangeRequest)


# ------------------------------------------------------------------ 2
RESEARCH_TOOLS = ["search_guidelines", "get_section", "get_part", "find_parts"]


def research(ecr: dict, req: ChangeRequest, tools: MCPTools, llm: LLMClient, max_turns: int = 8) -> Research:
    """A tool-use loop: Claude decides which MCP tools to call."""
    defs = [t for t in tools.tool_definitions() if t["name"] in RESEARCH_TOOLS]
    messages = [{"role": "user", "content": f"{_ecr_text(ecr)}\n\nExtracted request:\n{req.model_dump_json()}"}]
    seen: dict[str, dict] = {}
    records: dict[str, dict] = {}
    final = None
    for _ in range(max_turns):
        out = llm.create(_prompt("research"), messages, tools=defs)
        uses = [b for b in out["content"] if b.get("type") == "tool_use"]
        if not uses:
            final = out["text"]
            break
        messages.append({"role": "assistant", "content": [
            {"type": "text", "text": b["text"]} if b["type"] == "text" else
            {"type": "tool_use", "id": b["id"], "name": b["name"], "input": b["input"]} for b in out["content"]
            if b["type"] in ("text", "tool_use")]})
        results = []
        for u in uses:
            try:
                data = tools.call(u["name"], **u["input"])
                err = False
            except Exception as e:          # report tool errors back to the model instead of crashing
                data, err = {"error": f"{type(e).__name__}: {e}"}, True
            for r in data.get("results", []) if isinstance(data, dict) else []:
                seen[r["id"]] = r
            if u["name"] == "get_section" and "id" in data:
                seen[data["id"]] = data
            if u["name"] == "get_part" and "part_id" in data:
                records[data["part_id"]] = data
            results.append({"type": "tool_result", "tool_use_id": u["id"], "content": json.dumps(data)[:6000],
                            **({"is_error": True} if err else {})})
        messages.append({"role": "user", "content": results})
    if final is None:
        # the last message holds tool results; add the instruction to the same user turn
        messages[-1] = {"role": "user", "content": messages[-1]["content"] +
                        [{"type": "text", "text": "Stop searching now and reply with the JSON."}]}
        out = llm.create(_prompt("research"), messages)
        final = out["text"]
    try:
        data = extract_json(final)
    except ValueError:                       # one chance to fix the format, like structured()
        out = llm.create(_prompt("research"), messages + [
            {"role": "assistant", "content": final or "(no answer)"},
            {"role": "user", "content": "Reply with the JSON object only, no other text."}])
        data = extract_json(out["text"])
    evidence = []
    for e in data.get("evidence", []):
        sid = e.get("id", "")
        s = seen.get(sid) or (kb.section(sid).__dict__ if kb.section(sid) else None)
        if s:                                  # drop ids the model made up
            evidence.append(Evidence(id=sid, heading=s["heading"], text=s["text"], why=e.get("why", "")))
    for pid in req.parts:
        if pid not in records:
            p = tools.part(pid)
            if "error" not in p:
                records[pid] = p
    if not evidence:
        raise ValueError("research returned no valid guideline sections")
    return Research(evidence=evidence, part_records=list(records.values()), notes=data.get("notes", ""))


# ------------------------------------------------------------------ 3
def risk(ecr: dict, req: ChangeRequest, res: Research, llm: LLMClient) -> RiskAssessment:
    user = f"{_ecr_text(ecr)}\n\nExtracted request:\n{req.model_dump_json()}\n\n{_evidence_text(res)}"
    ra = llm.structured(_prompt("risk"), user, RiskAssessment)
    valid = {e.id for e in res.evidence}
    for r in ra.risks:
        r.sources = [s for s in r.sources if s in valid]
    return ra


# ------------------------------------------------------------------ 4
class _TaskChoice(BaseModel):
    type: str
    description: str = ""


class _PlanChoice(BaseModel):
    tasks: list[_TaskChoice]


def planning(ecr: dict, req: ChangeRequest, ra: RiskAssessment, res: Research, tools: MCPTools,
             llm: LLMClient) -> Plan:
    catalog = tools.catalog()
    user = (f"{_ecr_text(ecr)}\n\nRequest:\n{req.model_dump_json()}\n\nRisk assessment:\n{ra.model_dump_json()}\n\n"
            f"{_evidence_text(res)}\n\n<task_catalog>\n{json.dumps(catalog['tasks'], indent=1)}\n</task_catalog>")
    choice = llm.structured(_prompt("planning"), user, _PlanChoice)
    unknown = [t.type for t in choice.tasks if t.type not in catalog["tasks"]]
    if unknown:
        raise ValueError(f"tasks not in the catalog: {unknown}")      # counts as invalid output -> retry
    return rules.tasks_from_catalog([t.type for t in choice.tasks], catalog,
                                    {t.type: t.description for t in choice.tasks})


# ------------------------------------------------------------------ 5
class _ReportDraft(BaseModel):
    decision: Decision
    reasons: list[str] = Field(default_factory=list)
    approvals: list[str]
    conditions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


def report(ecr: dict, req: ChangeRequest, res: Research, ra: RiskAssessment, plan: Plan, llm: LLMClient,
           review_comment: str | None = None) -> Report:
    user = (f"{_ecr_text(ecr)}\n\nRequest:\n{req.model_dump_json()}\n\nRisk assessment:\n{ra.model_dump_json()}\n\n"
            f"Plan:\n{plan.model_dump_json()}\n\n{_evidence_text(res)}")
    if review_comment:
        user += f"\n\n<reviewer_comment>\n{review_comment}\n</reviewer_comment>"
    d = llm.structured(_prompt("reporting"), user, _ReportDraft)
    req_view = req.model_copy(update={"missing_info": d.open_questions or req.missing_info})
    md = rules.render_markdown(ecr, req_view, res, ra, plan, d.decision, d.reasons, d.approvals, review_comment)
    return Report(decision=d.decision, approvals=sorted(set(d.approvals)), conditions=d.conditions, markdown=md)
