"""모든 도구의 입력 규격, 모르는 입력, 숫자 범위, 시간 제한, 한국 시각을 확인한다."""

import asyncio
import re
import subprocess
import sys
import time

import pytest
from jsonschema import Draft202012Validator
from mcp import Client

from mcst_stat_mcp import contracts, use_korean_time
from mcst_stat_mcp.citations import CitedServer
from mcst_stat_mcp.remote import create_personal_server, create_remote_server
from mcst_stat_mcp.server import mcp

# 설명에 ' | '가 있지만 값이 열려 있는 입력(일부만 예로 든 것)
OPEN = {("yearbook_scan_search", "year"), ("kobis_codes", "group"), ("game_ratings", "rating"), ("tour_related_spots", "category")}


async def tools(server=mcp):
    async with Client(server) as client:
        return (await client.list_tools()).tools


def listed(tool):
    """설명에서 '- 이름: a | b | c'로 적은 입력과 그 줄."""
    for line in (tool.description or "").split("\n"):
        m = re.match(r"\s*- (\w+):(.*)", line)
        if m and m[1] in tool.input_schema["properties"] and " | " in line:
            yield m[1], m[2]


@pytest.mark.anyio
@pytest.mark.parametrize("make", [lambda: mcp, create_personal_server, create_remote_server], ids=["stdio", "personal", "remote"])
async def test_every_schema_is_valid_and_closed(make):
    found = await tools(make())
    assert found
    for t in found:
        Draft202012Validator.check_schema(t.input_schema)
        if t.output_schema:
            Draft202012Validator.check_schema(t.output_schema)
        assert t.input_schema["additionalProperties"] is False, t.name


@pytest.mark.anyio
async def test_rules_match_tools_and_descriptions():
    found = {t.name: t for t in [*await tools(), *await tools(create_remote_server())]}
    for table in (contracts.CHOICES, contracts.RANGES):
        for name, params in table.items():
            assert set(params) <= set(found[name].input_schema["properties"]), name
    assert set(contracts.SECONDS) <= set(found)
    for t in found.values():
        for param, line in listed(t):
            if (t.name, param) in OPEN:
                continue
            values = contracts.CHOICES.get(t.name, {}).get(param)
            assert values, f"{t.name}.{param}: 설명에는 고를 값이 있는데 CHOICES에 없습니다"
            for v in values:
                assert re.search(rf"(?<!\w){re.escape(v)}(?!\w)", t.description) or t.name == "econ_get_data" and v == "SM", f"{t.name}.{param}: {v}가 설명에 없습니다"
        # 쪽 크기를 정하는 입력은 모두 범위가 있어야 한다
        for param in {"limit", "rows", "top", "item_limit", "page"} & set(t.input_schema["properties"]):
            prop = t.input_schema["properties"][param]
            assert "minimum" in prop, f"{t.name}.{param}: 범위가 없습니다"
            default = prop.get("default")
            assert default is None or prop["minimum"] <= default <= prop.get("maximum", default), f"{t.name}.{param}"


@pytest.mark.anyio
async def test_defaults_are_allowed_values():
    for t in await tools():
        for param, values in contracts.CHOICES.get(t.name, {}).items():
            assert t.input_schema["properties"][param].get("default") in (None, *values), f"{t.name}.{param}"


@pytest.mark.anyio
async def test_unknown_argument_is_an_error():
    async with Client(mcp) as client:
        r = await client.call_tool("yearbook_stats", {"kind": "공연", "regoin": "전북"})
        assert r.is_error and "regoin" in r.content[0].text and "region" in r.content[0].text


@pytest.mark.anyio
@pytest.mark.parametrize(("tool", "args", "word"), [
    ("yearbook_stats", {"kind": "공연", "limit": 201}, "1~200"), ("yearbook_stats", {"kind": "공연", "limit": 0}, "1~200"),
    ("bid_search", {"page": 0}, "1 이상"), ("council_minutes_read", {"minutes_id": "x", "context": 4}, "0~3"),
])
async def test_out_of_range_is_an_error(tool, args, word):
    async with Client(mcp) as client:
        r = await client.call_tool(tool, args)
        assert r.is_error and word in r.content[0].text


@pytest.mark.anyio
async def test_slow_tool_is_stopped(monkeypatch):
    server, done = CitedServer("t"), []

    @server.tool()
    async def slow(n: int = 1) -> dict:
        """느린 도구"""
        await asyncio.sleep(30)
        done.append(n)
        return {}

    monkeypatch.setitem(contracts.SECONDS, "slow", 0.2)
    async with Client(server) as client:
        start = time.monotonic()
        r = await client.call_tool("slow", {})
        assert r.is_error and "자료가 없다는 뜻은 아닙니다" in r.content[0].text
        assert time.monotonic() - start < 5 and not done


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows는 PC 시각을 그대로 쓴다")
def test_korean_time():
    code = "import mcst_stat_mcp, time; mcst_stat_mcp.use_korean_time(); print(time.timezone)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() == str(-9 * 3600)


def test_korean_time_is_safe_to_call_on_windows():
    if not hasattr(time, "tzset"):
        use_korean_time()
