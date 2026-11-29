"""Claude client used by the LLM agents.

* every call is a span with tokens and cost (prices from configs/pricing.yaml)
* rate limits, timeouts, overload and 5xx become TransientError, so the
  resilience layer retries them and then falls back to the next strategy
* `structured()` asks for JSON, validates it with pydantic and gives the
  model one chance to fix its own output
* a disk cache keyed on the full request, so re-running an evaluation
  doesn't pay twice
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from pydantic import BaseModel, ValidationError

from .config import get_settings
from .faults import NO_FAULTS, FaultPlan, TransientError
from .tracing import Tracer


def price(model: str, input_tokens: int, output_tokens: int) -> float:
    table = get_settings().yaml("configs", "pricing.yaml")["models"]
    p = table.get(model) or table.get("default", {})
    return input_tokens / 1e6 * p.get("input_per_mtok", 0) + output_tokens / 1e6 * p.get("output_per_mtok", 0)


def extract_json(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(raw)


class LLMClient:
    def __init__(self, model: str, tracer: Tracer, faults: FaultPlan = NO_FAULTS, max_tokens: int = 2000,
                 cache: bool = True):
        import anthropic
        key = get_settings().anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        self.client = anthropic.Anthropic(api_key=key, max_retries=0, timeout=get_settings().llm_timeout_s)
        self.model, self.tracer, self.faults, self.max_tokens, self.cache = model, tracer, faults, max_tokens, cache
        self.cache_dir = get_settings().cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def create(self, system: str, messages: list[dict], tools: list[dict] | None = None) -> dict:
        import anthropic
        payload = {"model": self.model, "system": system, "messages": messages, "tools": tools or [],
                   "max_tokens": self.max_tokens}
        key = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        path = self.cache_dir / f"{key}.json"
        with self.tracer.span("llm", self.model, cached=False) as sp:
            self.faults.maybe_fail("llm")
            if self.cache and path.exists():
                out = json.loads(path.read_text())
                sp["attrs"]["cached"] = True
            else:
                kw = dict(model=self.model, system=system, messages=messages, max_tokens=self.max_tokens,
                          temperature=0.0)
                if tools:
                    kw["tools"] = tools
                try:
                    msg = self.client.messages.create(**kw)
                except (anthropic.APITimeoutError, anthropic.APIConnectionError, anthropic.RateLimitError,
                        anthropic.InternalServerError) as e:
                    raise TransientError(f"{type(e).__name__}: {e}") from e
                except anthropic.APIStatusError as e:
                    if e.status_code in (408, 409, 429, 500, 502, 503, 504, 529):
                        raise TransientError(f"HTTP {e.status_code}") from e
                    raise
                out = {"content": [b.model_dump() for b in msg.content], "stop_reason": msg.stop_reason,
                       "input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
                if self.cache:
                    path.write_text(json.dumps(out))
            sp["input_tokens"], sp["output_tokens"] = out["input_tokens"], out["output_tokens"]
            # cached calls are reported with their original cost, so runs stay comparable
            sp["cost_usd"] = price(self.model, out["input_tokens"], out["output_tokens"])
            out["text"] = "".join(b.get("text", "") for b in out["content"] if b.get("type") == "text")
            return out

    def structured(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        spec = json.dumps(schema.model_json_schema())
        sys = f"{system}\n\nReply with one JSON object only, matching this JSON schema:\n{spec}"
        messages = [{"role": "user", "content": user}]
        out = self.create(sys, messages)
        try:
            return schema.model_validate(extract_json(out["text"]))
        except (ValueError, ValidationError) as e:
            messages += [{"role": "assistant", "content": out["text"]},
                         {"role": "user", "content": f"That JSON was invalid: {str(e)[:800]}\nReply with the corrected "
                                                     "JSON object only."}]
            out = self.create(sys, messages)
            return schema.model_validate(extract_json(out["text"]))      # a second failure propagates
