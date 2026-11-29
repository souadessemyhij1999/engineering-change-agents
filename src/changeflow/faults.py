"""Fault injection for reliability tests.

`FaultPlan` decides, deterministically from a seed, whether a given call
fails. It's shared by the tool client and the LLM client so an evaluation
can say "30 % of tool calls fail" and get the same failures on every run.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field


class TransientError(RuntimeError):
    """An error worth retrying: timeouts, 5xx, a dropped connection."""


@dataclass
class FaultPlan:
    tool_error_rate: float = 0.0       # tool call raises TransientError
    tool_slow_rate: float = 0.0        # tool call hangs past its timeout
    llm_error_rate: float = 0.0
    agent_error_rate: float = 0.0      # the agent step itself crashes (bad output, exception)
    slow_seconds: float = 5.0
    seed: int = 0
    _rnd: random.Random = field(default=None, repr=False)

    def __post_init__(self):
        self._rnd = random.Random(self.seed)

    @property
    def active(self) -> bool:
        return any((self.tool_error_rate, self.tool_slow_rate, self.llm_error_rate, self.agent_error_rate))

    def tool_delay(self) -> float:
        """Seconds an injected slow tool call should hang (0 = no hang).
        The delay happens inside the tool call, so the tool timeout applies."""
        return self.slow_seconds if self._rnd.random() < self.tool_slow_rate else 0.0

    def maybe_fail(self, kind: str) -> None:
        if kind == "tool":
            if self._rnd.random() < self.tool_error_rate:
                raise TransientError("injected tool failure")
        elif kind == "llm" and self._rnd.random() < self.llm_error_rate:
            raise TransientError("injected LLM failure")
        elif kind == "agent" and self._rnd.random() < self.agent_error_rate:
            raise TransientError("injected agent failure")


NO_FAULTS = FaultPlan()
