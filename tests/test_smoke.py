"""서버가 만들어지고 MCP 클라이언트가 연결되는지만 확인하는 기본 테스트."""

import pytest
from mcp import Client

from mcst_stat_mcp.server import mcp


@pytest.mark.anyio
async def test_client_connects_and_lists_tools():
    async with Client(mcp) as client:
        result = await client.list_tools()
        assert isinstance(result.tools, list)
