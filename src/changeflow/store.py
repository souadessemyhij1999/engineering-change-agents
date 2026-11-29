"""Persistence: run records, spans and reviews in SQL (PostgreSQL or
SQLite), and the LangGraph checkpointer that lets a run wait for a human
review across restarts."""
from __future__ import annotations

import datetime as dt
import sqlite3
from functools import lru_cache

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import get_settings


def now():
    return dt.datetime.now(dt.UTC)


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ecr_id: Mapped[str] = mapped_column(String(40), default="")
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), index=True)
    change_class: Mapped[str | None] = mapped_column(String(1), nullable=True)
    needs_review: Mapped[bool | None] = mapped_column(nullable=True)
    decision: Mapped[str | None] = mapped_column(String(30), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    outputs: Mapped[dict] = mapped_column(JSON, default=dict)
    strategies: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class SpanRow(Base):
    __tablename__ = "spans"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    node: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    start: Mapped[float] = mapped_column(Float)
    duration_ms: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(10))
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    attrs: Mapped[dict] = mapped_column(JSON, default=dict)


class ReviewRow(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    reviewer: Mapped[str] = mapped_column(String(80))
    decision: Mapped[str] = mapped_column(String(20))
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


@lru_cache(maxsize=4)
def engine(url: str | None = None):
    url = url or get_settings().database_url
    kw = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {"pool_pre_ping": True}
    e = create_engine(url, **kw)
    Base.metadata.create_all(e)
    return e


def session(url: str | None = None) -> Session:
    return sessionmaker(engine(url), expire_on_commit=False)()


@lru_cache(maxsize=4)
def checkpointer(url: str | None = None):
    """SQLite or PostgreSQL checkpointer, matching the database URL. Kept
    open for the life of the process."""
    url = url or get_settings().database_url
    if url.startswith("sqlite"):
        from langgraph.checkpoint.sqlite import SqliteSaver
        path = url.split("sqlite:///", 1)[-1] or ":memory:"
        conn = sqlite3.connect(path if path != "" else ":memory:", check_same_thread=False)
        saver = SqliteSaver(conn)
    else:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        pg = url.replace("postgresql+psycopg://", "postgresql://")
        pool = ConnectionPool(pg, max_size=8, kwargs={"autocommit": True, "prepare_threshold": 0,
                                                      "row_factory": dict_row}, open=True)
        import atexit
        atexit.register(pool.close)
        saver = PostgresSaver(pool)
    saver.setup()
    return saver


def save_run(state: dict, mode: str, url: str | None = None) -> RunRow:
    from .tracing import summarise
    db = session(url)
    try:
        row = db.get(RunRow, state["run_id"])
        ecr = state["ecr"]
        if row is None:
            row = RunRow(id=state["run_id"], ecr_id=ecr.get("id", ""), title=ecr["title"],
                         description=ecr["description"], mode=mode, status="running")
            db.add(row)
        a, rep = state.get("assessment") or {}, state.get("report") or {}
        row.status = state.get("status", "running")
        row.change_class, row.needs_review = a.get("change_class"), a.get("needs_human_review")
        row.decision, row.error = rep.get("decision"), state.get("error")
        tot = summarise(state.get("trace", []))["total"]
        row.cost_usd, row.tool_calls, row.llm_calls = tot["cost_usd"], tot["tool_calls"], tot["llm_calls"]
        row.duration_ms = sum(s["duration_ms"] for s in state.get("trace", []) if s["kind"] == "node")
        row.outputs = {k: state.get(k) for k in ("request", "research", "assessment", "plan", "report", "review")}
        row.strategies = state.get("strategies", [])
        have = set(db.scalars(select(SpanRow.id).where(SpanRow.run_id == row.id)))
        db.flush()
        for s in state.get("trace", []):
            if s["id"] not in have:
                db.add(SpanRow(id=s["id"], run_id=row.id, node=s["node"], kind=s["kind"], name=s["name"][:120],
                               start=s["start"], duration_ms=s["duration_ms"], status=s["status"], error=s["error"],
                               input_tokens=s["input_tokens"], output_tokens=s["output_tokens"],
                               cost_usd=s["cost_usd"], attrs=_jsonable(s["attrs"])))
        db.commit()
        return row
    finally:
        db.close()


def _jsonable(d: dict) -> dict:
    import json
    return json.loads(json.dumps(d, default=str))
