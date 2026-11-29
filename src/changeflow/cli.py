"""Command line.

    changeflow submit "Title" "Description..."      run one change request
    changeflow review <run_id> approve|reject|request_changes --reviewer NAME [--comment ...]
    changeflow show <run_id>                         print the decision document
    changeflow eval [--mode offline|llm] [--out reports/eval_offline.json]
    changeflow reliability [--rates 0 0.1 0.2 0.3]   fault-injection experiment
    changeflow mcp [--http 8001]                     run the MCP tool server
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def cmd_submit(a):
    from .service import start_run
    st = start_run({"title": a.title, "description": a.description, "id": a.id or ""}, mode=a.mode)
    print(f"run {st['run_id']}: {st['status']}")
    if st.get("report"):
        print(st["report"]["markdown"])
    if st["status"] == "awaiting_review":
        print(f"\nWaiting for a human review: changeflow review {st['run_id']} approve --reviewer <name>")


def cmd_review(a):
    from .service import review
    st = review(a.run_id, a.decision, a.reviewer, a.comment or "")
    print(f"run {a.run_id}: {st['status']}")
    if st["status"] == "awaiting_review":
        print(st["report"]["markdown"])


def cmd_show(a):
    from .service import get_state
    st = get_state(a.run_id)
    if not st:
        sys.exit("unknown run")
    print(f"status: {st['status']}  waiting for: {st['waiting_for'] or '-'}\n")
    print((st.get("report") or {}).get("markdown", "(no report yet)"))


def cmd_eval(a):
    from .evaluation import HEADLINE, run_eval
    res = run_eval(mode=a.mode, ids=a.ids)
    for k in HEADLINE:
        if k in res["summary"]:
            print(f"{k:22s} {res['summary'][k]}")
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, indent=1, default=str))
        print(f"\nwritten to {a.out}")


def cmd_reliability(a):
    from .evaluation import run_eval
    from .faults import FaultPlan
    rows = []
    for rate in a.rates:
        for resilience in (False, True):
            fp = FaultPlan(tool_error_rate=rate, agent_error_rate=rate / 2, tool_slow_rate=a.slow, slow_seconds=a.slow_s,
                           seed=a.seed)
            r = run_eval(mode=a.mode, faults=fp, resilience=resilience, log=lambda *x: None)
            s = r["summary"]
            rows.append({"fault_rate": rate, "resilience": resilience, "completed": s.get("completed"),
                         "task_f1": s.get("task_f1"), "decision_correct": s.get("decision_correct"),
                         "missed_reviews": s.get("missed_reviews"), "failed_attempts": s.get("failed_attempts"),
                         "steps_on_fallback": s.get("steps_on_fallback"), "latency_p50_s": s.get("latency_p50_s")})
            print(json.dumps(rows[-1]))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(rows, indent=1))


def cmd_mcp(a):
    from .mcp_server import server
    if a.http:
        server.run(transport="streamable-http", host=a.host, port=a.http)
    else:
        server.run()


def main(argv=None):
    import logging
    import warnings
    warnings.filterwarnings("ignore")
    logging.basicConfig(level=logging.WARNING)
    p = argparse.ArgumentParser(prog="changeflow")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("submit")
    s.add_argument("title")
    s.add_argument("description")
    s.add_argument("--id")
    s.add_argument("--mode", choices=["offline", "llm"])
    s.set_defaults(fn=cmd_submit)
    r = sub.add_parser("review")
    r.add_argument("run_id")
    r.add_argument("decision", choices=["approve", "reject", "request_changes"])
    r.add_argument("--reviewer", required=True)
    r.add_argument("--comment")
    r.set_defaults(fn=cmd_review)
    sh = sub.add_parser("show")
    sh.add_argument("run_id")
    sh.set_defaults(fn=cmd_show)
    e = sub.add_parser("eval")
    e.add_argument("--mode", default="offline", choices=["offline", "llm"])
    e.add_argument("--ids", nargs="*")
    e.add_argument("--out")
    e.set_defaults(fn=cmd_eval)
    rl = sub.add_parser("reliability")
    rl.add_argument("--mode", default="offline", choices=["offline", "llm"])
    rl.add_argument("--rates", nargs="*", type=float, default=[0.0, 0.05, 0.1, 0.2, 0.3])
    rl.add_argument("--slow", type=float, default=0.0, help="share of tool calls that hang")
    rl.add_argument("--slow-s", type=float, default=5.0)
    rl.add_argument("--seed", type=int, default=1)
    rl.add_argument("--out")
    rl.set_defaults(fn=cmd_reliability)
    m = sub.add_parser("mcp")
    m.add_argument("--http", type=int)
    m.add_argument("--host", default="127.0.0.1")
    m.set_defaults(fn=cmd_mcp)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
