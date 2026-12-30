"""mcst-stat 운영자 본인 전용 원격 MCP 서버를 Google Cloud Run에 배포한다(운영자 PC에서 실행).

사용법 (프로젝트 폴더에서, Windows PowerShell):
  uv run --no-project --python 3.14 scripts\\deploy_cloudrun.py
  uv run --no-project --python 3.14 scripts\\deploy_cloudrun.py --project 내-프로젝트-ID
  ... --no-data         원천데이터 DB 없이 배포(API 도구만)
  ... --rotate-secret   비밀 주소 값을 새로 만듦(이전 커넥터 주소는 더는 안 됨)
  ... --show-url        커넥터 주소를 화면에도 그대로 보여 줌(기본은 클립보드에만 복사)
  ... --dry-run         빌드 폴더와 설정만 만들고 배포는 하지 않음

하는 일
1. %LOCALAPPDATA%\\mcst-stat-mcp-v2\\cloudrun-build 에 이미지 재료(코드, uv.lock, Dockerfile, 로컬 DB)를 모은다.
   Google Drive 프로젝트 폴더를 통째로 올리지 않는다(.env가 올라가지 않게, DB가 드라이브에 동기화되지 않게).
2. 인증키를 이 PC에서 찾는다(환경변수 → Claude 설정 파일 → 프로젝트 .env). 키 값은 화면에 찍지 않는다(규칙 1).
3. 비밀 주소 값을 처음이면 만들고, 다음부터는 다시 쓴다(%LOCALAPPDATA%\\mcst-stat-mcp\\cloudrun-secret.txt).
   그래서 다시 배포해도 Claude 커넥터 주소가 바뀌지 않는다.
4. gcloud run deploy --source 로 빌드·배포하고, 허용 Host(DNS 재바인딩 방지)를 서비스 주소에 맞춘 뒤 연결을 시험한다.
5. Claude 커넥터에 붙여넣을 주소를 클립보드에 복사한다.

표준 라이브러리만 쓴다(Python 3.10 이상). 자세한 안내: docs/cloudrun_deploy.md
"""

from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import secrets
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
KEY_NAMES = ("MCST_API_KEY", "KOPIS_API_KEY", "KOBIS_API_KEY", "DATA_GO_KR_API_KEY", "OPENFISCAL_API_KEY", "ASSEMBLY_API_KEY", "LOFIN365_API_KEY", "ECOS_API_KEY", "CLIK_API_KEY")
APP_NAME = "mcst-stat-mcp"
DEFAULT_REGION = "asia-northeast3"  # 서울: 국내 공공 API와 가깝고 국내 IP로 나간다
DEFAULT_SERVICE = "mcst-stat"
BUILD_FILES = ("pyproject.toml", "uv.lock", "README.md", "LICENSE")
PROTOCOL_VERSION = "2025-06-18"


# ---- 이 PC의 경로 ----

def local_base() -> Path:
    """config.default_app_dir와 같은 규칙(LOCALAPPDATA → XDG_CACHE_HOME → ~/.cache)."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    return Path(base) if base else Path.home() / ".cache"


def default_db_path() -> Path:
    return local_base() / APP_NAME / "local.duckdb"


def secret_file() -> Path:
    return local_base() / APP_NAME / "cloudrun-secret.txt"


def store_file() -> Path:
    """클라우드 저장소 설정 {"bucket": 버킷 이름, "service_account": 실행 계정}. 있으면 배포할 때마다 함께 넣는다."""
    return local_base() / APP_NAME / "cloudrun-store.json"


def store_settings() -> dict[str, str]:
    path = store_file()
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return {k: str(data[k]) for k in ("bucket", "service_account") if data.get(k)}


def build_dir() -> Path:
    return local_base() / "mcst-stat-mcp-v2" / "cloudrun-build"


def claude_config_files() -> list[Path]:
    """Claude 데스크톱 설정 파일 후보(일반 설치, Microsoft Store판)."""
    out: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    localappdata = os.environ.get("LOCALAPPDATA")
    if localappdata:
        pattern = str(Path(localappdata) / "Claude-Data" / "claude_*" / "claude_desktop_config.json")
        out.extend(Path(p) for p in sorted(glob.glob(pattern)))
    return [p for p in out if p.is_file()]


# ---- 설정 값 찾기(값은 화면에 찍지 않는다) ----

def parse_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[name] = value
    return values


def claude_config_env(path: Path) -> dict[str, str]:
    """Claude 설정 파일에서 mcst-stat 서버의 env를 읽는다(이름에 'mcst'가 든 서버)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return {}
    names = sorted(servers, key=lambda n: (n != "mcst-stat", n))
    for name in names:
        entry = servers.get(name)
        if "mcst" in name.lower() and isinstance(entry, dict) and isinstance(entry.get("env"), dict):
            return {str(k): str(v) for k, v in entry["env"].items() if v is not None}
    return {}


@dataclass
class Found:
    value: str = ""
    source: str = ""


@dataclass
class Sources:
    """환경변수 → Claude 설정 파일 → 프로젝트 .env 순서(stdio 서버와 같음: 설정 파일 env가 .env보다 먼저)."""

    layers: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    @classmethod
    def from_pc(cls, project_dir: Path = PROJECT_DIR) -> Sources:
        layers: list[tuple[str, dict[str, str]]] = [("이 창의 환경변수", dict(os.environ))]
        for path in claude_config_files():
            layers.append((f"Claude 설정 파일({path})", claude_config_env(path)))
        env_file = project_dir / ".env"
        if env_file.is_file():
            layers.append((f".env({env_file})", parse_dotenv(env_file)))
        return cls(layers)

    def get(self, name: str) -> Found:
        for label, values in self.layers:
            v = (values.get(name) or "").strip()
            if v:
                return Found(v, label)
        return Found()


def yaml_quote(value: str) -> str:
    """gcloud --env-vars-file용 YAML 작은따옴표 문자열(URL·%·# 등이 섞인 키도 그대로)."""
    return "'" + value.replace("'", "''") + "'"


def env_yaml(values: dict[str, str]) -> str:
    return "".join(f"{k}: {yaml_quote(v)}\n" for k, v in values.items())


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")  # BOM 없이
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_or_make_secret(rotate: bool) -> tuple[str, bool]:
    path = secret_file()
    if path.is_file() and not rotate:
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 16:
            return value, False
    value = base64.urlsafe_b64encode(secrets.token_bytes(24)).decode().rstrip("=")
    write_private(path, value + "\n")
    return value, True


def masked(url: str, secret: str) -> str:
    return url.replace(secret, secret[:4] + "…")


# ---- 빌드 폴더 ----

def assemble(build: Path, db: Path | None, project_dir: Path = PROJECT_DIR) -> None:
    if build.exists():
        shutil.rmtree(build)
    build.mkdir(parents=True)
    for name in BUILD_FILES:
        shutil.copy2(project_dir / name, build / name)
    shutil.copytree(project_dir / "src", build / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(project_dir / "deploy" / "cloudrun" / "Dockerfile", build / "Dockerfile")
    (build / "data").mkdir()
    (build / "data" / ".keep").write_text("", encoding="utf-8")
    if db is not None:
        shutil.copy2(db, build / "data" / "local.duckdb")
        for name in ("yearbook.duckdb", "yearbook_scan.duckdb"):  # 문예연감 편람(scripts/load_yearbook.py), 스캔본을 옮긴 것(load_yearbook_scan.py)
            if (db.parent / name).exists():
                shutil.copy2(db.parent / name, build / "data" / name)


# ---- gcloud ----

class Gcloud:
    def __init__(self, exe: str, project: str = "", region: str = DEFAULT_REGION) -> None:
        self.exe = exe
        self.project = project
        self.region = region

    def run(self, *args: str, what: str) -> None:
        """출력을 그대로 보여 주는 호출(빌드 로그 등). 실패하면 멈춘다."""
        code = subprocess.run([self.exe, *args]).returncode
        if code != 0:
            raise SystemExit(f"\n[실패] {what} (gcloud 종료 코드 {code}). 위의 gcloud 메시지를 확인하세요.")

    def text(self, *args: str) -> str | None:
        r = subprocess.run([self.exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.stdout.strip() if r.returncode == 0 else None

    def json(self, *args: str) -> object | None:
        out = self.text(*args, "--format=json")
        if not out:
            return None
        try:
            return json.loads(out)
        except ValueError:
            return None

    def service_url(self, service: str) -> str | None:
        d = self.json("run", "services", "describe", service, "--region", self.region, "--project", self.project)
        if isinstance(d, dict):
            url = (d.get("status") or {}).get("url")
            return str(url) if url else None
        return None


def cleanup_policy(service: str, keep: int = 2) -> str:
    """이미지 저장소(cloud-run-source-deploy)에 이 서비스 이미지를 최근 keep개만 남기는 정리 규칙.

    배포할 때마다 새 이미지(코드+DB)가 쌓이고, Artifact Registry 무료 저장 한도(0.5GB)를 넘으면 요금이 붙는다.
    """
    prefixes = [service]
    return json.dumps([
        {"name": "keep-recent", "action": {"type": "Keep"},
         "mostRecentVersions": {"keepCount": keep, "packageNamePrefixes": prefixes}},
        {"name": "delete-rest", "action": {"type": "Delete"},
         "condition": {"tagState": "any", "packageNamePrefixes": prefixes}},
    ], indent=1)


def host_of(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[0]


# ---- 연결 시험 ----

def _post(url: str, payload: dict, extra: dict[str, str] | None = None, timeout: float = 90) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"accept": "application/json, text/event-stream", "content-type": "application/json", **(extra or {})},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def check_connection(connector_url: str) -> tuple[bool, str]:
    try:
        init = _post(connector_url, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                       "clientInfo": {"name": "deploy-check", "version": "0"}},
        })
        version = init["result"]["protocolVersion"]
        listed = _post(connector_url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                       {"mcp-protocol-version": version})
        tools = [t["name"] for t in listed["result"]["tools"]]
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        return False, type(e).__name__
    return True, f"서버 '{init['result']['serverInfo']['name']}', 도구 {len(tools)}개"


def copy_to_clipboard(text: str) -> bool:
    if os.name != "nt":
        return False
    try:
        # clip.exe는 UTF-16LE를 받는다(주소는 ASCII라 어느 쪽이든 같다)
        subprocess.run(["clip"], input=text.encode("utf-16-le"), check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


# ---- 본체 ----

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="mcst-stat 개인 전용 원격 MCP 서버를 Cloud Run에 배포")
    p.add_argument("--project", default="", help="GCP 프로젝트 ID(비우면 gcloud 기본 프로젝트)")
    p.add_argument("--region", default=DEFAULT_REGION)
    p.add_argument("--service", default=DEFAULT_SERVICE)
    p.add_argument("--no-data", action="store_true", help="원천데이터 DB 없이 배포")
    p.add_argument("--rotate-secret", action="store_true", help="비밀 주소 값을 새로 만듦")
    p.add_argument("--show-url", action="store_true", help="커넥터 주소를 화면에도 그대로 보여 줌")
    p.add_argument("--dry-run", action="store_true", help="빌드 폴더와 설정만 만들고 배포는 하지 않음")
    a = p.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

    # 1) 인증키·DB 위치 찾기
    src = Sources.from_pc()
    print("[1/5] 인증키 찾기 (값은 표시하지 않음)")
    env: dict[str, str] = {}
    for name in KEY_NAMES:
        f = src.get(name)
        if f.value:
            env[name] = f.value
            print(f"  - {name}: 있음 ← {f.source}")
        else:
            print(f"  - {name}: 없음 (이 키를 쓰는 도구는 원격에서 '키 없음'으로 안내됨)")
    if "MCST_API_KEY" not in env:
        print("  ! 문화셈터 키(MCST_API_KEY)가 없습니다. 통계표 도구가 동작하지 않습니다.")

    db: Path | None = None
    if not a.no_data:
        found = src.get("MCST_DB_PATH")
        db = Path(found.value).expanduser() if found.value else default_db_path()
        if not db.is_file():
            raise SystemExit(f"[멈춤] 로컬 DB가 없습니다: {db}\n  PC에서 원천데이터를 먼저 적재하거나, DB 없이 올리려면 --no-data를 붙이세요.")
        if Path(str(db) + ".wal").exists():
            raise SystemExit(
                f"[멈춤] DB에 아직 저장되지 않은 변경(.wal)이 있습니다: {db}.wal\n"
                "  Claude 데스크톱을 완전히 끈 뒤(트레이 아이콘 포함) 다시 실행하세요."
            )
        print(f"  - 원천데이터 DB: {db} ({db.stat().st_size / 1_048_576:.1f} MB)")

    # 2) 빌드 폴더
    build = build_dir()
    print(f"[2/5] 이미지 재료 모으기 → {build}")
    try:
        assemble(build, db)
    except PermissionError:
        raise SystemExit("[멈춤] DB 파일을 복사하지 못했습니다. Claude 데스크톱을 완전히 끈 뒤 다시 실행하세요.") from None

    # 3) 비밀 주소·환경변수
    secret, new_secret = load_or_make_secret(a.rotate_secret)
    print(f"[3/5] 비밀 주소 값: {'새로 만듦' if new_secret else '이전 값 다시 씀'} ({secret_file()})")
    if new_secret and a.rotate_secret:
        print("  ! 비밀 주소 값을 바꿨습니다. Claude 커넥터에 등록한 이전 주소는 더는 동작하지 않으니 새 주소로 바꾸세요.")
    env["MCST_REMOTE_SECRET"] = secret
    store = store_settings()
    if store.get("bucket"):
        env["MCST_STORE_DIR"] = f"gs://{store['bucket']}"
        print("  - 클라우드 저장소: 켜짐")

    # Windows에서는 gcloud.cmd를 먼저 찾는다(같은 폴더의 확장자 없는 gcloud는 bash용 스크립트).
    exe = (shutil.which("gcloud.cmd") if os.name == "nt" else None) or shutil.which("gcloud")
    if a.dry_run and not exe:
        exe = "gcloud"
    if not exe:
        raise SystemExit(
            "[멈춤] gcloud(Google Cloud CLI)를 찾지 못했습니다. 설치 후 새 PowerShell 창에서 다시 실행하세요.\n"
            "  설치: winget install --id Google.CloudSDK -e  (또는 https://cloud.google.com/sdk/docs/install)"
        )
    gc = Gcloud(exe, region=a.region)

    project = a.project
    if not project:
        project = "dry-run-project" if a.dry_run else (gc.text("config", "get-value", "project") or "")
    if not project:
        raise SystemExit("[멈춤] GCP 프로젝트를 모릅니다. `gcloud init`으로 기본 프로젝트를 정하거나 --project를 붙이세요.")
    gc.project = project

    hosts: list[str] = []
    if not a.dry_run:
        accounts = gc.json("auth", "list")
        if not (isinstance(accounts, list) and any(x.get("status") == "ACTIVE" for x in accounts if isinstance(x, dict))):
            raise SystemExit("[멈춤] gcloud에 로그인되어 있지 않습니다. `gcloud auth login`을 먼저 실행하세요.")
        info = gc.json("projects", "describe", project)
        number = str(info.get("projectNumber", "")) if isinstance(info, dict) else ""
        if not number:
            raise SystemExit(f"[멈춤] 프로젝트 '{project}'를 찾지 못했습니다. 프로젝트 ID를 확인하세요.")
        hosts.append(f"{a.service}-{number}.{a.region}.run.app")
        existing = gc.service_url(a.service)
        if existing and host_of(existing) not in hosts:
            hosts.append(host_of(existing))
    else:
        hosts.append(f"{a.service}-PROJECTNUMBER.{a.region}.run.app")
    env["MCST_ALLOWED_HOSTS"] = ",".join(hosts)

    env_file = build.parent / "cloudrun-env.yaml"  # 빌드 폴더 밖(이미지에 들어가지 않게)
    write_private(env_file, env_yaml(env))

    deploy_args = [
        "run", "deploy", a.service, "--source", str(build), "--region", a.region, "--project", project,
        "--allow-unauthenticated", "--env-vars-file", str(env_file),
        "--memory", "1Gi", "--cpu", "1", "--cpu-boost", "--min-instances", "0", "--max-instances", "1",
        "--concurrency", "10", "--timeout", "600", "--labels", "app=mcst-stat", "--quiet",
    ]
    if store.get("service_account"):
        deploy_args += ["--service-account", store["service_account"]]
    try:
        if a.dry_run:
            print("[4/5] (dry-run) 실행할 명령:")
            print("  gcloud " + " ".join(deploy_args))
            print(f"[5/5] (dry-run) 넣을 환경변수 이름: {', '.join(env)} (값이 든 파일은 지움)")
            return 0

        print(f"[4/5] Cloud Run에 배포: 프로젝트 {project}, 지역 {a.region}, 서비스 {a.service}")
        print("  필요한 API 켜기(처음 한 번은 1~2분 걸림)…")
        gc.run("services", "enable", "run.googleapis.com", "cloudbuild.googleapis.com",
               "artifactregistry.googleapis.com", "--project", project, what="API 켜기")
        print("  빌드·배포(처음은 5분 안팎)…")
        gc.run(*deploy_args, what="빌드·배포")

        url = gc.service_url(a.service)
        if not url:
            raise SystemExit("[실패] 배포는 끝났지만 서비스 주소를 읽지 못했습니다. Cloud Run 콘솔에서 확인하세요.")
        if host_of(url) not in hosts:
            hosts.append(host_of(url))
            env["MCST_ALLOWED_HOSTS"] = ",".join(hosts)
            write_private(env_file, env_yaml(env))
            print("  허용 Host에 서비스 주소 추가…")
            gc.run("run", "services", "update", a.service, "--region", a.region, "--project", project,
                   "--env-vars-file", str(env_file), "--quiet", what="허용 Host 고치기")
        # 오래된 이미지 정리 규칙(실패해도 배포는 끝난 것이므로 안내만 한다)
        policy_file = build.parent / "cloudrun-cleanup-policy.json"
        policy_file.write_text(cleanup_policy(a.service), encoding="utf-8")
        done = gc.text("artifacts", "repositories", "set-cleanup-policies", "cloud-run-source-deploy",
                       "--project", project, "--location", a.region, "--policy", str(policy_file), "--no-dry-run")
        print("  오래된 이미지 정리 규칙: " + ("최근 2개만 남김" if done is not None else
              "설정하지 못함(무시해도 됨, docs/cloudrun_deploy.md의 '비용' 참고)"))
    finally:
        env_file.unlink(missing_ok=True)  # 키가 든 파일은 남기지 않는다

    connector = f"{url.rstrip('/')}/mcp/{secret}"
    print("[5/5] 연결 시험…")
    ok, detail = check_connection(connector)
    print(f"  {'정상' if ok else '실패'}: {detail}")
    copied = copy_to_clipboard(connector)
    print()
    print("Claude 커넥터 주소" + (" (클립보드에 복사함)" if copied else "") + ":")
    print("  " + (connector if a.show_url or not copied else masked(connector, secret)))
    print("claude.ai/customize/connectors → '+ Add' → 'Add custom connector'에 이 주소를 붙여넣고,")
    print("로그인 방식(Sign-in method)은 'No sign-in'으로 두세요. 자세한 안내: docs/cloudrun_deploy.md")
    print("이 주소는 비밀번호와 같습니다. 다른 사람과 나누지 마세요(인증키를 나눠 쓰는 것과 같음).")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
