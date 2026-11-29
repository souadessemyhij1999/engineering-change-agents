from changeflow.agents import rules as R
from changeflow.evaluation import citations_valid, plan_valid, prf
from changeflow.schemas import Task
from changeflow.tools import LocalTools
from changeflow.tracing import Tracer


def tools():
    return LocalTools(Tracer("t", "t"))


def run(e):
    t = tools()
    req = R.requirements(e, t)
    res = R.research(e, req, t)
    ra = R.risk(e, req, res)
    plan = R.planning(e, req, ra, t)
    rep = R.report(e, req, res, ra, plan, t)
    return req, res, ra, plan, rep


def test_cost_extraction(ecrs):
    assert R.requirements(ecrs["ECR-11"], tools()).cost_eur == 12_000          # ignores the per-part delta
    assert R.requirements(ecrs["ECR-04"], tools()).cost_eur == 0
    assert R.requirements(ecrs["ECR-18"], tools()).cost_eur is None


def test_switching_frequency_outside_range_is_rejected(ecrs):
    *_, rep = run(ecrs["ECR-03"])
    assert rep.decision == "reject" and "8-12 kHz" in rep.markdown


def test_vague_request_goes_back(ecrs):
    req, *_, rep = run(ecrs["ECR-18"])
    assert rep.decision == "needs_more_info" and "cost estimate" in req.missing_info


def test_documentation_change_is_class_c_without_review(ecrs):
    _, _, ra, plan, rep = run(ecrs["ECR-04"])
    assert ra.change_class == "C" and not ra.needs_human_review
    assert [t.type for t in plan.tasks] == ["drawing_update"] and rep.decision == "approve"


def test_asil_part_triggers_review_and_safety_tasks(ecrs):
    _, _, ra, plan, _ = run(ecrs["ECR-05"])
    assert ra.change_class == "A" and ra.needs_human_review
    assert "safety_impact_analysis" in {t.type for t in plan.tasks}


def test_pfas_triggers_review_even_for_class_b(ecrs):
    _, _, ra, _, rep = run(ecrs["ECR-07"])
    assert ra.change_class == "B" and ra.needs_human_review
    assert "materials_compliance" in rep.approvals


def test_schedule_respects_dependencies():
    tasks = [Task(type="a", weeks=2), Task(type="b", weeks=3, after=["a"]), Task(type="c", weeks=1)]
    total, path = R.schedule(tasks)
    assert total == 5 and path == ["a", "b"]
    assert not plan_valid({"tasks": [{"type": "a", "after": ["b"]}, {"type": "b", "after": ["a"]}]})


def test_every_report_cites_real_sections(ecrs):
    for e in ecrs.values():
        *_, rep = run(e)
        assert citations_valid(rep.markdown) == 1.0, e["id"]


def test_prf():
    assert prf(["a", "b"], ["b", "c"]) == {"precision": 0.5, "recall": 0.5, "f1": 0.5}
    assert prf([], [])["f1"] == 1.0
