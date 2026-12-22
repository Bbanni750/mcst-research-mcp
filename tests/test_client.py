"""client.py 테스트 — 인터넷 없이 가짜 응답(MockTransport)으로 검사한다."""

import json
import logging

import httpx2
import pytest

from mcst_stat_mcp.cache import ResponseCache
from mcst_stat_mcp.client import McstApiError, McstClient
from mcst_stat_mcp.config import Settings

FAKE_KEY = "TESTKEY1234567890ABC"


def ok(rows):
    return httpx2.Response(
        200, json={"rspnsRslt": {"rspnsCd": "0", "rspnsMsg": "NORMAL_SERVICE", "rspnsData": rows}}
    )


def api_error(code, msg):
    return httpx2.Response(
        200, json={"rspnsRslt": {"rspnsCd": code, "rspnsMsg": msg, "rspnsData": []}}
    )


class Server:
    """요청을 기록하고, 미리 정한 응답(또는 예외)을 순서대로 돌려주는 가짜 서버."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Sleeps:
    def __init__(self):
        self.calls = []

    async def __call__(self, s):
        self.calls.append(s)


def make_client(tmp_path, server, **kw):
    settings = Settings(api_key=FAKE_KEY, cache_dir=tmp_path / "cache", cache_ttl_seconds=3600)
    kw.setdefault("sleep", Sleeps())
    return McstClient(
        settings,
        cache=ResponseCache(settings.cache_dir, settings.cache_ttl_seconds),
        transport=httpx2.MockTransport(server),
        **kw,
    )


@pytest.mark.anyio
async def test_success_builds_official_url_and_returns_rows(tmp_path):
    rows = [{"statsClsfNo": "STBL-1014250", "statsClsfNm": "문화"}]
    server = Server(ok(rows))
    async with make_client(tmp_path, server) as c:
        assert await c.get_categories() == rows
    req = server.requests[0]
    assert req.url.scheme == "https"
    assert req.url.path == "/portal/openapi/stats/getStatsLclsfList"
    assert req.url.params["statsType"] == "01"
    assert req.url.params["ctfcnVl"] == FAKE_KEY


@pytest.mark.anyio
async def test_multiple_table_ids_joined_with_comma(tmp_path):
    server = Server(ok([]))
    async with make_client(tmp_path, server) as c:
        await c.get_table_data(["STBL-1", " STBL-2 "])
    assert server.requests[0].url.params["statsMngNo"] == "STBL-1,STBL-2"


@pytest.mark.anyio
async def test_success_is_cached_and_cache_has_no_key(tmp_path):
    server = Server(ok([{"x": 1}]))
    async with make_client(tmp_path, server) as c:
        await c.get_classifications("STBL-1014250")
        await c.get_classifications("STBL-1014250")
    assert len(server.requests) == 1
    files = list((tmp_path / "cache").glob("*.json"))
    assert len(files) == 1
    assert FAKE_KEY not in files[0].name
    assert FAKE_KEY not in files[0].read_text(encoding="utf-8")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "code,msg,expect",
    [
        ("1", "APPLICATION_ERROR", "찾을 수 없"),
        ("13", "LOWER_CLASSIFICATION_EXISTENCE", "하위 분류"),
        ("21", "TEMPORARILY_DISABLE_THE_SERVICEKEY_ERROR", "인증키"),
    ],
)
async def test_api_error_codes_raise_and_are_not_cached(tmp_path, code, msg, expect):
    server = Server(api_error(code, msg), api_error(code, msg))
    async with make_client(tmp_path, server) as c:
        for _ in range(2):
            with pytest.raises(McstApiError) as exc:
                await c.get_table_data(["STBL-1"])
            assert exc.value.code == code
            assert expect in str(exc.value)
            assert FAKE_KEY not in str(exc.value)
    assert len(server.requests) == 2  # 오류는 캐시하지 않으므로 다시 호출됨


@pytest.mark.anyio
async def test_http_400_non_json(tmp_path):
    server = Server(httpx2.Response(400, text="<html>Bad Request</html>"))
    async with make_client(tmp_path, server) as c:
        with pytest.raises(McstApiError) as exc:
            await c.get_categories()
    assert exc.value.code == "HTTP_400"
    assert len(server.requests) == 1  # 4xx는 재시도하지 않음


@pytest.mark.anyio
async def test_non_json_200(tmp_path):
    server = Server(httpx2.Response(200, text="not json"))
    async with make_client(tmp_path, server) as c:
        with pytest.raises(McstApiError) as exc:
            await c.get_categories()
    assert exc.value.code == "FORMAT"


@pytest.mark.anyio
async def test_timeout_then_success_retries_once(tmp_path):
    server = Server(httpx2.ReadTimeout("timeout"), ok([{"a": 1}]))
    async with make_client(tmp_path, server) as c:
        assert await c.get_categories() == [{"a": 1}]
    assert len(server.requests) == 2


@pytest.mark.anyio
async def test_server_error_then_success_retries_once(tmp_path):
    server = Server(httpx2.Response(503), ok([]))
    async with make_client(tmp_path, server) as c:
        assert await c.get_categories() == []
    assert len(server.requests) == 2


@pytest.mark.anyio
async def test_network_failure_message_hides_key(tmp_path):
    leaky = f"connect failed https://stat.mcst.go.kr/...&ctfcnVl={FAKE_KEY}"
    server = Server(httpx2.ConnectError(leaky), httpx2.ConnectError(leaky))
    async with make_client(tmp_path, server) as c:
        with pytest.raises(McstApiError) as exc:
            await c.get_categories()
    assert exc.value.code == "NETWORK"
    assert FAKE_KEY not in str(exc.value)
    assert exc.value.__cause__ is None  # 키가 담긴 원래 예외를 연결하지 않음
    assert exc.value.__suppress_context__ is True


@pytest.mark.anyio
async def test_waits_between_real_calls_but_not_for_cache(tmp_path):
    sleeps = Sleeps()
    t = [100.0]
    server = Server(ok([]), ok([]))
    async with make_client(tmp_path, server, sleep=sleeps, monotonic=lambda: t[0], min_interval=0.5) as c:
        await c.get_classifications("A")
        t[0] += 0.1
        await c.get_classifications("A")  # 캐시 → 대기 없음
        await c.get_classifications("B")  # 실제 호출 → 0.4초 대기
    assert len(server.requests) == 2
    assert sleeps.calls == [pytest.approx(0.4)]


@pytest.mark.anyio
async def test_logs_never_contain_key(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    server = Server(ok([]), api_error("21", "X"))
    async with make_client(tmp_path, server) as c:
        await c.get_categories()
        with pytest.raises(McstApiError):
            await c.get_classifications("A")
    assert caplog.records  # 로그가 실제로 남았는지
    for rec in caplog.records:
        assert FAKE_KEY not in rec.getMessage()


@pytest.mark.anyio
async def test_empty_table_ids_rejected(tmp_path):
    server = Server()
    async with make_client(tmp_path, server) as c:
        with pytest.raises(ValueError):
            await c.get_table_data([" ", ""])
    assert server.requests == []
