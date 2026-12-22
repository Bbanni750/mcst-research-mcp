"""서버 종료(lifespan) 처리 테스트."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import server
from mcst_stat_mcp.cache import ResponseCache
from mcst_stat_mcp.client import McstClient
from mcst_stat_mcp.config import Settings


@pytest.mark.anyio
async def test_real_client_is_closed_when_session_ends(tmp_path):
    settings = Settings(api_key="TESTKEY1234567890ABC", cache_dir=tmp_path, cache_ttl_seconds=60)
    client = McstClient(
        settings,
        cache=ResponseCache(tmp_path, 60),
        transport=httpx2.MockTransport(lambda r: httpx2.Response(200, json={})),
    )
    server.set_client(client)
    try:
        async with Client(server.mcp) as c:
            await c.list_tools()
        assert server._state.client is None  # 종료 시 정리됨
        assert client._http.is_closed
    finally:
        server.set_client(None)


@pytest.mark.anyio
async def test_fake_client_is_left_alone():
    fake = object()
    server.set_client(fake)
    try:
        async with Client(server.mcp) as c:
            await c.list_tools()
        assert server._state.client is fake
    finally:
        server.set_client(None)
