"""설정 읽기: 인증키, 캐시 위치, 캐시 유지 기간, 로컬 원천데이터 폴더와 DB 위치.

- 인증키는 환경변수 MCST_API_KEY에서 먼저 읽고, 없으면 현재 폴더(또는 개발 체크아웃 루트)의 .env를 읽는다.
- 문화셈터 발급 화면의 URL을 통째로 붙여넣어도 ctfcnVl 값만 골라 쓴다(v2).
- 키 값은 절대 로그나 오류 메시지에 넣지 않는다.
- 로컬 원천데이터 도구는 인증키 없이도 동작한다(load_local_settings).
- KOPIS·KOBIS·공공데이터포털·열린재정·열린국회정보·지방재정365·한국은행·지방의정포털 키(KOPIS_API_KEY, KOBIS_API_KEY, DATA_GO_KR_API_KEY, OPENFISCAL_API_KEY, ASSEMBLY_API_KEY, LOFIN365_API_KEY, ECOS_API_KEY, CLIK_API_KEY)는 따로 읽고, 없어도 다른 도구는 그대로 쓴다(external_key).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from dotenv import dotenv_values

APP_NAME = "mcst-stat-mcp"
DEFAULT_TTL_DAYS = 7.0
KEY_PARAM = "ctfcnVl"


class ConfigError(Exception):
    """설정이 잘못되었을 때 (메시지에 키 값은 들어가지 않는다)."""


@dataclass(frozen=True)
class Settings:
    api_key: str
    cache_dir: Path
    cache_ttl_seconds: float


@dataclass(frozen=True)
class LocalSettings:
    """로컬 원천데이터(MDSS 파일) 도구용 설정."""

    data_dir: Path
    db_path: Path


def _project_env_file() -> Path | None:
    """개발용 체크아웃(src 레이아웃)일 때만 프로젝트 루트의 .env를 돌려준다.

    Claude Desktop은 서버를 어느 폴더에서 실행할지 정해져 있지 않으므로,
    `uv run --directory <폴더>`로 실행해도 키를 찾을 수 있게 한다. 배포판에는 해당 없음.
    """
    root = Path(__file__).resolve().parents[2]
    candidate = root / ".env"
    if (root / "pyproject.toml").is_file() and candidate.is_file():
        return candidate
    return None


INSTALL_MARKER = "MCST_INSTALL"  # .mcpb 매니페스트는 'mcpb', Cloud Run 이미지(deploy/cloudrun/Dockerfile)는 'cloudrun'
_MARKED_KINDS = ("mcpb", "cloudrun")


@dataclass(frozen=True)
class KeySource:
    """키를 어디서 읽었는지(키 값은 담지 않는다).

    kind: 'mcpb'(확장 설정 화면) | 'cloudrun'(Cloud Run 개인 원격 서버의 환경변수) |
          'env'(Claude 설정 파일의 env 등 환경변수) | 'dotenv'(.env 파일) | 'none'
    """

    kind: str
    path: Path | None = None  # kind == 'dotenv'일 때 .env 파일 위치


def _env_lookup(name: str, env_file: Path | None = None) -> tuple[str, str, Path | None]:
    """(값, 출처 종류, .env 경로). 환경변수를 먼저 보고, 없으면 .env(현재 폴더 → 개발 체크아웃 루트)."""
    value = os.environ.get(name, "").strip()
    if value.startswith("${user_config."):
        # Claude 데스크톱은 확장 설정에서 비워 둔 칸을 자리표시 글자 그대로 넘긴다(2026-12-22 확인)
        value = ""
    if value:
        marker = os.environ.get(INSTALL_MARKER, "").strip().lower()
        kind = marker if marker in _MARKED_KINDS else "env"
        return value, kind, None
    candidates = [env_file] if env_file else [Path.cwd() / ".env", _project_env_file()]
    for path in candidates:
        if path and path.is_file():
            found = (dotenv_values(path).get(name) or "").strip()
            if found:
                return found, "dotenv", path.resolve()
    return "", "none", None


def _env_value(name: str, env_file: Path | None = None) -> str:
    """환경변수를 먼저 보고, 없으면 .env(현재 폴더 → 개발 체크아웃 루트)에서 찾는다."""
    return _env_lookup(name, env_file)[0]


def _raw_key(env_file: Path | None = None) -> str:
    return _env_value("MCST_API_KEY", env_file)


def key_source(env_file: Path | None = None) -> KeySource:
    """인증키를 어디서 읽었는지 알려 준다(키 값 없이)."""
    _, kind, path = _env_lookup("MCST_API_KEY", env_file)
    return KeySource(kind=kind, path=path)


def extract_key(raw: str) -> str:
    """입력값에서 인증키만 골라낸다.

    받아 주는 형태:
    - 키 값만: 'AD00BC12...'
    - 발급 화면의 URL 전체: 'https://stat.mcst.go.kr/portal/openapi/stats/getStatsInfo?...&ctfcnVl=AD00...'
    - URL 조각: 'statsMngNo=STBL-1&ctfcnVl=AD00...'
    오류 메시지에는 입력값을 넣지 않는다.
    """
    value = (raw or "").strip().strip("'\"").strip()
    if not value:
        raise ConfigError(
            "인증키(MCST_API_KEY)가 설정되어 있지 않습니다. "
            "확장 설정 화면(또는 Claude Desktop 설정의 env, .env 파일)에 키나 발급 URL을 넣어 주세요. "
            "발급 방법은 get_api_key_guide 도구로 볼 수 있습니다."
        )
    if f"{KEY_PARAM}=" in value:
        query = urlsplit(value).query if "://" in value else value.split("?", 1)[-1]
        found = parse_qs(query, keep_blank_values=True).get(KEY_PARAM, [])
        value = (found[0] if found else "").strip()
        if not value:
            raise ConfigError(
                f"붙여넣은 URL에서 {KEY_PARAM} 값을 찾지 못했습니다. 발급 화면의 URL을 다시 복사해 주세요."
            )
    elif "://" in value or "&" in value:
        raise ConfigError(
            f"MCST_API_KEY 값이 URL처럼 보이지만 {KEY_PARAM} 값이 없습니다. "
            "문화셈터 Open API 발급 화면에서 만든 URL 전체나 키 값만 넣어 주세요."
        )
    if any(c.isspace() for c in value):
        raise ConfigError("MCST_API_KEY 값에 공백이 들어 있습니다. 키 값이나 발급 URL만 넣어 주세요.")
    return value


def _read_api_key(env_file: Path | None = None) -> str:
    return extract_key(_raw_key(env_file))


def key_status(env_file: Path | None = None) -> tuple[str, str]:
    """키 설정 상태를 키 값 없이 알려 준다: ('missing' | 'invalid' | 'set', 설명)."""
    raw = _raw_key(env_file)
    if not raw:
        return "missing", "인증키가 설정되어 있지 않습니다."
    try:
        extract_key(raw)
    except ConfigError as e:
        return "invalid", str(e)
    if f"{KEY_PARAM}=" in raw:
        return "set", "인증키가 설정되어 있습니다(붙여넣은 URL에서 키를 골라 씀)."
    return "set", "인증키가 설정되어 있습니다."


def installed_as_extension() -> bool:
    """Claude 데스크톱 확장(.mcpb)으로 설치해 쓰는 중인지"""
    return os.environ.get(INSTALL_MARKER, "").strip().lower() == "mcpb"


def default_app_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / ".cache" / APP_NAME


def default_cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    if base:
        return Path(base) / APP_NAME / "cache"
    return Path.home() / ".cache" / APP_NAME


def default_data_dir() -> Path:
    return Path.home() / "Documents" / "mcst-data"


def default_db_path() -> Path:
    # DB는 원천 파일로 언제든 다시 만들 수 있으므로 PC마다 로컬에 둔다.
    # Google Drive 같은 동기화 폴더에 두면 쓰는 도중 동기화되어 파일이 깨질 수 있다.
    return default_app_dir() / "local.duckdb"


def load_settings(env_file: Path | None = None) -> Settings:
    cache_dir = Path(os.environ.get("MCST_CACHE_DIR") or default_cache_dir())
    ttl_raw = os.environ.get("MCST_CACHE_TTL_DAYS", "").strip()
    try:
        ttl_days = float(ttl_raw) if ttl_raw else DEFAULT_TTL_DAYS
    except ValueError as e:
        raise ConfigError("MCST_CACHE_TTL_DAYS는 숫자(일 단위)여야 합니다.") from e
    if ttl_days < 0:
        raise ConfigError("MCST_CACHE_TTL_DAYS는 0 이상이어야 합니다.")
    return Settings(
        api_key=_read_api_key(env_file),
        cache_dir=cache_dir,
        cache_ttl_seconds=ttl_days * 86400,
    )


def load_local_settings() -> LocalSettings:
    data_raw = _env_value("MCST_DATA_DIR").strip("'\"")
    db_raw = _env_value("MCST_DB_PATH").strip("'\"")
    data_dir = Path(data_raw).expanduser() if data_raw else default_data_dir()
    db_path = Path(db_raw).expanduser() if db_raw else default_db_path()
    if db_path.suffix.lower() not in (".duckdb", ".db"):
        raise ConfigError("MCST_DB_PATH는 .duckdb 파일 경로여야 합니다(예: C:\\...\\local.duckdb).")
    return LocalSettings(data_dir=data_dir, db_path=db_path)


# ---- KOPIS(공연예술통합전산망)·KOBIS(영화관입장권통합전산망) 키 ----
# 문화셈터 키와 따로 둔다. 없으면 그 기관의 도구만 키 안내를 돌려주고 다른 도구는 그대로 쓴다.

@dataclass(frozen=True)
class ExternalApi:
    name: str        # 'kopis' | 'kobis'
    env: str         # 환경변수 이름
    param: str       # 요청 URL에서 키가 들어가는 파라미터 이름
    title: str       # 안내용 이름


EXTERNAL_APIS: dict[str, ExternalApi] = {
    "kopis": ExternalApi("kopis", "KOPIS_API_KEY", "service", "KOPIS(공연예술통합전산망)"),
    "kobis": ExternalApi("kobis", "KOBIS_API_KEY", "key", "KOBIS(영화관입장권통합전산망)"),
    "datagokr": ExternalApi("datagokr", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(출입국관광통계)"),
    "customs": ExternalApi("customs", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(관세청 수출입실적)"),
    "permits": ExternalApi("permits", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(행정안전부 지방행정 인허가)"),
    "policynews": ExternalApi("policynews", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(정책브리핑 정책뉴스)"),
    "openfiscal": ExternalApi("openfiscal", "OPENFISCAL_API_KEY", "Key", "열린재정(재정정보공개시스템)"),
    "subsidy": ExternalApi("subsidy", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(기획예산처 국고보조금)"),
    "policydocs": ExternalApi("policydocs", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(국립세종도서관 정책정보)"),
    "company": ExternalApi("company", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(금융위원회 기업정보)"),
    "transit": ExternalApi("transit", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(국토교통부 교통카드)"),
    "opendata": ExternalApi("opendata", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(지역 관광·문화시설·체육기금·공항)"),
    "g2b": ExternalApi("g2b", "DATA_GO_KR_API_KEY", "serviceKey", "공공데이터포털(조달청 나라장터)"),
    "lofin": ExternalApi("lofin", "LOFIN365_API_KEY", "Key", "지방재정365(지방재정통합공개시스템)"),
    "ecos": ExternalApi("ecos", "ECOS_API_KEY", "key", "한국은행 경제통계시스템(ECOS)"),
    "clik": ExternalApi("clik", "CLIK_API_KEY", "key", "지방의정포털(지방의회 회의록·의안)"),
    "assembly": ExternalApi("assembly", "ASSEMBLY_API_KEY", "KEY", "열린국회정보(국회 의안·회의록)"),
}


def extract_external_key(api: ExternalApi, raw: str) -> str:
    """키 값만, 또는 키가 들어간 요청 URL 전체를 받아 키만 골라낸다. 오류 메시지에 입력값을 넣지 않는다."""
    value = (raw or "").strip().strip("'\"").strip()
    if not value:
        raise ConfigError(
            f"{api.title} 인증키({api.env})가 설정되어 있지 않습니다. "
            "발급·입력 방법은 get_api_key_guide 도구의 other_apis에서 볼 수 있습니다."
        )
    if f"{api.param}=" in value:
        query = urlsplit(value).query if "://" in value else value.split("?", 1)[-1]
        found = parse_qs(query, keep_blank_values=True).get(api.param, [])
        value = (found[0] if found else "").strip()
        if not value:
            raise ConfigError(f"붙여넣은 URL에서 {api.param} 값을 찾지 못했습니다. {api.env}에는 키 값만 넣어 주세요.")
    elif "://" in value or "&" in value:
        raise ConfigError(f"{api.env} 값이 URL처럼 보이지만 {api.param} 값이 없습니다. 키 값만 넣어 주세요.")
    if any(c.isspace() for c in value):
        raise ConfigError(f"{api.env} 값에 공백이 들어 있습니다. 키 값만 넣어 주세요.")
    if "%" in value:  # 공공데이터포털의 'Encoding' 키 → 원래 값으로(요청할 때 다시 인코딩된다)
        value = unquote(value)
    return value


def external_key(name: str, env_file: Path | None = None) -> str:
    api = EXTERNAL_APIS[name]
    return extract_external_key(api, _env_value(api.env, env_file))


def external_key_status(name: str, env_file: Path | None = None) -> tuple[str, str, KeySource]:
    """('missing' | 'invalid' | 'set', 설명, 출처). 키 값은 돌려주지 않는다."""
    api = EXTERNAL_APIS[name]
    raw, kind, path = _env_lookup(api.env, env_file)
    source = KeySource(kind=kind, path=path)
    if not raw:
        return "missing", f"{api.title} 인증키({api.env})가 설정되어 있지 않습니다.", source
    try:
        extract_external_key(api, raw)
    except ConfigError as e:
        return "invalid", str(e), source
    return "set", f"{api.title} 인증키가 설정되어 있습니다.", source
