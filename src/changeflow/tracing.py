"""Spans for every node, attempt, tool call and LLM call.

Spans live in the graph state (so they survive a human-review pause and a
process restart via the checkpointer), are written to the database when a
run pauses or finishes, and can be exported to Langfuse.
"""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager


class Tracer:
    def __init__(self, run_id: str, node: str):
        self.run_id, self.node = run_id, node
        self.spans: list[dict] = []
        self.t0 = time.perf_counter()

    @contextmanager
    def span(self, kind: str, name: str, **attrs):
        rec = {"id": uuid.uuid4().hex[:12], "run_id": self.run_id, "node": self.node, "kind": kind, "name": name,
               "start": time.time(), "duration_ms": 0.0, "status": "ok", "error": None,
               "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "attrs": dict(attrs)}
        t = time.perf_counter()
        try:
            yield rec
        except Exception as e:
            rec["status"], rec["error"] = "error", f"{type(e).__name__}: {e}"[:500]
            raise
        finally:
            rec["duration_ms"] = round((time.perf_counter() - t) * 1e3, 2)
            self.spans.append(rec)


def summarise(spans: list[dict]) -> dict:
    by_node: dict[str, dict] = {}
    for s in spans:
        n = by_node.setdefault(s["node"], {"duration_ms": 0.0, "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                                           "tool_calls": 0, "llm_calls": 0, "errors": 0, "attempts": 0,
                                           "strategy": None})
        if s["kind"] == "node":
            n["duration_ms"] += s["duration_ms"]
            n["strategy"] = s["attrs"].get("strategy")
        n["cost_usd"] += s["cost_usd"]
        n["input_tokens"] += s["input_tokens"]
        n["output_tokens"] += s["output_tokens"]
        n["tool_calls"] += s["kind"] == "tool"
        n["llm_calls"] += s["kind"] == "llm"
        n["attempts"] += s["kind"] == "attempt"
        n["errors"] += s["status"] == "error"
    tot = {k: sum(v[k] for v in by_node.values()) for k in ("duration_ms", "cost_usd", "input_tokens", "output_tokens",
                                                             "tool_calls", "llm_calls", "errors", "attempts")}
    return {"by_node": by_node, "total": tot}


def export_langfuse(run_id: str, ecr: dict, spans: list[dict], result: dict) -> bool:
    from .config import get_settings
    if not get_settings().langfuse_enabled:
        return False
    try:
        from langfuse import Langfuse
        lf = Langfuse()
        with lf.start_as_current_observation(name=f"ecr/{ecr.get('id') or run_id}", as_type="chain",
                                             input=ecr, output=result, metadata={"run_id": run_id}) as root:
            for s in spans:
                kind = "generation" if s["kind"] == "llm" else ("tool" if s["kind"] == "tool" else "span")
                with lf.start_as_current_observation(name=f"{s['node']}/{s['name']}", as_type=kind,
                                                     metadata={**s["attrs"], "status": s["status"], "error": s["error"],
                                                               "duration_ms": s["duration_ms"],
                                                               "cost_usd": s["cost_usd"]}):
                    pass
            trace_id = getattr(root, "trace_id", None)
        for k, v in (result.get("scores") or {}).items():
            lf.create_score(name=k, value=float(v), trace_id=trace_id, data_type="NUMERIC")
        lf.flush()
        return True
    except Exception:        # never break a run because tracing is down
        return False
