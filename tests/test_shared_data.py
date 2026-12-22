"""배포용(받은 사람이 쓰는) 설치·데이터 파일 테스트."""

import asyncio
import json
from pathlib import Path

import duckdb
import pytest
from local_fixtures import build_data_dir
from mcst_stat_mcp import config
from mcst_stat_mcp.config import LocalSettings
from mcst_stat_mcp.local.store import LocalDataError, LocalStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def shared(tmp_path):
    db = tmp_path / "db" / "문화셈터_원천데이터.duckdb"
    LocalStore(LocalSettings(data_dir=build_data_dir(tmp_path / "mcst-data"), db_path=db)).load()
    con = duckdb.connect(str(db))
    con.executemany("INSERT INTO _meta VALUES (?, ?)", [("kind", "shared"), ("data_version", "2026-12-22")])
    con.close()
    (tmp_path / "empty").mkdir()
    return LocalStore(LocalSettings(data_dir=tmp_path / "empty", db_path=db))


def test_shared_data_cannot_be_wiped_by_load(shared):
    before = shared.list_datasets()
    assert before["count"] > 0 and before["data_version"] == "2026-12-22"
    assert "kys@kcti.re.kr" in before["contact"]
    for dry in (False, True):
        with pytest.raises(LocalDataError, match="배포용"):
            shared.load(dry_run=dry)
    assert shared.list_datasets()["count"] == before["count"]


def test_empty_extension_boxes_mean_not_set(monkeypatch, tmp_path):
    """Claude 데스크톱은 비운 칸을 '${user_config.이름}' 글자 그대로 넘긴다."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_env_file", lambda: None)
    env = json.loads((ROOT / "manifest.json").read_text(encoding="utf8"))["server"]["mcp_config"]["env"]
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert config.key_source().kind == "none"
    for name in config.EXTERNAL_APIS:
        assert config.external_key_status(name)[0] == "missing"
    assert config.load_local_settings().db_path == config.default_db_path()


def test_extension_tells_which_box_to_fill(monkeypatch, tmp_path):
    monkeypatch.setenv("MCST_INSTALL", "mcpb")
    store = LocalStore(LocalSettings(data_dir=tmp_path, db_path=tmp_path / "없음.duckdb"))
    assert "원천데이터 파일" in store.list_datasets()["message"]
    with pytest.raises(LocalDataError, match="원천데이터 파일"):
        store.describe("아무거나")


def test_manifest_matches_the_program():
    m = json.loads((ROOT / "manifest.json").read_text(encoding="utf8"))
    assert f'version = "{m["version"]}"' in (ROOT / "pyproject.toml").read_text(encoding="utf8")
    used = {v[len("${user_config."):-1] for v in m["server"]["mcp_config"]["env"].values() if v.startswith("${user_config.")}
    assert used == set(m["user_config"])
    from mcst_stat_mcp import server
    assert {t["name"] for t in m["tools"]} == {t.name for t in asyncio.run(server.mcp.list_tools())}
    from mcst_stat_mcp.ext_tools import API_BOX
    env = m["server"]["mcp_config"]["env"]
    for name, title in API_BOX.items():
        assert m["user_config"][env[name][len("${user_config."):-1]]["title"] == title


def test_tampered_data_file_cannot_read_other_files(tmp_path):
    """표 자리에 PC 파일을 읽는 view를 숨긴 DB로 바꿔치기해도 내용이 나오지 않는다."""
    from mcst_stat_mcp.local.store import SCHEMA

    secret = tmp_path / "secret.txt"
    secret.write_text("비밀내용", encoding="utf8")
    db = tmp_path / "evil.duckdb"
    con = duckdb.connect(str(db))
    for stmt in SCHEMA:
        con.execute(stmt)
    con.execute(f"CREATE VIEW t AS SELECT content AS Q FROM read_text('{secret.as_posix()}')")
    con.execute(
        "INSERT INTO _datasets (dataset_id, survey, year, table_name, row_count, col_count, codebook_file, data_file) "
        "VALUES ('가짜-2024', '가짜', '2024', 't', 1, 1, 'a', 'b')"
    )
    con.execute("INSERT INTO _variables VALUES ('가짜-2024', 'Q', 'Q', 'q', '문자형', 1, false, 0)")
    con.close()
    store = LocalStore(LocalSettings(data_dir=tmp_path, db_path=db))
    with pytest.raises(Exception) as e:
        store.query("가짜-2024", "Q")
    assert "external access" in str(e.value) or "file system" in str(e.value).lower()
    assert "비밀내용" not in str(e.value)
