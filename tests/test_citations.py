"""출처 공개 테스트: 자료를 주는 도구는 빠짐없이 출처 문구를 붙이고, 조회 기록으로 대조할 수 있어야 한다."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from mcst_stat_mcp import citations, remote, server
from mcst_stat_mcp.citations import CATALOG_TOOLS, CitedServer, SourceLog

SRC = {"citation": "출처: 가짜기관", "table_name": "가짜표", "years": ["2020", "2021", "2022", "2023"], "link": "https://example.test/a"}


def test_every_tool_is_cited_or_listed_as_catalog():
    """새 도구를 만들고 출처를 빠뜨리면 여기서 걸린다."""
    for srv in (server.mcp, remote.create_remote_server()):
        for t in srv._tool_manager.list_tools():
            wrapped = t.fn.__qualname__ and hasattr(t.fn, "__wrapped__")
            assert wrapped != (t.name in CATALOG_TOOLS), t.name
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    manifest = json.loads((Path(__file__).parents[1] / "manifest.json").read_text(encoding="utf-8"))
    assert names == {t["name"] for t in manifest["tools"]}
    assert citations.DISCLAIMER in manifest["long_description"]


def test_instructions_and_personal_server():
    assert "활용 데이터" in server.mcp.instructions and "attribution" in remote.create_remote_server().instructions
    personal = {t.name: t for t in remote.create_personal_server()._tool_manager.list_tools()}
    assert hasattr(personal["bill_search"].fn, "__wrapped__") and "list_sources_used" in personal


def test_log_numbers_and_filter():
    now = [datetime(2026, 12, 22, 9, 0)]
    log = SourceLog(lambda: now[0])
    a = log.add("t", {"x": "1", "y": None}, SRC)
    now[0] += timedelta(minutes=90)
    b = log.add("t", {"x": "2"}, SRC)
    assert (a["number"], b["number"]) == (1, 2)
    assert [e["number"] for e in log.entries(minutes=60)] == [2] and [e["number"] for e in log.entries(numbers=[1])] == [1]
    again = log.add("t", {"x": "1", "page": 2}, SRC)
    assert again["number"] == 1 and "10:30" in again["reference"] and len(log.entries()) == 2
    assert again["reference"].startswith("[자료 1] 가짜기관 | 가짜표, 2020~2023(4개 시점) | 조회 조건: x=1 | 조회: 2026-12-22 10:30")
    assert again["reference"].endswith("https://example.test/a")


@pytest.mark.anyio
async def test_attached_to_result_and_listed():
    srv = CitedServer("t", source_log=SourceLog())

    @srv.tool()
    async def data(q: str, rows: int = 5) -> dict[str, Any]:
        return {"v": 1, "source": SRC}

    @srv.tool()
    async def forgot(q: str) -> dict[str, Any]:
        return {"v": 1}

    @srv.tool()
    async def fails(q: str) -> dict[str, Any]:
        raise ValueError("x")

    citations.register(srv, None)
    async with Client(srv) as c:
        d = (await c.call_tool("data", {"q": "관광"})).structured_content
        assert d["v"] == 1 and "q=관광" in d["attribution"]["reference"] and "활용 데이터" in d["attribution"]["required"]
        assert "직접 확인" in d["attribution"]["check_notice"]
        assert "출처 확인 필요" in (await c.call_tool("forgot", {"q": "a"})).structured_content["attribution"]["reference"]
        assert (await c.call_tool("fails", {"q": "a"})).is_error
        got = (await c.call_tool("list_sources_used", {})).structured_content
        assert got["count"] == 2 and got["sources"][0] == d["attribution"]["reference"] and got["disclaimer"] == citations.DISCLAIMER


@pytest.mark.anyio
async def test_shared_remote_keeps_no_log():
    srv = remote.create_remote_server()
    assert srv.source_log is None and "list_sources_used" not in {t.name for t in srv._tool_manager.list_tools()}
