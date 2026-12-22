import pytest

from mcst_stat_mcp import config
from mcst_stat_mcp.config import ConfigError, load_settings

FAKE_KEY = "TESTKEY1234567890ABC"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in ("MCST_API_KEY", "MCST_CACHE_DIR", "MCST_CACHE_TTL_DAYS", "MCST_INSTALL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # 실제 프로젝트 .env를 읽지 않도록
    monkeypatch.setattr(config, "_project_env_file", lambda: None)


def test_env_var_takes_priority(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("MCST_API_KEY=FROMDOTENV000", encoding="utf-8")
    monkeypatch.setenv("MCST_API_KEY", FAKE_KEY)
    assert load_settings().api_key == FAKE_KEY


def test_reads_dotenv_when_env_missing(tmp_path):
    (tmp_path / ".env").write_text(f"MCST_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    assert load_settings().api_key == FAKE_KEY


def test_falls_back_to_project_env_when_cwd_has_none(monkeypatch, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".env").write_text(f"MCST_API_KEY={FAKE_KEY}", encoding="utf-8")
    monkeypatch.setattr(config, "_project_env_file", lambda: proj / ".env")
    assert load_settings().api_key == FAKE_KEY


def test_cwd_env_wins_over_project_env(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("MCST_API_KEY=CWDKEY0000000000", encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".env").write_text(f"MCST_API_KEY={FAKE_KEY}", encoding="utf-8")
    monkeypatch.setattr(config, "_project_env_file", lambda: proj / ".env")
    assert load_settings().api_key == "CWDKEY0000000000"


def test_missing_key_gives_clear_error():
    with pytest.raises(ConfigError, match="MCST_API_KEY"):
        load_settings()


def test_url_fragment_with_key_is_accepted(tmp_path):
    frag = f"STBL-1&statsYr=2023&ctfcnVl={FAKE_KEY}"
    (tmp_path / ".env").write_text(f"MCST_API_KEY={frag}", encoding="utf-8")
    assert load_settings().api_key == FAKE_KEY


def test_full_issued_url_is_accepted(monkeypatch):
    url = (
        "http://stat.mcst.go.kr/portal/openapi/stats/getStatsInfo"
        f"?statsType=01&statsMngNo=STBL-1028403&ctfcnVl={FAKE_KEY}"
    )
    monkeypatch.setenv("MCST_API_KEY", f'  "{url}"  ')
    assert load_settings().api_key == FAKE_KEY


def test_url_without_key_is_rejected_without_leaking(monkeypatch):
    url = "https://stat.mcst.go.kr/portal/openapi/stats/getStatsInfo?statsType=01&statsMngNo=STBL-1&secret=ABCD1234"
    monkeypatch.setenv("MCST_API_KEY", url)
    with pytest.raises(ConfigError) as exc:
        load_settings()
    assert "ctfcnVl" in str(exc.value)
    assert "ABCD1234" not in str(exc.value)


def test_empty_ctfcnvl_in_url_is_rejected(monkeypatch):
    monkeypatch.setenv("MCST_API_KEY", "https://stat.mcst.go.kr/x?statsType=01&ctfcnVl=")
    with pytest.raises(ConfigError, match="ctfcnVl"):
        load_settings()


def test_key_status_never_contains_key(monkeypatch):
    assert config.key_status()[0] == "missing"
    monkeypatch.setenv("MCST_API_KEY", f"http://x/y?ctfcnVl={FAKE_KEY}")
    status, message = config.key_status()
    assert status == "set" and FAKE_KEY not in message
    monkeypatch.setenv("MCST_API_KEY", "a b")
    assert config.key_status()[0] == "invalid"


def test_key_source_kinds(monkeypatch, tmp_path):
    assert config.key_source().kind == "none"
    (tmp_path / ".env").write_text(f"MCST_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    src = config.key_source()
    assert src.kind == "dotenv" and src.path == (tmp_path / ".env").resolve()
    monkeypatch.setenv("MCST_API_KEY", FAKE_KEY)
    assert config.key_source() == config.KeySource(kind="env")  # 환경변수가 .env보다 먼저
    monkeypatch.setenv("MCST_INSTALL", "mcpb")
    assert config.key_source().kind == "mcpb"  # 확장(.mcpb)이 넘겨 준 환경변수
    monkeypatch.setenv("MCST_INSTALL", "cloudrun")
    assert config.key_source().kind == "cloudrun"  # Cloud Run 이미지가 넘겨 준 환경변수
    monkeypatch.setenv("MCST_INSTALL", "something-else")
    assert config.key_source().kind == "env"
    assert FAKE_KEY not in repr(config.key_source())


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["dotenv", "env", "mcpb", "cloudrun", "none"])
async def test_api_key_guide_points_to_actual_source(monkeypatch, tmp_path, kind):
    from mcp import Client

    from mcst_stat_mcp import server

    if kind == "dotenv":
        (tmp_path / ".env").write_text(f"MCST_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    elif kind in ("env", "mcpb", "cloudrun"):
        monkeypatch.setenv("MCST_API_KEY", FAKE_KEY)
        if kind in ("mcpb", "cloudrun"):
            monkeypatch.setenv("MCST_INSTALL", kind)
    server.set_client(None)
    async with Client(server.mcp) as c:
        r = await c.call_tool("get_api_key_guide", {"check": False})
    d = r.structured_content
    assert FAKE_KEY not in r.content[0].text
    assert d["key_source"]["kind"] == kind
    if kind == "none":
        assert d["key_status"] == "missing" and d["key_source"]["change_here"] is None
        return
    first = d["where_to_put"][0]
    assert first.startswith("(지금 쓰는 곳)")
    expected = {"dotenv": ".env", "env": "claude_desktop_config.json", "mcpb": "확장", "cloudrun": "deploy_cloudrun.py"}[kind]
    assert expected in first and expected in d["message"]
    # Cloud Run 안내는 Cloud Run에서 돌 때만 보인다(각자 PC 설치 사용자에게는 군더더기).
    rest = " ".join(d["where_to_put"][1:])
    assert "Cloud Run" not in rest
    assert ("Cloud Run" in first) == (kind == "cloudrun")
    if kind == "dotenv":
        assert str((tmp_path / ".env").resolve()) in d["key_source"]["change_here"]


def test_local_settings_defaults_and_env(monkeypatch, tmp_path):
    monkeypatch.delenv("MCST_DATA_DIR", raising=False)
    monkeypatch.delenv("MCST_DB_PATH", raising=False)
    s = config.load_local_settings()
    assert s.data_dir.name == "mcst-data"
    assert s.db_path.name == "local.duckdb"
    monkeypatch.setenv("MCST_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("MCST_DB_PATH", str(tmp_path / "x.duckdb"))
    s = config.load_local_settings()
    assert s.data_dir == tmp_path / "d" and s.db_path == tmp_path / "x.duckdb"
    monkeypatch.setenv("MCST_DB_PATH", str(tmp_path / "x.txt"))
    with pytest.raises(ConfigError):
        config.load_local_settings()


def test_cache_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("MCST_API_KEY", FAKE_KEY)
    monkeypatch.setenv("MCST_CACHE_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("MCST_CACHE_TTL_DAYS", "1")
    s = load_settings()
    assert s.cache_dir == tmp_path / "c"
    assert s.cache_ttl_seconds == 86400


def test_default_ttl_is_seven_days(monkeypatch):
    monkeypatch.setenv("MCST_API_KEY", FAKE_KEY)
    assert load_settings().cache_ttl_seconds == 7 * 86400


def test_external_key_places_show_cloud_run_only_there():
    from mcst_stat_mcp.ext_tools import _where_to_put

    local = _where_to_put("KOPIS_API_KEY", "dotenv")
    assert len(local) == 3 and not any("Cloud Run" in w for w in local)
    remote = _where_to_put("KOPIS_API_KEY", "cloudrun")
    assert remote[0].startswith("(지금 쓰는 곳) Cloud Run") and "KOPIS_API_KEY" in remote[0]
    assert remote[1:] == local
