"""REST API and the review pages.

JSON under /api, HTML pages for people at / and /runs/{id}. Runs execute
in a background thread; a run that needs a human review waits (its state
is checkpointed) until someone approves, rejects or requests changes.

    uvicorn changeflow.api.app:app
"""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

import markdown as md
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import __version__
from ..config import get_settings
from ..service import get_state, review, start_run
from ..store import ReviewRow, RunRow, SpanRow, session
from ..tracing import summarise

app = FastAPI(title="changeflow", version=__version__,
              description="Multi-agent review of engineering change requests, with a human approval step.")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def require_token(authorization: str = Header(default="")):
    tok = get_settings().api_token
    if tok and authorization != f"Bearer {tok}":
        raise HTTPException(401, "missing or wrong token")


class ECRIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(min_length=10, max_length=8000)
    id: str = ""
    mode: str | None = Field(None, pattern="^(offline|llm)$")


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject|request_changes)$")
    reviewer: str = Field(min_length=1, max_length=80)
    comment: str = ""


def _launch(ecr: dict, mode: str | None) -> str:
    run_id = str(uuid.uuid4())
    db = session()
    db.add(RunRow(id=run_id, ecr_id=ecr.get("id", ""), title=ecr["title"], description=ecr["description"],
                  mode=mode or get_settings().mode, status="running"))
    db.commit()
    db.close()

    def go():
        try:
            start_run(ecr, mode=mode, run_id=run_id)
        except Exception as e:               # keep the error visible on the run
            db2 = session()
            row = db2.get(RunRow, run_id)
            row.status, row.error = "failed", f"{type(e).__name__}: {e}"[:2000]
            db2.commit()
            db2.close()
    threading.Thread(target=go, daemon=True, name=f"run-{run_id[:8]}").start()
    return run_id


def _run_dict(r: RunRow, full: bool = False) -> dict:
    d = {"id": r.id, "ecr_id": r.ecr_id, "title": r.title, "mode": r.mode, "status": r.status,
         "change_class": r.change_class, "needs_review": r.needs_review, "decision": r.decision, "error": r.error,
         "cost_usd": round(r.cost_usd, 5), "duration_ms": round(r.duration_ms, 1), "tool_calls": r.tool_calls,
         "llm_calls": r.llm_calls, "created_at": r.created_at, "updated_at": r.updated_at}
    if full:
        d.update(description=r.description, outputs=r.outputs, strategies=r.strategies)
    return d


def _do_review(run_id: str, body: ReviewIn) -> dict:
    try:
        st = review(run_id, body.decision, body.reviewer, body.comment)
    except LookupError as e:
        raise HTTPException(409, str(e)) from None
    return {"run_id": run_id, "status": st["status"]}


# ------------------------------------------------------------------ JSON
@app.get("/health")
def health():
    db = session()
    db.execute(select(1))
    db.close()
    return {"status": "ok", "version": __version__, "mode": get_settings().mode}


@app.post("/api/change-requests", status_code=202, dependencies=[Depends(require_token)])
def submit(body: ECRIn):
    return {"run_id": _launch(body.model_dump(exclude={"mode"}), body.mode), "status": "running"}


@app.get("/api/runs")
def runs(status: str | None = None, limit: int = 100):
    db = session()
    q = select(RunRow).order_by(RunRow.created_at.desc()).limit(min(limit, 500))
    if status:
        q = q.where(RunRow.status == status)
    out = [_run_dict(r) for r in db.scalars(q)]
    db.close()
    return out


@app.get("/api/runs/{run_id}")
def run(run_id: str):
    db = session()
    r = db.get(RunRow, run_id)
    db.close()
    if r is None:
        raise HTTPException(404, "run not found")
    return _run_dict(r, full=True)


@app.get("/api/runs/{run_id}/trace")
def trace(run_id: str):
    db = session()
    spans = [{c: getattr(s, c) for c in ("id", "node", "kind", "name", "start", "duration_ms", "status", "error",
                                         "input_tokens", "output_tokens", "cost_usd", "attrs")}
             for s in db.scalars(select(SpanRow).where(SpanRow.run_id == run_id).order_by(SpanRow.start))]
    db.close()
    if not spans:
        raise HTTPException(404, "no trace for this run")
    return {"run_id": run_id, "summary": summarise(spans), "spans": spans}


@app.get("/api/reviews/pending")
def pending():
    return runs(status="awaiting_review")


@app.post("/api/runs/{run_id}/review", dependencies=[Depends(require_token)])
def review_api(run_id: str, body: ReviewIn):
    return _do_review(run_id, body)


@app.get("/api/metrics")
def metrics():
    db = session()
    by_status = dict(db.execute(select(RunRow.status, func.count()).group_by(RunRow.status)).all())
    agg = db.execute(select(func.count(), func.avg(RunRow.duration_ms), func.sum(RunRow.cost_usd),
                            func.avg(RunRow.tool_calls))).one()
    reviews = db.execute(select(ReviewRow.decision, func.count()).group_by(ReviewRow.decision)).all()
    fallbacks = 0
    steps = 0
    for (strategies,) in db.execute(select(RunRow.strategies)):
        for _, used in strategies or []:
            steps += 1
            fallbacks += used not in ("rules",) and not used.startswith("claude:primary")
    db.close()
    return {"runs": agg[0], "by_status": by_status, "avg_duration_ms": round(agg[1] or 0, 1),
            "total_cost_usd": round(agg[2] or 0, 4), "avg_tool_calls": round(agg[3] or 0, 1),
            "reviews": dict(reviews), "agent_steps": steps, "steps_on_fallback": fallbacks}


# ------------------------------------------------------------------ HTML
STATUS_LABEL = {"running": "running", "awaiting_review": "waiting for review", "approved": "signed off",
                "rejected": "sent back by reviewer", "completed": "done (no review needed)", "failed": "failed"}


@app.get("/", response_class=HTMLResponse)
def page_index(request: Request):
    return templates.TemplateResponse(request, "index.html", {
        "runs": runs(), "metrics": metrics(), "labels": STATUS_LABEL, "token_required": bool(get_settings().api_token),
        "mode": get_settings().mode})


@app.post("/submit")
def page_submit(title: str = Form(...), description: str = Form(...), token: str = Form("")):
    tok = get_settings().api_token
    if tok and token != tok:
        raise HTTPException(401, "wrong token")
    run_id = _launch({"title": title, "description": description, "id": ""}, None)
    return RedirectResponse(f"/runs/{run_id}", status_code=303)


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def page_run(request: Request, run_id: str):
    r = run(run_id)
    st = get_state(run_id) if r["status"] not in ("running",) else None
    report_md = ((r["outputs"] or {}).get("report") or {}).get("markdown", "")
    try:
        tr = trace(run_id)
    except HTTPException:
        tr = {"summary": {"by_node": {}, "total": {}}, "spans": []}
    db = session()
    revs = [{"reviewer": x.reviewer, "decision": x.decision, "comment": x.comment, "at": x.created_at}
            for x in db.scalars(select(ReviewRow).where(ReviewRow.run_id == run_id).order_by(ReviewRow.created_at))]
    db.close()
    return templates.TemplateResponse(request, "run.html", {
        "r": r, "labels": STATUS_LABEL, "report_html": md.markdown(report_md, extensions=["tables"]),
        "trace": tr, "reviews": revs, "waiting": bool(st and "human_review" in st.get("waiting_for", [])),
        "reasons": ((r["outputs"] or {}).get("assessment") or {}).get("review_reasons", []),
        "token_required": bool(get_settings().api_token)})


@app.post("/runs/{run_id}/review")
def page_review(run_id: str, decision: str = Form(...), reviewer: str = Form(...), comment: str = Form(""),
                token: str = Form("")):
    tok = get_settings().api_token
    if tok and token != tok:
        raise HTTPException(401, "wrong token")
    _do_review(run_id, ReviewIn(decision=decision, reviewer=reviewer, comment=comment))
    return RedirectResponse(f"/runs/{run_id}", status_code=303)
