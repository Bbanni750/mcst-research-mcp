"""원격(HTTP) MCP 서버 테스트 — 노출 도구, 작은 칸 숨김, 최솟값·최댓값·경로 제거, CLI 안전장치.

가짜 MDSS 파일(local_fixtures)만 쓴다. HTTP 전송 자체는 SDK가 맡으므로 같은 프로세스 MCP Client로 시험한다.
"""

from __future__ import annotations

import json
import sys

import pytest
from local_fixtures import build_data_dir, respondents
from mcp import Client

from mcst_stat_mcp import main as cli_main
from mcst_stat_mcp.config import LocalSettings
from mcst_stat_mcp.local.store import LocalStore
from mcst_stat_mcp.remote import RemoteState, create_remote_server, protect_query

NEW_ID = "테스트조사-시설-2024"


@pytest.fixture
def remote(tmp_path):
    data_dir = build_data_dir(tmp_path / "mcst-data")
    store = LocalStore(LocalSettings(data_dir=data_dir, db_path=tmp_path / "db" / "local.duckdb"))
    store.load()
    return create_remote_server(RemoteState(store=store, min_cell=5)), tmp_path


async def call(server, name, args):
    async with Client(server) as c:
        r = await c.call_tool(name, args)
    return r


@pytest.mark.anyio
async def test_only_remote_read_tools_are_exposed(remote):
    server, _ = remote
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == {"list_remote_datasets", "describe_remote_dataset", "query_remote_dataset"}
    # 통계표 도구(운영자 키 중계 방지)와 적재 도구는 원격에 없다
    assert not names & {"get_table_data", "search_stat_tables", "load_local_files", "get_api_key_guide"}


@pytest.mark.anyio
async def test_listing_has_no_operator_paths(remote):
    server, tmp_path = remote
    for name, args in (("list_remote_datasets", {}), ("describe_remote_dataset", {"dataset_id": NEW_ID})):
        r = await call(server, name, args)
        assert not r.is_error
        text = r.content[0].text
        assert "data_dir" not in r.structured_content
        assert str(tmp_path) not in text and str(tmp_path).replace("\\", "\\\\") not in text


@pytest.mark.anyio
async def test_small_cells_are_suppressed_in_distribution(remote):
    server, _ = remote
    r = await call(server, "query_remote_dataset", {"dataset_id": NEW_ID, "target": "Q1", "group_by": ["지역"]})
    d = r.structured_content
    assert d["remote"]["min_cell"] == 5 and d["remote"]["suppressed_cells"] > 0
    for g in d["results"]:
        for c in g["categories"]:
            if c.get("suppressed"):
                assert c["n"] == "<5" and c["percent"] is None and c["weighted_sum"] is None
            else:
                assert isinstance(c["n"], int) and c["n"] >= 5
    assert any("숨겼습니다" in n for n in d["notes"])
    assert "운영자 서버" in d["source"]["computed"]


@pytest.mark.anyio
async def test_whole_small_group_is_suppressed(remote):
    server, _ = remote
    # 성별=남자 & 지역=서울 → 응답자 수가 5보다 작은 그룹이 나오도록 좁힘
    rows = [x for x in respondents() if x["SQ1"] == 1 and x["AREA"] == 1 and x["Q1"] == 1]
    assert 0 < len(rows) < 5
    r = await call(server, "query_remote_dataset", {
        "dataset_id": NEW_ID, "target": "Q1", "filters": {"SQ1": ["1"], "AREA": ["1"], "Q1": ["1"]},
    })
    item = r.structured_content["results"][0]
    assert item["suppressed"] is True and item["n"] == "<5"
    assert all(c.get("suppressed") and "percent" not in c for c in item["categories"])


@pytest.mark.anyio
async def test_numeric_hides_min_max_and_small_groups(remote):
    server, _ = remote
    r = await call(server, "query_remote_dataset", {
        "dataset_id": NEW_ID, "target": "연령", "stat": "mean", "group_by": ["Q1"], "filters": {"AREA": ["1"]},
    })
    d = r.structured_content
    assert all("min" not in g and "max" not in g for g in d["results"])
    small = [g for g in d["results"] if g.get("suppressed")]
    assert small and all(g["mean"] is None and g["n"] == "<5" for g in small)
    assert any("최솟값" in n for n in d["notes"])


def test_protect_query_does_not_change_original():
    original = {"results": [{"n": 3, "min": 1, "max": 9, "mean": 5.0}], "source": {}}
    snapshot = json.dumps(original)
    out = protect_query(original, 5)
    assert json.dumps(original) == snapshot
    assert out["results"][0] == {"n": "<5", "mean": None, "suppressed": True}


@pytest.mark.anyio
async def test_errors_are_tool_errors(remote):
    server, _ = remote
    r = await call(server, "query_remote_dataset", {"dataset_id": "없는것", "target": "Q1"})
    assert r.is_error and "데이터셋" in r.content[0].text


@pytest.mark.anyio
async def test_guidance_uses_remote_tool_names(remote):
    """원격 사용자에게 없는 로컬 도구(…_local_…, load_local_files) 이름으로 안내하지 않는다."""
    server, _ = remote
    r = await call(server, "query_remote_dataset", {"dataset_id": NEW_ID, "target": "없는변수"})
    assert r.is_error
    text = r.content[0].text
    assert "describe_remote_dataset" in text and "_local_" not in text
    for name, args in (
        ("list_remote_datasets", {}),
        ("describe_remote_dataset", {"dataset_id": NEW_ID, "limit": 3}),
        ("query_remote_dataset", {"dataset_id": NEW_ID, "target": "Q1"}),
    ):
        r = await call(server, name, args)
        assert not r.is_error
        body = r.content[0].text
        assert "_local_" not in body and "load_local_files" not in body, name


def test_remote_text_rewrites_only_tool_names():
    from mcst_stat_mcp.remote import remote_text

    assert remote_text("load_local_files로 적재한 뒤 describe_local_dataset을 보세요") == (
        "운영자 명령 mcst-stat-mcp load로 적재한 뒤 describe_remote_dataset을 보세요"
    )
    assert remote_text("연극 25.1%") == "연극 25.1%"


# ---- CLI 안전장치 ----

def _run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["mcst-stat-mcp", *args])
    for name in ("MCST_REMOTE_SECRET", "MCST_ALLOWED_HOSTS", "MCST_REMOTE_TOOLS", "MCST_REMOTE_STATELESS", "PORT"):
        monkeypatch.delenv(name, raising=False)
    cli_main()


@pytest.mark.parametrize(
    "args",
    [
        ("serve", "--host", "0.0.0.0"),  # 외부에 열면서 비밀 주소 없음
        ("serve", "--allowed-host", "x.example.com"),  # 터널 주소를 쓰면서 비밀 주소 없음
        ("serve", "--secret", "short"),  # 너무 짧은 비밀 값
        ("serve", "--secret", "x" * 20, "--min-cell", "0"),
        ("serve", "--tools", "everything", "--secret", "x" * 20),  # 없는 도구 범위
        ("serve", "--tools", "full", "--host", "0.0.0.0"),  # 본인 전용도 외부에 열면 비밀 주소 필수
        ("unknown-command",),
    ],
)
def test_cli_refuses_unsafe_or_wrong(monkeypatch, args):
    with pytest.raises(SystemExit) as e:
        _run_cli(monkeypatch, *args)
    assert e.value.code == 2


def test_cli_new_secret(monkeypatch, capsys):
    _run_cli(monkeypatch, "new-secret")
    secret = capsys.readouterr().out.strip()
    assert len(secret) >= 24 and " " not in secret


def test_cli_refuses_bad_tools_env(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["mcst-stat-mcp", "serve", "--secret", "x" * 20])
    monkeypatch.setenv("MCST_REMOTE_TOOLS", "everything")
    with pytest.raises(SystemExit) as e:
        cli_main()
    assert e.value.code == 2


# ---- 운영자 본인 전용 원격 서버(--tools full, Cloud Run) ----

@pytest.mark.anyio
async def test_personal_server_has_all_tools_but_loading():
    from mcst_stat_mcp import server as stdio
    from mcst_stat_mcp.remote import PERSONAL_EXCLUDED_TOOLS, create_personal_server

    async with Client(stdio.mcp) as c:
        local_names = {t.name for t in (await c.list_tools()).tools}
    personal = create_personal_server()
    async with Client(personal) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == local_names - PERSONAL_EXCLUDED_TOOLS
    assert "get_table_data" in names and "kobis_box_office" in names and "query_local_dataset" in names
    assert "load_local_files" not in names
    # stdio 서버 객체는 그대로(적재 도구가 남아 있음)
    assert "load_local_files" in local_names
    assert "운영자 본인 전용" in (personal.instructions or "")


SECRET = "s" * 24
RUN_HOST = "mcst-stat-123456789.asia-northeast3.run.app"
INIT = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
}
HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


@pytest.fixture
def personal_http():
    from starlette.testclient import TestClient

    from mcst_stat_mcp.remote import build_http_app, create_personal_server

    app = build_http_app(create_personal_server(), secret=SECRET, allowed_hosts=[RUN_HOST], host="0.0.0.0", stateless=True)
    with TestClient(app, base_url=f"https://{RUN_HOST}") as client:
        yield client


def test_personal_http_stateless_round_trip(personal_http):
    r = personal_http.post(f"/mcp/{SECRET}", json=INIT, headers=HEADERS)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")  # SSE가 아니라 JSON 한 번
    assert r.json()["result"]["serverInfo"]["name"] == "mcst-stat"
    assert "mcp-session-id" not in {k.lower() for k in r.headers}  # 서버 메모리에 세션을 두지 않음
    # 세션 없이 바로 다음 요청(Cloud Run 인스턴스가 바뀌어도 동작)
    version = r.json()["result"]["protocolVersion"]
    r2 = personal_http.post(
        f"/mcp/{SECRET}", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        headers={**HEADERS, "mcp-protocol-version": version},
    )
    assert r2.status_code == 200
    names = {t["name"] for t in r2.json()["result"]["tools"]}
    assert "get_table_data" in names and "load_local_files" not in names


def test_personal_http_rejects_wrong_secret_and_host(personal_http):
    assert personal_http.post("/mcp", json=INIT, headers=HEADERS).status_code == 404
    assert personal_http.post(f"/mcp/{'t' * 24}", json=INIT, headers=HEADERS).status_code == 404
    other = personal_http.post(f"/mcp/{SECRET}", json=INIT, headers={**HEADERS, "host": "evil.example.com"})
    assert other.status_code == 421
    origin = personal_http.post(f"/mcp/{SECRET}", json=INIT, headers={**HEADERS, "origin": "https://evil.example.com"})
    assert origin.status_code == 403


@pytest.mark.anyio
async def test_personal_server_labels_where_data_was_computed(tmp_path, monkeypatch):
    """Cloud Run에서 돌 때는 출처의 집계 장소를 '사용자 PC'가 아니라 운영자 서버로 적는다."""
    from mcst_stat_mcp import server as stdio
    from mcst_stat_mcp.remote import create_personal_server

    data_dir = build_data_dir(tmp_path / "mcst-data")
    store = LocalStore(LocalSettings(data_dir=data_dir, db_path=tmp_path / "db" / "local.duckdb"))
    store.load()
    stdio.set_local_store(store)
    try:
        personal = create_personal_server()
        args = {"dataset_id": NEW_ID, "target": "Q1", "group_by": ["지역"]}
        async with Client(personal) as c:
            local_src = (await c.call_tool("query_local_dataset", args)).structured_content["source"]
            monkeypatch.setenv("MCST_INSTALL", "cloudrun")
            run_src = (await c.call_tool("query_local_dataset", args)).structured_content["source"]
    finally:
        stdio.set_local_store(None)
    assert "사용자 PC" in local_src["computed"] and "사용자 PC" in local_src["citation"]
    assert "Cloud Run" in run_src["computed"] and "운영자 서버" in run_src["citation"]
    assert "이 PC" not in run_src["note"]
