"""Rule-based agents.

These implement the guideline rules directly (keyword triggers plus the
parts database). They need no API key, so the whole workflow runs and is
tested offline, and they are the last fallback when Claude is unavailable.
They are deliberately literal: they miss anything the rules don't spell
out, which is exactly where the LLM agents should do better.
"""
from __future__ import annotations

import re

from .. import knowledge as kb
from ..schemas import (
    ChangeRequest,
    Evidence,
    Plan,
    Report,
    Requirement,
    Research,
    Risk,
    RiskAssessment,
    Task,
)
from ..tools import MCPTools

AMOUNT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:EUR|€)", re.I)


def _has(text: str, *patterns: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


# ------------------------------------------------------------------ 1. requirements
TYPE_RULES = {
    "documentation": [r"\btypo\b", r"title block", r"renamed .*part number", r"physically identical"],
    "software": [r"firmware", r"calibration", r"\bsoftware\b", r"\bUDS\b", r"diagnostic service"],
    "supplier": [r"second source", r"sub-supplier", r"new supplier", r"\bmove the part to\b", r"end of life",
                 r"different sub-supplier", r"from a different"],
    "location": [r"\bplant\b", r"production moves", r"\bline transfer\b", r"instead of .* from next year"],
    "process": [r"tightening torque", r"rework", r"\bprocess\b(?! setup)"],
    "material": [r"\bcoating\b", r"\balloy\b", r"AlSi", r"\bPTFE\b", r"\bjacket\b", r"-plated", r"\bsolder\b",
                 r"steel ball bearing", r"instead of (FKM|PVC|AlSi)"],
    "design": [r"\blayout\b", r"tip relief", r"geometry", r"\bfootprint\b", r"next-generation", r"bearing for",
               r"look into alternatives"],
}


def requirements(ecr: dict, tools: MCPTools) -> ChangeRequest:
    text = f"{ecr['title']}. {ecr['description']}"
    parts = [p["part_id"] for p in tools.find_parts(text)]
    types = [t for t, pats in TYPE_RULES.items() if _has(text, *pats)]
    if "documentation" in types:
        types = ["documentation"]
    if not types:
        types = ["design"]
    if _has(text, r"\bno cost\b"):
        cost = 0.0
    else:
        amounts = [float(m.group(1).replace(",", "")) for m in AMOUNT_RE.finditer(text)]
        cost = max(amounts) if amounts else None
    reqs = []
    for s in re.split(r"(?<=[.!?])\s+", ecr["description"]):
        if _has(s, r"\bpropos", r"\bwant", r"\bshould\b", r"\bneeds?\b", r"\brequests?\b", r"\bplease\b",
                r"\bchange\b", r"\bswitch\b"):
            reqs.append(Requirement(text=s.strip(), kind="goal"))
        elif _has(s, r"\bsame\b", r"\bno hardware\b", r"stay the same", r"nothing else"):
            reqs.append(Requirement(text=s.strip(), kind="constraint"))
    missing = []
    if cost is None:
        missing.append("cost estimate")
    if not parts:
        missing.append("affected part numbers")
    if len(ecr["description"].split()) < 25 and types != ["documentation"]:
        missing.append("a concrete proposal (what exactly should change)")
    return ChangeRequest(summary=ecr["title"], parts=parts, change_types=types, cost_eur=cost, requirements=reqs,
                         missing_info=missing)


# ------------------------------------------------------------------ 2. research
TYPE_QUERIES = {
    "design": "design change drawing update validation",
    "material": "material change IMDS restricted substances",
    "supplier": "supplier change second source PPAP approved supplier list",
    "process": "manufacturing process change production validation",
    "location": "production location change PPAP production validation",
    "software": "software change release board regression cybersecurity",
    "documentation": "documentation only change drawing class C",
}


def research(ecr: dict, req: ChangeRequest, tools: MCPTools) -> Research:
    queries = [ecr["title"], "change classes approvals"] + [TYPE_QUERIES[t] for t in req.change_types]
    records = []
    for pid in req.parts:
        p = tools.part(pid)
        if "error" in p:
            continue
        records.append(p)
        queries.append(f"{p['name']} {p['assembly']} change")
        if p["asil"] != "QM":
            queries.append(f"ASIL {p['asil']} safety impact analysis confirmation review")
    seen: dict[str, Evidence] = {}
    for q in queries:
        for r in tools.search(q, k=3):
            seen.setdefault(r["id"], Evidence(id=r["id"], heading=r["heading"], text=r["text"], why=f"search: {q}"))
    return Research(evidence=list(seen.values()), part_records=records,
                    notes=f"{len(queries)} searches, {len(seen)} distinct sections")


# ------------------------------------------------------------------ 3. risk
def _src(research: Research, *docs: str) -> list[str]:
    return [e.id for e in research.evidence if e.id.split("#")[0] in docs][:3]


def risk(ecr: dict, req: ChangeRequest, res: Research) -> RiskAssessment:
    text = f"{ecr['title']}. {ecr['description']}"
    parts = {p["part_id"]: p for p in res.part_records}
    asil = {p["asil"] for p in parts.values()}
    software = "software" in req.change_types
    hw_change = bool(set(req.change_types) - {"software", "documentation"})
    risks: list[Risk] = []

    def add(cat, sev, why, *docs):
        risks.append(Risk(category=cat, severity=sev, rationale=why, sources=_src(res, *docs)))

    if req.change_types == ["documentation"]:
        return RiskAssessment(change_class="C", risks=[], needs_human_review=False, review_reasons=[])
    if asil & {"B", "C", "D"}:
        worst = max(asil & {"B", "C", "D"})
        add("safety", "high" if worst in "CD" else "medium", f"Affects an ASIL {worst} part or its software.",
            "functional-safety")
    inverter = any(p["assembly"] in ("inverter", "software") for p in parts.values())
    emc = _has(text, r"switching frequency", r"\blayout\b", r"gate resistor", r"shield", r"connector",
               r"power module", r"switching characteristics", r"cable routing") and (inverter or _has(text, "harness"))
    if emc:
        add("emc", "high", "Touches an EMC-relevant element of the inverter (layout, switching, connectors).",
            "emc-and-electrical")
    if _has(text, r"\bkW\b", r"peak power", r"continuous power", r"coolant", r"cooling", r"pump speed", r"winding",
            r"switching frequency"):
        add("thermal", "medium", "Changes power, losses or cooling, so winding temperature margins change.",
            "thermal-and-mechanical")
    if _has(text, r"\bbolt", r"torque", r"bearing", r"\bgear", r"tip relief", r"alloy", r"joint"):
        add("mechanical", "medium", "Mechanical part or joint changes; strength, NVH or durability need checking.",
            "thermal-and-mechanical", "validation-and-testing")
    if ("material" in req.change_types or "supplier" in req.change_types) and hw_change:
        sev = "high" if _has(text, r"PTFE", r"PFAS", r"SnPb", r"leaded", r"lead-containing") else "low"
        add("material_compliance", sev, "Material or supplier changes need an IMDS update; check restricted substances.",
            "materials-and-compliance")
    if set(req.change_types) & {"supplier", "location"} or _has(text, r"end of life", r"lead time"):
        add("supply", "medium", "Supplier, location or availability changes.", "supplier-management")
    if software:
        add("software", "medium", "Software or calibration change on the inverter controller.",
            "software-and-cybersecurity")
    homolog = (_has(text, r"peak power", r"\bkW\b", r"continuous power") or emc
               or (software and "KD-4030" in parts) or _has(text, r"\bHV\b", r"high-voltage"))
    if homolog:
        add("homologation", "high", "Can affect the customer's vehicle type approval.", "homologation")
    cost = req.cost_eur
    if cost is None or cost > 100_000:
        add("cost", "high" if cost else "medium",
            "Cost above 100,000 EUR." if cost else "No cost estimate in the request.", "cost-and-approval")

    cls = "A" if (asil & {"B", "C", "D"} or homolog) else "B"
    restricted = _has(text, r"PTFE", r"PFAS", r"SnPb", r"leaded solder")
    reasons = []
    if cls == "A":
        reasons.append("Class A change")
    if cost and cost > 100_000:
        reasons.append("cost above 100,000 EUR")
    if restricted:
        reasons.append("restricted substance or PFAS")
    return RiskAssessment(change_class=cls, risks=risks, needs_human_review=bool(reasons), review_reasons=reasons)


# ------------------------------------------------------------------ 4. planning
def schedule(tasks: list[Task]) -> tuple[float, list[str]]:
    """Longest path through the task dependencies (tasks without
    prerequisites start at week 0)."""
    by = {t.type: t for t in tasks}
    finish: dict[str, float] = {}
    prev: dict[str, str | None] = {}

    def f(name, stack=()):
        if name in finish:
            return finish[name]
        if name in stack:
            raise ValueError(f"dependency cycle at {name}")
        t = by[name]
        deps = [d for d in t.after if d in by]
        start, p = 0.0, None
        for d in deps:
            if f(d, stack + (name,)) > start:
                start, p = finish[d], d
        finish[name], prev[name] = start + t.weeks, p
        return finish[name]

    for t in tasks:
        f(t.type)
    if not finish:
        return 0.0, []
    end = max(finish, key=finish.get)
    path = [end]
    while prev.get(path[-1]):
        path.append(prev[path[-1]])
    return finish[end], path[::-1]


def tasks_from_catalog(types: list[str], catalog: dict, descriptions: dict | None = None) -> Plan:
    cat = catalog["tasks"]
    chosen = [t for t in dict.fromkeys(types) if t in cat]
    tasks = [Task(type=t, description=(descriptions or {}).get(t, t.replace("_", " ")), owner=cat[t]["owner"],
                  weeks=cat[t]["weeks"], after=[a for a in cat[t].get("after", []) if a in chosen],
                  source=cat[t]["source"]) for t in chosen]
    total, path = schedule(tasks)
    return Plan(tasks=tasks, total_weeks=total, critical_path=path)


def planning(ecr: dict, req: ChangeRequest, ra: RiskAssessment, tools: MCPTools) -> Plan:
    text = f"{ecr['title']}. {ecr['description']}"
    cats = {r.category for r in ra.risks}
    types = set(req.change_types)
    parts = {p: kb.parts().get(p, {}) for p in req.parts}
    hw = bool(types - {"software", "documentation"})
    t: list[str] = []
    if types & {"design", "material", "documentation"}:
        t.append("drawing_update")
    if types == {"documentation"}:
        return tasks_from_catalog(t, tools.catalog())
    if "safety" in cats:
        t.append("safety_impact_analysis")
        if any(p.get("asil") in ("C", "D") for p in parts.values()):
            t.append("confirmation_review")
    if "emc" in cats:
        t.append("emc_retest")
    if _has(text, r"\bHV\b", r"high-voltage", r"insulation", r"creepage"):
        t.append("hv_insulation_test")
    if "thermal" in cats:
        t.append("thermal_validation")
    if _has(text, r"bearing", r"tip relief", r"gear geometry", r"micro-geometry"):
        t += ["nvh_test", "durability_test"]
    if _has(text, r"\bbolt", r"fastener", r"tightening torque"):
        t.append("joint_validation")
    if "material" in types and any(p.get("assembly") in ("housing", "gearbox") and "bolt" not in p.get("name", "").lower()
                                   and "seal" not in p.get("name", "").lower() for p in parts.values()):
        t.append("mechanical_validation")
    if types & {"process", "location"}:
        t.append("pv_testing")
    if _has(text, r"not on our approved supplier list"):
        t.append("supplier_audit")
    if hw and types & {"material", "supplier"} or _has(text, r"end of life"):
        t.append("imds_update")
    if _has(text, r"PTFE", r"PFAS", r"SnPb", r"leaded"):
        t.append("materials_compliance_review")
    if hw:
        t += ["ppap_submission", "customer_notification"]
    if "software" in types:
        t += ["hil_regression", "software_release_board", "customer_notification"]
    if _has(text, r"\bUDS\b", r"diagnostic", r"secure boot", r"update process") or re.search(r"\bCAN\b", text):
        t.append("cybersecurity_assessment")
    if "homologation" in cats:
        t += ["homologation_review", "customer_approval"]
    if _has(text, r"\bmould\b", r"\bmold\b", r"tooling", r"\bdies?\b", r"fixture") and not _has(text, r"no new tooling"):
        t.append("tooling_quote")
    if _has(text, r"end of life", r"last orders"):
        t.append("last_time_buy")
    return tasks_from_catalog(t, tools.catalog())


# ------------------------------------------------------------------ 5. reporting
def decide(ecr: dict, req: ChangeRequest, ra: RiskAssessment) -> tuple[str, list[str]]:
    text = f"{ecr['title']}. {ecr['description']}"
    why = []
    khz = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*kHz", text)]
    if khz and max(khz) > 12:
        why.append(f"{max(khz):g} kHz is outside the validated 8-12 kHz switching range [emc-and-electrical#Switching frequency]")
    if _has(text, r"remove .*(plausibility|watchdog|redundan|safety mechanism)"):
        why.append("removing a safety mechanism lowers diagnostic coverage [functional-safety#Diagnostic coverage]")
    if _has(text, r"SnPb", r"leaded solder") and not _has(text, r"exemption"):
        why.append("leaded solder without a valid ELV exemption [materials-and-compliance#Restricted substances]")
    if why:
        return "reject", why
    if req.missing_info:
        return "needs_more_info", [f"missing: {m}" for m in req.missing_info]
    if ra.change_class == "C":
        return "approve", []
    return "approve_with_conditions", []


def approvals(req: ChangeRequest, ra: RiskAssessment, tools: MCPTools) -> list[str]:
    a = set()
    if ra.change_class == "A":
        a |= {"chief_engineer", "safety_manager"}
        if any(r.category == "homologation" for r in ra.risks):
            a.add("homologation_lead")
    elif ra.change_class == "B":
        a.add("engineering_lead")
    else:
        a.add("drawing_owner")
    if "software" in req.change_types:
        a.add("software_release_board")
    if any(r.category == "material_compliance" and r.severity == "high" for r in ra.risks):
        a.add("materials_compliance")
    if req.cost_eur:
        who = tools.call("approval_authority", cost_eur=req.cost_eur)["approver"]
        if who:
            a.add(who)
    return sorted(a)


def report(ecr: dict, req: ChangeRequest, res: Research, ra: RiskAssessment, plan: Plan, tools: MCPTools,
           review_comment: str | None = None) -> Report:
    decision, why = decide(ecr, req, ra)
    appr = approvals(req, ra, tools)
    conditions = [f"{t.type.replace('_', ' ')} ({t.owner}) [{t.source}]" for t in plan.tasks] \
        if decision == "approve_with_conditions" else []
    return Report(decision=decision, approvals=appr, conditions=conditions,
                  markdown=render_markdown(ecr, req, res, ra, plan, decision, why, appr, review_comment))


DECISION_TEXT = {"approve": "Approve", "approve_with_conditions": "Approve with conditions", "reject": "Reject",
                 "needs_more_info": "Return to requester (information missing)"}


def render_markdown(ecr, req, res, ra, plan, decision, why, appr, review_comment=None) -> str:
    cost = "not given" if req.cost_eur is None else f"{req.cost_eur:,.0f} EUR"
    lines = [f"# {ecr.get('id', 'ECR')}: {ecr['title']}", "",
             f"**Recommendation: {DECISION_TEXT[decision]}**", ""]
    lines += [f"- {w}" for w in why]
    lines += ["", "## Change request", "",
              f"- Parts: {', '.join(req.parts) or 'none identified'}",
              f"- Type of change: {', '.join(req.change_types)}",
              f"- Cost impact: {cost}", ""]
    if req.requirements:
        lines += ["What the request asks for:", ""] + [f"- {r.text}" for r in req.requirements]
    lines += ["", "## Classification and approvals", "",
              f"Class **{ra.change_class}** [change-process#Change classes]. "
              f"Human review {'required: ' + ', '.join(ra.review_reasons) if ra.needs_human_review else 'not required'}.",
              "", "Approvals: " + ", ".join(a.replace("_", " ") for a in appr), ""]
    lines += ["## Risks", ""]
    if ra.risks:
        lines += ["| Category | Severity | Why | Sources |", "|---|---|---|---|"]
        lines += [f"| {r.category} | {r.severity} | {r.rationale} | {', '.join(r.sources) or '-'} |" for r in ra.risks]
    else:
        lines.append("No technical or regulatory risks identified (documentation-only change).")
    lines += ["", f"## Plan ({plan.total_weeks:g} weeks on the critical path)", "",
              "| Task | Owner | Weeks | After | Required by |", "|---|---|---|---|---|"]
    lines += [f"| {t.type.replace('_', ' ')} | {t.owner} | {t.weeks:g} | {', '.join(t.after) or '-'} | {t.source} |"
              for t in plan.tasks]
    if plan.critical_path:
        lines += ["", "Critical path: " + " → ".join(plan.critical_path)]
    if req.missing_info:
        lines += ["", "## Open questions", ""] + [f"- Please provide: {m}" for m in req.missing_info]
    if review_comment:
        lines += ["", "## Reviewer comment addressed", "", f"> {review_comment}"]
    lines += ["", "## Sources", ""] + [f"- [{e.id}] {e.heading}" for e in res.evidence]
    return "\n".join(lines)
