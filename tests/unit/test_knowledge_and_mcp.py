import asyncio

from mcp import Client

from changeflow import knowledge as kb
from changeflow.mcp_server import server


def test_corpus_and_parts_load():
    assert len(kb.sections()) >= 35
    assert all("#" in s.id for s in kb.sections())
    assert kb.parts()["KD-4002"]["asil"] == "D"


def test_find_parts_by_id_and_name():
    found = {p["part_id"] for p in kb.find_parts("change KD-1010 and the coolant pump")}
    assert found == {"KD-1010", "KD-5001"}


def test_search_finds_the_rule_section():
    hits = [s.id for s, _ in kb.index().search("inverter switching frequency 16 kHz", 3)]
    assert "emc-and-electrical#Switching frequency" in hits


def test_approval_limits():
    assert kb.approval_authority(5_000) == "engineering_lead"
    assert kb.approval_authority(10_000) == "engineering_lead"
    assert kb.approval_authority(50_000) == "program_manager"
    assert kb.approval_authority(250_000) == "steering_committee"
    assert kb.approval_authority(None) is None


def test_mcp_server_over_the_protocol():
    async def go():
        async with Client(server) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            r = await c.call_tool("get_part", {"part_id": "kd-2010"})
            return names, r
    names, r = asyncio.run(go())
    assert {"search_guidelines", "get_section", "get_part", "find_parts", "get_task_catalog",
            "approval_authority"} <= names
    assert not r.is_error and "Motor temperature sensor" in r.content[0].text


def test_task_catalog_sources_exist():
    ids = {s.id for s in kb.sections()}
    for name, t in kb.task_catalog()["tasks"].items():
        assert t["source"] in ids, name
