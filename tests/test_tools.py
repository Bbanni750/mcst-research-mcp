"""MCP 도구 테스트 — 가짜 API 클라이언트를 끼워 MCP 클라이언트로 실제 도구 호출을 해 본다."""

import json

import pytest
from mcp import Client

from mcst_stat_mcp import server
from mcst_stat_mcp.client import ERROR_MESSAGES, McstApiError

CATS = [
    {"statsClsfNo": "STBL-1014253", "statsClsfNm": "관광", "lwrClsfEn": "Y", "sortSeq": "5"},
    {"statsClsfNo": "STBL-1014250", "statsClsfNm": "문화", "lwrClsfEn": "Y", "sortSeq": "2"},
    {"statsClsfNo": "STBL-1025445", "statsClsfNm": "문화지표통계", "lwrClsfEn": "Y", "sortSeq": "9"},
]
CHILDREN = {
    "STBL-1014250": [
        {"statsClsfNo": "STBL-1014264", "statsClsfNm": "국민여가활동조사", "lwrClsfEn": "Y", "sortSeq": "1"},
    ],
    "STBL-1014253": [
        {"statsClsfNo": "STBL-1014282", "statsClsfNm": "국민여행조사", "lwrClsfEn": "Y", "sortSeq": "1"},
    ],
    "STBL-1025445": [],
    "STBL-1014264": [
        {"statsClsfNo": "STBL-1019931", "statsClsfNm": "국민여가생활 실태", "lwrClsfEn": "Y", "sortSeq": "1"},
        {"statsClsfNo": "STBL-1027879", "statsClsfNm": "2010년 이전 통계표", "lwrClsfEn": "Y", "sortSeq": "4"},
    ],
    "STBL-1019931": [
        {"statsClsfNo": "STBL-1028357", "statsClsfNm": "문화예술참여활동", "lwrClsfEn": None, "sortSeq": "2"},
        {"statsClsfNo": "STBL-1028353", "statsClsfNm": "문화예술관람활동", "lwrClsfEn": None, "sortSeq": "1"},
    ],
    "STBL-1028353": [],
}


class FakeClient:
    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on or {}

    async def get_categories(self):
        self.calls.append(("cats",))
        return CATS

    async def get_classifications(self, cid):
        self.calls.append(("clsf", cid))
        if cid in self.fail_on:
            code = self.fail_on[cid]
            raise McstApiError(code, ERROR_MESSAGES[code], "getStatsClsfList")
        if cid not in CHILDREN:
            raise McstApiError("1", ERROR_MESSAGES["1"], "getStatsClsfList")
        return CHILDREN[cid]


@pytest.fixture
def fake():
    f = FakeClient()
    server.set_client(f)
    yield f
    server.set_client(None)


async def call(name, args=None):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args or {})


@pytest.mark.anyio
async def test_tools_registered_with_descriptions_and_readonly():
    async with Client(server.mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    assert {"list_stat_categories", "browse_stat_tree"} <= set(tools)
    for name in ("list_stat_categories", "browse_stat_tree"):
        assert tools[name].description
        assert tools[name].annotations.read_only_hint is True
    assert tools["browse_stat_tree"].input_schema["required"] == ["node_id"]


@pytest.mark.anyio
async def test_list_stat_categories(fake):
    r = await call("list_stat_categories")
    assert not r.is_error
    data = r.structured_content
    names = [c["name"] for c in data["categories"]]
    assert names == ["문화", "관광", "문화지표통계"]  # sortSeq 순
    culture = data["categories"][0]
    assert culture["stats"] == [{"name": "국민여가활동조사", "id": "STBL-1014264"}]
    assert data["categories"][2]["note"] == "하위 통계 없음"
    assert "비공식" in data["notice"]
    assert json.loads(r.content[0].text) == data  # 글 결과와 구조화 결과가 같음


@pytest.mark.anyio
async def test_list_stat_categories_partial_failure(monkeypatch):
    f = FakeClient(fail_on={"STBL-1014253": "2"})
    server.set_client(f)
    try:
        r = await call("list_stat_categories")
    finally:
        server.set_client(None)
    assert not r.is_error
    tour = [c for c in r.structured_content["categories"] if c["name"] == "관광"][0]
    assert tour["stats"] == [] and "가져오지 못했습니다" in tour["note"]


@pytest.mark.anyio
async def test_browse_kinds_and_path(fake):
    await call("list_stat_categories")
    await call("browse_stat_tree", {"node_id": "1014264"})  # 숫자만 입력
    r = await call("browse_stat_tree", {"node_id": "STBL-1019931"})
    d = r.structured_content
    assert d["node_id"] == "STBL-1019931"
    assert d["path"] == "문화 > 국민여가활동조사 > 국민여가생활 실태"
    assert [i["id"] for i in d["items"]] == ["STBL-1028353", "STBL-1028357"]
    assert {i["kind"] for i in d["items"]} == {"통계표"}
    assert d["counts"] == {"분류": 0, "통계표": 2}
    assert "통계표" in d["next_step"]


@pytest.mark.anyio
async def test_browse_classes_only(fake):
    d = (await call("browse_stat_tree", {"node_id": "STBL-1014264"})).structured_content
    assert d["counts"] == {"분류": 2, "통계표": 0}
    assert "browse_stat_tree" in d["next_step"]
    assert d["path"] is None or isinstance(d["path"], str)


@pytest.mark.anyio
async def test_browse_leaf_returns_message_not_error(fake):
    r = await call("browse_stat_tree", {"node_id": "STBL-1028353"})
    assert not r.is_error
    assert r.structured_content["items"] == []
    assert "통계표 ID" in r.structured_content["message"]


@pytest.mark.anyio
async def test_browse_bad_id_rejected_before_api(fake):
    r = await call("browse_stat_tree", {"node_id": "국민여가"})
    assert r.is_error
    assert "ID 형식" in r.content[0].text
    assert fake.calls == []


@pytest.mark.anyio
async def test_browse_unknown_id_gives_korean_error(fake):
    r = await call("browse_stat_tree", {"node_id": "STBL-9999999"})
    assert r.is_error
    assert "찾을 수 없" in r.content[0].text


@pytest.mark.anyio
async def test_missing_key_is_tool_error_not_crash(monkeypatch, tmp_path):
    from mcst_stat_mcp import config

    server.set_client(None)
    monkeypatch.delenv("MCST_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_env_file", lambda: None)
    r = await call("list_stat_categories")
    assert r.is_error
    assert "MCST_API_KEY" in r.content[0].text
