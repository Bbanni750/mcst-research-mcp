"""실제 문화셈터 API를 1번 호출하는 테스트.

기본 `uv run pytest`에서는 실행되지 않는다. 실행: `uv run pytest -m live`
키(MCST_API_KEY 또는 .env)가 없으면 건너뛴다. 응답 데이터는 저장소에 남기지 않는다(임시 폴더 캐시).
"""

import dataclasses

import pytest

from mcst_stat_mcp.client import McstClient
from mcst_stat_mcp.config import ConfigError, load_settings

pytestmark = pytest.mark.live


@pytest.mark.anyio
async def test_live_categories(tmp_path):
    try:
        settings = load_settings()
    except ConfigError as e:
        pytest.skip(str(e))
    settings = dataclasses.replace(settings, cache_dir=tmp_path)
    async with McstClient(settings) as c:
        rows = await c.get_categories()
    ids = {r.get("statsClsfNo") for r in rows}
    assert "STBL-1014250" in ids  # 문화


@pytest.mark.anyio
async def test_live_tool_list_and_browse(tmp_path, monkeypatch):
    from mcp import Client

    from mcst_stat_mcp import server

    try:
        settings = load_settings()
    except ConfigError as e:
        pytest.skip(str(e))
    server.set_client(McstClient(dataclasses.replace(settings, cache_dir=tmp_path)))
    try:
        async with Client(server.mcp) as c:
            cats = (await c.call_tool("list_stat_categories", {})).structured_content
            culture = next(x for x in cats["categories"] if x["id"] == "STBL-1014250")
            assert any(s["id"] == "STBL-1014264" for s in culture["stats"])
            d = (await c.call_tool("browse_stat_tree", {"node_id": "1014264"})).structured_content
            assert d["path"] == "문화 > 국민여가활동조사"
            assert any(i["id"] == "STBL-1019931" and i["kind"] == "분류" for i in d["items"])
            s = (await c.call_tool(
                "search_stat_tables", {"keyword": "평일 여가시간", "stat_id": "국민여가활동조사"}
            )).structured_content
            assert "STBL-1026934" in [x["id"] for x in s["results"]]
            assert s["searched"]["complete"] is True
            st = (await c.call_tool("get_table_structure", {"table_id": "STBL-1026934"})).structured_content
            assert st["latest_year"] and "연령별" in [g["name"] for g in st["groups"]]
            assert st["link"].endswith("/subject01/STBL-1014264/stat/STBL-1026934")
            data = (await c.call_tool(
                "get_table_data", {"table_id": "STBL-1026934", "group": "연령별"}
            )).structured_content
            assert data["rows"] and data["source"]["stat_name"] == "국민여가활동조사"
            assert all(isinstance(v, (int, float)) or v is None
                       for row in data["rows"] for v in row["values"].values())
    finally:
        server.set_client(None)
