"""MCP server with Kestrel's engineering tools.

The agents in this repo call these tools through an MCP client, the same
way Claude Desktop or any other MCP host could:

    python -m changeflow.mcp_server                 # stdio
    python -m changeflow.mcp_server --http 8001     # streamable HTTP at /mcp
"""
from __future__ import annotations

import argparse

from mcp.server.mcpserver import MCPServer

from . import knowledge as kb

server = MCPServer("kestrel-engineering", instructions=(
    "Read-only access to Kestrel Drive Systems' design guidelines, parts database and task catalog. "
    "Cite guideline sections by their id (doc#Heading)."))


@server.tool()
def search_guidelines(query: str, k: int = 5) -> dict:
    """Search the engineering guidelines. Returns the best-matching sections with their ids (doc#Heading)."""
    k = max(1, min(int(k), 10))
    return {"results": [{"id": s.id, "title": s.title, "heading": s.heading, "text": s.text, "score": round(sc, 4)}
                        for s, sc in kb.index().search(query, k)]}


@server.tool()
def get_section(section_id: str) -> dict:
    """Full text of one guideline section, by id (doc#Heading)."""
    s = kb.section(section_id)
    if s is None:
        return {"error": f"unknown section {section_id}"}
    return {"id": s.id, "title": s.title, "heading": s.heading, "text": s.text}


@server.tool()
def get_part(part_id: str) -> dict:
    """Parts database record: ASIL rating, material, supplier, single-source flag, cost, volume, programs."""
    p = kb.parts().get(part_id.strip().upper())
    return p if p else {"error": f"unknown part {part_id}"}


@server.tool()
def find_parts(text: str) -> dict:
    """Find parts mentioned in free text, by part number (KD-1234) or by name."""
    return {"parts": kb.find_parts(text)}


@server.tool()
def get_task_catalog() -> dict:
    """Work packages that can be planned, with owner, duration in weeks, prerequisite tasks and the guideline
    section that requires them; plus the risk categories."""
    return kb.task_catalog()


@server.tool()
def approval_authority(cost_eur: float) -> dict:
    """Who approves the budget for a change with this cost impact (EUR)."""
    return {"cost_eur": cost_eur, "approver": kb.approval_authority(cost_eur),
            "needs_human_signoff": cost_eur > 100_000}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--http", type=int, help="serve streamable HTTP on this port instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    if a.http:
        server.run(transport="streamable-http", host=a.host, port=a.http)
    else:
        server.run()


if __name__ == "__main__":
    main()
