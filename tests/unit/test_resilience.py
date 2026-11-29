import time

import pytest

from changeflow.faults import FaultPlan, TransientError
from changeflow.resilience import StepFailed, run_with_fallback
from changeflow.tracing import Tracer

NO = FaultPlan()


def test_retry_then_success():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise TransientError("blip")
        return "ok"
    tr = Tracer("r", "n")
    out, used = run_with_fallback(tr, [("a", flaky)], retries=2, timeout_s=5, faults=NO, backoff_s=0)
    assert out == "ok" and used == "a" and calls["n"] == 3
    assert [s["status"] for s in tr.spans] == ["error", "error", "ok"]


def test_fallback_after_retries_exhausted():
    tr = Tracer("r", "n")

    def broken():
        raise TransientError("down")
    out, used = run_with_fallback(tr, [("primary", broken), ("backup", lambda: 42)], retries=1, timeout_s=5,
                                  faults=NO, backoff_s=0)
    assert (out, used) == (42, "backup")
    assert len(tr.spans) == 3


def test_non_transient_error_skips_retries():
    tr = Tracer("r", "n")

    def bug():
        raise KeyError("bad")
    out, used = run_with_fallback(tr, [("a", bug), ("b", lambda: 1)], retries=3, timeout_s=5, faults=NO, backoff_s=0)
    assert used == "b" and len(tr.spans) == 2


def test_timeout_counts_as_transient():
    tr = Tracer("r", "n")
    t = time.time()
    out, used = run_with_fallback(tr, [("slow", lambda: time.sleep(2)), ("fast", lambda: "x")], retries=0,
                                  timeout_s=0.2, faults=NO, backoff_s=0)
    assert used == "fast" and time.time() - t < 1.5
    assert "timed out" in tr.spans[0]["error"]


def test_all_strategies_fail():
    def broken():
        raise TransientError("down")
    with pytest.raises(StepFailed):
        run_with_fallback(Tracer("r", "n"), [("a", broken), ("b", broken)], retries=1, timeout_s=1, faults=NO,
                          backoff_s=0)


def test_fault_plan_is_deterministic():
    def pattern():
        fp = FaultPlan(tool_error_rate=0.3, seed=7)
        out = []
        for _ in range(50):
            try:
                fp.maybe_fail("tool")
                out.append(0)
            except TransientError:
                out.append(1)
        return out
    a = pattern()
    assert a == pattern() and 5 < sum(a) < 25
