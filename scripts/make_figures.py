"""README figures from reports/eval_offline.json and reports/reliability_offline.json.

    python scripts/make_figures.py
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
BLUE, ORANGE, INK, MUTED, GRID = "#2a78d6", "#eb6834", "#0b0b0b", "#52514e", "#e6e5e1"
plt.rcParams.update({"font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED,
                     "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlecolor": INK,
                     "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb"})


def reliability(rows: list[dict]):
    fig, ax = plt.subplots(figsize=(6.8, 3.9))
    for res, col, label in ((True, BLUE, "retries + fallbacks"), (False, ORANGE, "single attempt")):
        pts = sorted((r["fault_rate"], r["completed"]) for r in rows if r["resilience"] == res)
        ax.plot([p[0] * 100 for p in pts], [p[1] * 100 for p in pts], color=col, lw=2, marker="o", ms=7,
                markeredgecolor="#fcfcfb", markeredgewidth=2, label=label)
        x, y = pts[-1]
        ax.annotate(f"{y * 100:.0f} %", (x * 100, y * 100), xytext=(6, -3 if res else 4), textcoords="offset points",
                    fontsize=9, color=INK)
    ax.set_xlabel("injected failure rate per tool call, % (agent steps fail at half that rate)")
    ax.set_ylabel("change requests completed, %")
    ax.set_ylim(-4, 108)
    ax.set_title("Runs that finish when tools and agents fail", loc="left")
    ax.legend(frameon=False, loc="center right")
    ax.grid(color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(ASSETS / "fig_reliability.png", dpi=160)


def quality(summary: dict):
    items = [("requirements: parts F1", "parts_f1"), ("requirements: change type F1", "change_type_f1"),
             ("research: evidence recall", "evidence_recall"), ("risk: recall", "risk_recall"),
             ("risk: precision", "risk_precision"), ("risk: change class", "class_correct"),
             ("gate: review recall", "review_recall"), ("gate: review precision", "review_precision"),
             ("planning: task recall", "task_recall"), ("planning: task precision", "task_precision"),
             ("report: decision", "decision_correct"), ("report: approvals F1", "approvals_f1")]
    labels = [a for a, _ in items][::-1]
    vals = [summary[k] for _, k in items][::-1]
    fig, ax = plt.subplots(figsize=(6.8, 4.6))
    bars = ax.barh(labels, vals, color=BLUE, height=0.62)
    for b, v in zip(bars, vals):
        ax.text(v + 0.01, b.get_y() + b.get_height() / 2, f"{v:.2f}", va="center", fontsize=8.5, color=INK)
    ax.set_xlim(0, 1.1)
    ax.set_title("Rule-based agents vs gold labels, 24 change requests", loc="left", x=-0.42)
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(ASSETS / "fig_agent_quality.png", dpi=160)


if __name__ == "__main__":
    ASSETS.mkdir(exist_ok=True)
    reliability(json.loads((ROOT / "reports/reliability_offline.json").read_text()))
    quality(json.loads((ROOT / "reports/eval_offline.json").read_text())["summary"])
    print("figures written to", ASSETS)
