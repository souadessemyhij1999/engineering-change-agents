"""Start, resume and inspect workflow runs. Used by the API, the CLI and
the evaluation."""
from __future__ import annotations

import uuid
from functools import lru_cache

from langgraph.types import Command

from .config import get_settings
from .faults import NO_FAULTS, FaultPlan
from .graph import build_graph
from .store import ReviewRow, checkpointer, save_run, session
from .tracing import export_langfuse


@lru_cache(maxsize=4)
def app(url: str | None = None):
    return build_graph(checkpointer(url or get_settings().database_url))


def _config(run_id: str, mode: str, faults: FaultPlan, resilience: bool = True) -> dict:
    return {"configurable": {"thread_id": run_id, "mode": mode, "faults": faults, "resilience": resilience},
            "recursion_limit": 40}


def _after(run_id: str, out: dict, mode: str, url: str | None) -> dict:
    state = {**out}
    state.pop("__interrupt__", None)
    save_run(state, mode, url)
    if state.get("status") in ("approved", "rejected", "completed", "failed"):
        export_langfuse(run_id, state["ecr"], state.get("trace", []), {"status": state["status"],
                                                                          "decision": (state.get("report") or {})
                                                                          .get("decision")})
    return state


def start_run(ecr: dict, mode: str | None = None, faults: FaultPlan = NO_FAULTS, run_id: str | None = None,
              url: str | None = None, resilience: bool = True) -> dict:
    mode = mode or get_settings().mode
    run_id = run_id or str(uuid.uuid4())
    init = {"run_id": run_id, "ecr": {k: ecr[k] for k in ("title", "description") if k in ecr} | {"id": ecr.get("id", "")},
            "mode": mode, "status": "running", "review_round": 0}
    out = app(url).invoke(init, _config(run_id, mode, faults, resilience))
    return _after(run_id, out, mode, url)


def review(run_id: str, decision: str, reviewer: str, comment: str = "", url: str | None = None,
           faults: FaultPlan = NO_FAULTS, resilience: bool = True) -> dict:
    if decision not in ("approve", "reject", "request_changes"):
        raise ValueError("decision must be approve, reject or request_changes")
    st = app(url).get_state({"configurable": {"thread_id": run_id}})
    if not st.next or "human_review" not in st.next:
        raise LookupError("run is not waiting for a review")
    mode = st.values.get("mode", get_settings().mode)
    db = session(url)
    db.add(ReviewRow(run_id=run_id, reviewer=reviewer, decision=decision, comment=comment))
    db.commit()
    db.close()
    out = app(url).invoke(Command(resume={"decision": decision, "reviewer": reviewer, "comment": comment}),
                          _config(run_id, mode, faults, resilience))
    return _after(run_id, out, mode, url)


def get_state(run_id: str, url: str | None = None) -> dict | None:
    st = app(url).get_state({"configurable": {"thread_id": run_id}})
    if not st.values:
        return None
    v = dict(st.values)
    v["waiting_for"] = list(st.next)
    return v
