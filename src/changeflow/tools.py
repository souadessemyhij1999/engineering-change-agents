"""How agents call tools.

`MCPTools` talks to the MCP server (in-process by default, or over HTTP)
from synchronous LangGraph nodes: one background event loop holds the MCP
session open, and every call has a timeout. `LocalTools` is the degraded
fallback that reads the same knowledge directly when the MCP server is
unreachable; agents that end up on it say so in their output.
"""
from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import TimeoutError as FutureTimeout

from . import knowledge as kb
from .config import get_settings
from .faults import NO_FAULTS, FaultPlan, TransientError
from .tracing import Tracer

TOOL_NAMES = ["search_guidelines", "get_section", "get_part", "find_parts", "get_task_catalog", "approval_authority"]


class _Loop:
    """A background asyncio loop with one long-lived MCP client session."""

    _lock = threading.Lock()
    _instances: dict[str, _Loop] = {}

    def __init__(self, target: str):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True, name=f"mcp-{target}")
        self.thread.start()
        self.target = target
        self.client = None
        self.ready = asyncio.run_coroutine_threadsafe(self._connect(), self.loop)
        self.ready.result(timeout=60)

    async def _connect(self):
        from mcp import Client
        if self.target == "inprocess":
            from .mcp_server import server
            target = server
        else:
            target = self.target
        self._cm = Client(target)
        self.client = await self._cm.__aenter__()
        self.tools = [{"name": t.name, "description": t.description or "",
                       "input_schema": getattr(t, "input_schema", None) or t.inputSchema}
                      for t in (await self.client.list_tools()).tools]

    @classmethod
    def get(cls, target: str) -> _Loop:
        with cls._lock:
            if target not in cls._instances:
                cls._instances[target] = cls(target)
            return cls._instances[target]

    @classmethod
    def reset(cls, target: str):
        with cls._lock:
            cls._instances.pop(target, None)

    def call(self, name: str, args: dict, timeout: float, delay: float = 0.0) -> dict:
        async def go():
            if delay:
                await asyncio.sleep(delay)          # injected hang, inside the timeout
            return await self.client.call_tool(name, args)
        fut = asyncio.run_coroutine_threadsafe(go(), self.loop)
        try:
            res = fut.result(timeout=timeout)
        except FutureTimeout:
            fut.cancel()
            raise TransientError(f"tool {name} timed out after {timeout:.0f}s") from None
        if res.is_error:
            text = " ".join(getattr(c, "text", "") for c in res.content)
            raise ToolError(f"{name}: {text[:300]}")
        if res.structured_content:
            data = res.structured_content
            return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data
        text = "".join(getattr(c, "text", "") for c in res.content)
        return json.loads(text) if text.strip().startswith(("{", "[")) else {"text": text}


class ToolError(RuntimeError):
    """The tool ran and said no (bad argument). Not worth retrying."""


class MCPTools:
    degraded = False

    def __init__(self, tracer: Tracer, faults: FaultPlan = NO_FAULTS, target: str | None = None):
        self.tracer, self.faults = tracer, faults
        self.target = target or get_settings().mcp_server
        self.timeout = get_settings().tool_timeout_s

    def call(self, name: str, **args) -> dict:
        with self.tracer.span("tool", name, args=args, via="mcp") as sp:
            self.faults.maybe_fail("tool")
            delay = self.faults.tool_delay()
            if delay:
                sp["attrs"]["injected_delay_s"] = delay
            try:
                out = _Loop.get(self.target).call(name, args, self.timeout, delay)
            except (ConnectionError, OSError) as e:
                _Loop.reset(self.target)
                raise TransientError(f"MCP server unreachable: {e}") from e
            sp["attrs"]["result_size"] = len(json.dumps(out, default=str))
            return out

    def tool_definitions(self) -> list[dict]:
        """Tool names, descriptions and JSON schemas as the MCP server lists them,
        in the shape the Anthropic API expects."""
        return _Loop.get(self.target).tools

    # convenience wrappers used by the rule-based agents
    def search(self, query: str, k: int = 5) -> list[dict]:
        return self.call("search_guidelines", query=query, k=k)["results"]

    def part(self, part_id: str) -> dict:
        return self.call("get_part", part_id=part_id)

    def find_parts(self, text: str) -> list[dict]:
        return self.call("find_parts", text=text)["parts"]

    def catalog(self) -> dict:
        return self.call("get_task_catalog")

    def section(self, section_id: str) -> dict:
        return self.call("get_section", section_id=section_id)


class LocalTools(MCPTools):
    """Same interface, no MCP: reads the knowledge base directly. Used as the
    last fallback when the tool server keeps failing."""

    degraded = True

    def call(self, name: str, **args) -> dict:
        from . import mcp_server as srv
        with self.tracer.span("tool", name, args=args, via="local-fallback"):
            fn = {"search_guidelines": srv.search_guidelines, "get_section": srv.get_section, "get_part": srv.get_part,
                  "find_parts": srv.find_parts, "get_task_catalog": srv.get_task_catalog,
                  "approval_authority": srv.approval_authority}[name]
            return fn(**args)


_ = kb
