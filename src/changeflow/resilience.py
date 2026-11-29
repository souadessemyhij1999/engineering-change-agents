"""Retries, timeouts and fallbacks for agent steps.

Each agent has an ordered list of strategies, for example
    Claude Sonnet -> Claude Haiku -> rule-based (via MCP) -> rule-based (local data)
Each strategy gets `1 + retries` attempts with exponential backoff on
transient errors (timeouts, dropped connections, invalid LLM output). A
non-transient error moves straight to the next strategy. Every attempt is a
span, so the trace shows exactly what failed and what took over.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from pydantic import ValidationError

from .faults import FaultPlan, TransientError
from .tracing import Tracer

RETRYABLE = (TransientError, TimeoutError, ValidationError, ConnectionError, json.JSONDecodeError)


class StepFailed(RuntimeError):
    pass


_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="agent-step")


def run_with_fallback(tracer: Tracer, strategies: list[tuple[str, Callable[[], Any]]], *, retries: int,
                      timeout_s: float, faults: FaultPlan, backoff_s: float = 0.2) -> tuple[Any, str]:
    errors = []
    for label, fn in strategies:
        for attempt in range(1 + retries):
            try:
                with tracer.span("attempt", label, attempt=attempt + 1):
                    def call(fn=fn):
                        faults.maybe_fail("agent")
                        return fn()
                    fut = _pool.submit(call)
                    try:
                        return fut.result(timeout=timeout_s), label
                    except FutureTimeout:
                        raise TransientError(f"step timed out after {timeout_s:.0f}s") from None
            except RETRYABLE as e:
                errors.append(f"{label}#{attempt + 1}: {type(e).__name__}: {str(e)[:160]}")
                if attempt < retries:
                    time.sleep(backoff_s * 2 ** attempt)
                    continue
            except Exception as e:      # not transient: don't retry this strategy
                errors.append(f"{label}#{attempt + 1}: {type(e).__name__}: {str(e)[:160]}")
            break
    raise StepFailed("; ".join(errors[-6:]))
