"""scripts/deploy_cloudrun.py(Cloud Run 배포 스크립트)의 순수 함수 시험 — gcloud는 부르지 않는다."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def deploy():
    spec = importlib.util.spec_from_file_location("deploy_cloudrun", ROOT / "scripts" / "deploy_cloudrun.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["deploy_cloudrun"] = mod
    spec.loader.exec_module(mod)
    return mod


def _read_single_quoted(line: str) -> tuple[str, str]:
    """env_yaml가 쓴 한 줄(KEY: '값')을 YAML 작은따옴표 규칙대로 되읽는다."""
    name, rest = line.split(": ", 1)
    assert rest.startswith("'") and rest.endswith("'")
    return name, rest[1:-1].replace("''", "'")


def test_env_yaml_keeps_awkward_values(deploy):
    values = {
        "MCST_API_KEY": "https://stat.mcst.go.kr/x?statsType=01&ctfcnVl=AB'CD#1",
        "DATA_GO_KR_API_KEY": "abc%2Bdef==",
        "MCST_ALLOWED_HOSTS": "a.run.app,b.a.run.app",
    }
    lines = deploy.env_yaml(values).splitlines()
    assert dict(_read_single_quoted(x) for x in lines) == values


def test_parse_dotenv(deploy, tmp_path):
    f = tmp_path / ".env"
    f.write_text(
        "\ufeff# 주석\nMCST_API_KEY=\nKOPIS_API_KEY=abc # 꼬리 주석\nexport KOBIS_API_KEY='q v'\nX=\"y=z\"\n\n잘못된줄\n",
        encoding="utf-8",
    )
    assert deploy.parse_dotenv(f) == {"MCST_API_KEY": "", "KOPIS_API_KEY": "abc", "KOBIS_API_KEY": "q v", "X": "y=z"}


def test_claude_config_env_picks_mcst_server(deploy, tmp_path):
    f = tmp_path / "claude_desktop_config.json"
    f.write_text(json.dumps({"mcpServers": {
        "other": {"env": {"MCST_API_KEY": "wrong"}},
        "mcst-stat-dev": {"env": {"MCST_API_KEY": "dev"}},
        "mcst-stat": {"env": {"MCST_API_KEY": "right", "MCST_DB_PATH": "D:\\db\\local.duckdb"}},
    }}), encoding="utf-8")
    assert deploy.claude_config_env(f)["MCST_API_KEY"] == "right"
    f.write_text("{깨진 json", encoding="utf-8")
    assert deploy.claude_config_env(f) == {}


def test_sources_order(deploy):
    src = deploy.Sources([("env", {"A": " "}), ("claude", {"A": "from-claude"}), ("dotenv", {"A": "from-dotenv", "B": "b"})])
    assert src.get("A").value == "from-claude" and src.get("A").source == "claude"
    assert src.get("B").source == "dotenv"
    assert src.get("C").value == ""


def test_assemble_copies_only_build_inputs(deploy, tmp_path):
    proj = tmp_path / "proj"
    (proj / "src" / "pkg" / "__pycache__").mkdir(parents=True)
    (proj / "src" / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (proj / "src" / "pkg" / "__pycache__" / "a.cpython-314.pyc").write_bytes(b"0")
    (proj / "deploy" / "cloudrun").mkdir(parents=True)
    (proj / "deploy" / "cloudrun" / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
    for name in deploy.BUILD_FILES:
        (proj / name).write_text(name, encoding="utf-8")
    (proj / ".env").write_text("MCST_API_KEY=secret\n", encoding="utf-8")
    db = tmp_path / "local.duckdb"
    db.write_bytes(b"db")

    build = tmp_path / "build"
    deploy.assemble(build, db, project_dir=proj)
    files = sorted(str(p.relative_to(build)).replace("\\", "/") for p in build.rglob("*") if p.is_file())
    assert files == sorted(["Dockerfile", "data/.keep", "data/local.duckdb", "src/pkg/a.py", *deploy.BUILD_FILES])

    deploy.assemble(build, None, project_dir=proj)  # --no-data: 다시 만들면 DB 없이 빈 data 폴더
    assert sorted(p.name for p in (build / "data").iterdir()) == [".keep"]


def test_secret_is_kept_between_runs(deploy, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    first, new1 = deploy.load_or_make_secret(rotate=False)
    again, new2 = deploy.load_or_make_secret(rotate=False)
    rotated, new3 = deploy.load_or_make_secret(rotate=True)
    assert new1 and not new2 and new3
    assert first == again != rotated and len(first) >= 16
    assert deploy.masked(f"https://x.run.app/mcp/{first}", first).endswith("/mcp/" + first[:4] + "…")


def test_host_of(deploy):
    assert deploy.host_of("https://mcst-stat-1.asia-northeast3.run.app") == "mcst-stat-1.asia-northeast3.run.app"
    assert deploy.host_of("http://127.0.0.1:8080/") == "127.0.0.1:8080"


def test_cleanup_policy_only_touches_this_service(deploy):
    policy = json.loads(deploy.cleanup_policy("mcst-stat", keep=2))
    keep = next(x for x in policy if x["action"]["type"] == "Keep")
    delete = next(x for x in policy if x["action"]["type"] == "Delete")
    assert keep["mostRecentVersions"] == {"keepCount": 2, "packageNamePrefixes": ["mcst-stat"]}
    assert delete["condition"] == {"tagState": "any", "packageNamePrefixes": ["mcst-stat"]}


def test_store_settings_are_kept_for_next_deploy(deploy, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert deploy.store_settings() == {}
    deploy.write_private(deploy.store_file(), '{"bucket": "b-1", "service_account": "x@y"}')
    assert deploy.store_settings() == {"bucket": "b-1", "service_account": "x@y"}
