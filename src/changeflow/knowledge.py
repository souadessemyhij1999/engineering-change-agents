"""Kestrel's engineering knowledge: design guideline sections, the parts
database and the task catalog, plus a small hybrid search (BM25 + WordLlama
embeddings, fused with reciprocal rank fusion).

Everything here is read-only. Agents reach it through the MCP server in
`mcp_server.py`; this module is what that server (and the degraded
fallback, when the server is unreachable) is built on.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .config import get_settings

STOP = set("a an the and or of to in on at for from by with is are was be can do does did how what which when where "
           "who why i we you my our your it this that there if not no any may must should would could me us has have "
           "get will than then also only same".split())
TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")


def tokens(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOP]


@dataclass(frozen=True)
class Section:
    id: str            # "doc#Heading"
    doc: str
    title: str         # document title
    heading: str
    text: str


@lru_cache(maxsize=1)
def sections() -> tuple[Section, ...]:
    out = []
    for f in sorted(get_settings().path("data", "docs").glob("*.md")):
        title, heading, buf = f.stem, None, []
        for line in f.read_text(encoding="utf-8").splitlines() + ["## "]:
            if line.startswith("# "):
                title = line[2:].strip()
            elif line.startswith("## "):
                if heading and buf:
                    out.append(Section(f"{f.stem}#{heading}", f.stem, title, heading, " ".join(buf)))
                heading, buf = line[3:].strip(), []
            elif line.strip():
                buf.append(line.strip())
    return tuple(out)


def section(section_id: str) -> Section | None:
    return next((s for s in sections() if s.id == section_id), None)


@lru_cache(maxsize=1)
def parts() -> dict[str, dict]:
    data = json.loads(get_settings().path("data", "parts.json").read_text(encoding="utf-8"))
    return {p["part_id"]: p for p in data}


@lru_cache(maxsize=1)
def task_catalog() -> dict:
    return get_settings().yaml("configs", "task_catalog.yaml")


PART_ID_RE = re.compile(r"\bKD-\d{4}\b")


def find_parts(text: str) -> list[dict]:
    """Parts mentioned in free text, by part number or by name."""
    found = {m.group(0) for m in PART_ID_RE.finditer(text)}
    low = text.lower()
    for pid, p in parts().items():
        name = p["name"].lower()
        core = re.sub(r"\s*\(.*?\)", "", name)          # "motor bearing (rotor, b-side)" -> "motor bearing"
        if core in low or name in low:
            found.add(pid)
    return [parts()[p] for p in sorted(found) if p in parts()]


@lru_cache(maxsize=1)
def _wordllama():
    import wordllama
    from wordllama import WordLlama
    return WordLlama.load(cache_dir=Path(wordllama.__file__).parent, disable_download=True)


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.2, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.avg = sum(map(len, docs)) / max(len(docs), 1)
        df = Counter(t for d in docs for t in set(d))
        self.idf = {t: math.log(1 + (len(docs) - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.tf = [Counter(d) for d in docs]

    def scores(self, query: list[str]) -> np.ndarray:
        out = np.zeros(len(self.docs))
        for i, (tf, d) in enumerate(zip(self.tf, self.docs)):
            norm = self.k1 * (1 - self.b + self.b * len(d) / self.avg)
            out[i] = sum(self.idf.get(t, 0) * tf[t] * (self.k1 + 1) / (tf[t] + norm) for t in query if t in tf)
        return out


class Index:
    def __init__(self):
        self.secs = list(sections())
        texts = [f"{s.title}. {s.heading}. {s.text}" for s in self.secs]
        self.bm25 = BM25([tokens(t) for t in texts])
        self.vectors = np.asarray(_wordllama().embed(texts, norm=True), dtype=np.float32)

    def search(self, query: str, k: int = 5) -> list[tuple[Section, float]]:
        q = np.asarray(_wordllama().embed([query], norm=True), dtype=np.float32)[0]
        ranks = [np.argsort(-self.bm25.scores(tokens(query))), np.argsort(-(self.vectors @ q))]
        rrf = np.zeros(len(self.secs))
        for r in ranks:
            rrf[r] += 1.0 / (60 + np.arange(1, len(r) + 1))
        order = np.argsort(-rrf)[:k]
        return [(self.secs[i], float(rrf[i])) for i in order]


@lru_cache(maxsize=1)
def index() -> Index:
    return Index()


def approval_authority(cost_eur: float | None) -> str | None:
    if cost_eur is None:
        return None
    if cost_eur <= 0:
        return None
    if cost_eur <= 10_000:
        return "engineering_lead"
    if cost_eur <= 100_000:
        return "program_manager"
    return "steering_committee"
