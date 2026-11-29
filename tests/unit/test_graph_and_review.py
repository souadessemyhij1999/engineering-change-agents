from changeflow import service
from changeflow.faults import FaultPlan


def test_documentation_change_finishes_without_review(db_url, ecrs):
    st = service.start_run(ecrs["ECR-04"])
    assert st["status"] == "completed" and st["report"]["decision"] == "approve"


def test_class_a_change_waits_for_a_person_and_survives_a_restart(db_url, ecrs):
    st = service.start_run(ecrs["ECR-12"])
    assert st["status"] == "awaiting_review"
    run_id = st["run_id"]
    service.app.cache_clear()                     # new process, same checkpoint database
    assert service.get_state(run_id)["waiting_for"] == ["human_review"]
    st = service.review(run_id, "request_changes", "souad", "State the EMC lab booking date.")
    assert st["status"] == "awaiting_review" and "EMC lab booking" in st["report"]["markdown"]
    st = service.review(run_id, "approve", "souad")
    assert st["status"] == "approved"


def test_reject_by_reviewer(db_url, ecrs):
    st = service.start_run(ecrs["ECR-13"])          # Class B but above 100,000 EUR
    assert st["status"] == "awaiting_review"
    assert "cost above 100,000 EUR" in st["assessment"]["review_reasons"]
    assert service.review(st["run_id"], "reject", "souad", "too expensive")["status"] == "rejected"


def test_gate_cannot_be_skipped_by_the_risk_agent(db_url, ecrs, monkeypatch):
    """Even if the risk agent forgets to ask for a review, the gate re-checks the rules."""
    from changeflow.agents import rules as R
    orig = R.risk

    def forgetful(*a, **k):
        ra = orig(*a, **k)
        return ra.model_copy(update={"needs_human_review": False, "review_reasons": []})
    monkeypatch.setattr(R, "risk", forgetful)
    st = service.start_run(ecrs["ECR-05"])
    assert st["status"] == "awaiting_review"


def test_tool_failures_are_absorbed(db_url, ecrs):
    st = service.start_run(ecrs["ECR-01"], faults=FaultPlan(tool_error_rate=0.5, seed=3))
    assert st["status"] == "completed"
    assert any(s["kind"] == "attempt" and s["status"] == "error" for s in st["trace"])


def test_without_resilience_a_fault_fails_the_run(db_url, ecrs):
    st = service.start_run(ecrs["ECR-01"], faults=FaultPlan(tool_error_rate=1.0, seed=3), resilience=False)
    assert st["status"] == "failed" and "requirements" in st["error"]


def test_review_only_when_waiting(db_url, ecrs):
    import pytest
    st = service.start_run(ecrs["ECR-04"])
    with pytest.raises(LookupError):
        service.review(st["run_id"], "approve", "x")
