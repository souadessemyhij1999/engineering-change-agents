import json
import re

import pytest

from changeflow.agents import rules as R
from changeflow.faults import TransientError
from changeflow.schemas import ChangeRequest, Research, RiskAssessment
from changeflow.tools import LocalTools
from changeflow.tracing import Tracer


def _ecr_from(messages) -> dict:
    text = messages[0]["content"] if isinstance(messages[0]["content"], str) else ""
    m = re.search(r"<change_request id=\"([^\"]*)\">\nTitle: (.*?)\n\n(.*?)\n</change_request>", text, re.S)
    return {"id": m.group(1), "title": m.group(2), "description": m.group(3)}


class FakeClaude:
    """Stands in for LLMClient.create. Answers like a sensible model would,
    using the rule-based agents to produce the content, so the LLM code
    paths (prompts, tool loop, JSON validation, repair, fallback) run
    without an API key. Behaviour can be scripted per model."""

    fail_models: set = set()          # these models raise TransientError
    garbage_first: bool = False       # first structured answer is invalid JSON
    calls: list = []

    def __init__(self, model, tracer, faults=None, max_tokens=2000, cache=True):
        self.model, self.tracer = model, tracer
        self._garbage_sent = False

    def create(self, system, messages, tools=None):
        with self.tracer.span("llm", self.model) as sp:
            FakeClaude.calls.append({"model": self.model, "system": system[:40], "tools": bool(tools)})
            if self.model in FakeClaude.fail_models:
                raise TransientError("overloaded (fake)")
            sp["input_tokens"], sp["output_tokens"], sp["cost_usd"] = 1000, 200, 0.001
            ecr = _ecr_from(messages)
            local = LocalTools(Tracer("fake", "fake"))
            req = R.requirements(ecr, local)
            if "requirements engineer" in system:
                return self._json(req.model_dump())
            if "research engineer" in system:
                if not any(isinstance(m["content"], list) for m in messages):     # first turn: call a tool
                    return {"content": [{"type": "tool_use", "id": "tu1", "name": "search_guidelines",
                                         "input": {"query": ecr["title"], "k": 3}}], "text": "",
                            "stop_reason": "tool_use", "input_tokens": 1000, "output_tokens": 50}
                res = R.research(ecr, req, local)
                ev = [{"id": e.id, "why": "relevant"} for e in res.evidence] + [{"id": "made-up#Section", "why": "x"}]
                return self._json({"evidence": ev, "notes": ""})
            res = R.research(ecr, req, local)
            ra = R.risk(ecr, req, res)
            if "risk engineer" in system:
                return self._json(ra.model_dump())
            plan = R.planning(ecr, req, ra, local)
            if "planning engineer" in system:
                return self._json({"tasks": [{"type": t.type, "description": "do it"} for t in plan.tasks]})
            dec, why = R.decide(ecr, req, ra)
            return self._json({"decision": dec, "reasons": why, "approvals": R.approvals(req, ra, local),
                               "conditions": [t.type for t in plan.tasks], "open_questions": req.missing_info})

    def _json(self, obj):
        if FakeClaude.garbage_first and not self._garbage_sent:
            self._garbage_sent = True
            text = "Sure! Here is the JSON: {not valid"
        else:
            text = "```json\n" + json.dumps(obj) + "\n```"
        return {"content": [{"type": "text", "text": text}], "text": text, "stop_reason": "end_turn",
                "input_tokens": 1000, "output_tokens": 200}


@pytest.fixture
def fake_claude(monkeypatch):
    import changeflow.llm as llm
    FakeClaude.fail_models, FakeClaude.garbage_first, FakeClaude.calls = set(), False, []
    orig_create = FakeClaude.create

    class Patched(llm.LLMClient):
        def __init__(self, model, tracer, faults=None, max_tokens=2000, cache=True):
            self.model, self.tracer, self.faults = model, tracer, faults
            self._fake = FakeClaude(model, tracer)

        def create(self, system, messages, tools=None):
            if self.faults is not None:
                self.faults.maybe_fail("llm")
            return orig_create(self._fake, system, messages, tools)

    monkeypatch.setattr(llm, "LLMClient", Patched)
    return FakeClaude


@pytest.fixture
def db_url(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setenv("CHANGEFLOW_DATABASE_URL", url)
    from changeflow import service, store
    from changeflow.config import get_settings
    get_settings.cache_clear()
    service.app.cache_clear()
    store.engine.cache_clear()
    store.checkpointer.cache_clear()
    yield url
    get_settings.cache_clear()
    service.app.cache_clear()


@pytest.fixture
def ecrs():
    from changeflow.evaluation import load_ecrs
    return {e["id"]: e for e in load_ecrs()}


_ = (ChangeRequest, Research, RiskAssessment)
