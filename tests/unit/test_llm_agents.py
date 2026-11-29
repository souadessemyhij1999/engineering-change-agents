"""The Claude code paths, with a scripted fake model (no API key)."""
from changeflow.evaluation import run_eval


def test_llm_mode_end_to_end(fake_claude, db_url):
    res = run_eval(mode="llm", ids=["ECR-03", "ECR-07", "ECR-04"], log=lambda *a: None)
    s = res["summary"]
    assert s["completed"] == 1.0 and s["missed_reviews"] == 0
    item = res["items"][0]
    assert all(u.startswith("claude:primary") for _, u in item["strategies"])
    # the research agent used the MCP tool loop and dropped the made-up section id
    assert any(c["tools"] for c in fake_claude.calls)
    assert s["citations_valid"] == 1.0


def test_falls_back_to_second_model(fake_claude, db_url):
    from changeflow.config import get_settings
    fake_claude.fail_models = {get_settings().primary_model}
    res = run_eval(mode="llm", ids=["ECR-01"], log=lambda *a: None)
    used = [u for _, u in res["items"][0]["strategies"]]
    assert all(u.startswith("claude:fallback") for u in used)
    assert res["summary"]["completed"] == 1.0


def test_falls_back_to_rules_when_claude_is_down(fake_claude, db_url):
    from changeflow.config import get_settings
    s = get_settings()
    fake_claude.fail_models = {s.primary_model, s.fallback_model}
    res = run_eval(mode="llm", ids=["ECR-01"], log=lambda *a: None)
    assert [u for _, u in res["items"][0]["strategies"]] == ["rules"] * 5
    assert res["items"][0]["metrics"]["steps_on_fallback"] == 5


def test_invalid_json_is_repaired(fake_claude, db_url):
    fake_claude.garbage_first = True
    res = run_eval(mode="llm", ids=["ECR-02"], log=lambda *a: None)
    assert res["summary"]["completed"] == 1.0
    assert all(u.startswith("claude:primary") for _, u in res["items"][0]["strategies"])
