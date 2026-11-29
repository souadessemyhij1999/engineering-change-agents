from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


def _root() -> Path:
    here = Path(__file__).resolve().parents[2]
    return here if (here / "configs").is_dir() else Path.cwd()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CHANGEFLOW_", env_file=".env", extra="ignore")

    root: Path = _root()
    # SQLite for a laptop, PostgreSQL in Docker/CI. Also used for LangGraph checkpoints.
    database_url: str = "sqlite:///changeflow.db"
    # "offline": rule-based agents only (no key needed). "llm": Claude first, rules as last fallback.
    mode: str = "offline"
    primary_model: str = "claude-sonnet-5-5"
    fallback_model: str = "claude-haiku-5-5"
    anthropic_api_key: str = ""          # falls back to ANTHROPIC_API_KEY
    # Where the agents find their tools. "inprocess" runs the MCP server inside this process;
    # a URL (http://host:8001/mcp) talks to a separately running server.
    mcp_server: str = "inprocess"
    tool_timeout_s: float = 20.0
    llm_timeout_s: float = 90.0
    node_timeout_s: float = 240.0
    retries: int = 2                     # extra attempts per strategy on transient errors
    review_cost_threshold_eur: float = 100_000
    langfuse_enabled: bool = False
    api_token: str = ""
    cache_dir: Path = Path(".cache/llm")

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def yaml(self, *parts: str) -> dict:
        return yaml.safe_load(self.path(*parts).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
