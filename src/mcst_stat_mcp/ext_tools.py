"""KOPIS(공연예술통합전산망)·KOBIS(영화관입장권통합전산망) 도구.

server.py가 register(mcp)로 등록한다. 키(KOPIS_API_KEY, KOBIS_API_KEY)는 문화셈터 키와 따로이며,
없으면 그 기관의 도구만 키 안내 오류를 낸다.

출처 규칙:
- KOPIS: 키 발급 화면이 '서비스를 만들 때 반드시 함께 밝히라'는 집계 안내(KOPIS_REQUIRED_NOTE)를 결과마다 붙인다.
- KOBIS: 이용약관(제3조 5항)대로 다른 자료와 섞지 말고 따로 보여 주며 출처를 밝히도록 안내를 붙인다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import assembly, company, council, customs, ecos, fiscal, g2b, kobis, kopis, lofin, opendata, permits, policydocs, policynews, subsidy, tourstat, transit
from .config import EXTERNAL_APIS, ConfigError, external_key, external_key_status
from .extbase import ExternalApiError, ExternalClient, numberize

logger = logging.getLogger(__name__)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True, idempotentHint=True)

EXT_NOTICE = (
    "문화체육관광부·예술경영지원센터·영화진흥위원회와 무관한 비공식 도구입니다. "
    "수치는 각 기관 Open API 응답을 옮긴 것입니다."
)
KOPIS_CITATION = "출처: 공연예술통합전산망(KOPIS, https://www.kopis.or.kr)"
KOPIS_REQUIRED_NOTE = (
    "집계대상: 모든 공연 데이터 전송기관. 집계 데이터는 공연예술통합전산망 연계기관의 티켓판매시스템에서 "
    "발권된 분량을 기준으로 제공하므로 해당 공연의 전체 관객 수와 차이가 있을 수 있습니다."
)
KOBIS_CITATION = "출처: 영화진흥위원회 영화관입장권통합전산망(KOBIS, https://www.kobis.or.kr) 오픈API"
KOBIS_USAGE_NOTE = (
    "KOBIS 이용약관에 따라 이 결과는 다른 자료(예: 문화셈터·KOPIS 수치)와 섞지 말고 따로 보여 주며 출처를 밝힙니다. "
    "결과는 실시간 조회용이며 이 서버는 디스크에 저장하지 않습니다."
)

KEY_GUIDES = {
    "kopis": {
        "steps": [
            "공연예술통합전산망(https://www.kopis.or.kr) 상단 '고객센터' → 'OPEN API' → '인증키 발급신청'을 엽니다.",
            "이메일과 서비스 목적(예: 학술 활동, 기타)을 적고 개인정보 수집에 동의한 뒤 등록합니다.",
            "적은 이메일로 인증키가 옵니다. 키는 발급일부터 1년간 쓸 수 있고, 3개월 이상 쓰지 않으면 승인이 취소됩니다"
            "(연장 신청: kopis@gokams.or.kr).",
            "받은 키를 아래 where_to_put 위치의 KOPIS_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": "https://www.kopis.or.kr/por/cs/openapi/openApiUseSend.do?menuId=MNU_00074",
    },
    "kobis": {
        "steps": [
            "영화진흥위원회 오픈API(https://www.kobis.or.kr/kobisopenapi)에 회원가입하고 로그인합니다.",
            "'키 발급/관리'에서 키를 발급받습니다. 키는 다른 사람에게 주거나 나눠 쓸 수 없습니다(이용약관 제3조 4항).",
            "받은 키를 아래 where_to_put 위치의 KOBIS_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": "https://www.kobis.or.kr/kobisopenapi/homepg/main/main.do",
    },
    "datagokr": {
        "steps": [
            "공공데이터포털(https://www.data.go.kr)에 로그인합니다.",
            "'한국문화관광연구원_출입국관광통계서비스_GW' 화면에서 '활용신청'을 누릅니다(자동승인, 무료).",
            "마이페이지 → 개발계정에서 일반 인증키를 복사합니다(Encoding·Decoding 어느 쪽이든 됩니다). "
            "승인 직후에는 키가 통하기까지 1시간쯤 걸릴 수 있습니다.",
            "키를 아래 where_to_put 위치의 DATA_GO_KR_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": tourstat.SITE_URL,
    },
    "customs": {
        "steps": [
            "공공데이터포털(https://www.data.go.kr)에 로그인합니다.",
            "'관세청_품목별 국가별 수출입실적(GW)' 화면에서 '활용신청'을 누릅니다(개발단계 자동승인, 무료). "
            "출입국관광통계를 이미 신청했더라도 이 API는 따로 신청해야 하며, 이름이 비슷한 '국가별 수출입실적(GW)'은 다른 API입니다.",
            "키는 출입국관광통계와 같은 일반 인증키를 씁니다. 이미 DATA_GO_KR_API_KEY에 넣었다면 다시 넣을 필요가 없습니다. "
            "승인 직후에는 1시간쯤 걸릴 수 있습니다.",
        ],
        "link": customs.SITE_URL,
    },
    "permits": {
        "steps": [
            "공공데이터포털(https://www.data.go.kr)에 로그인합니다.",
            "쓸 업종의 '행정안전부_분야_업종 조회서비스' 화면에서 '활용신청'을 누릅니다(개발단계 자동승인, 무료). "
            "195종을 모두 신청할 필요는 없고 쓸 업종만 하나씩 신청합니다. 업종별 신청 화면은 permit_types의 apply_link에 있습니다.",
            "키는 출입국관광통계와 같은 일반 인증키를 씁니다. 이미 DATA_GO_KR_API_KEY에 넣었다면 다시 넣을 필요가 없습니다.",
        ],
        "link": permits.SITE_URL,
    },
    "policynews": {
        "steps": [
            "공공데이터포털(https://www.data.go.kr)에 로그인합니다.",
            "'문화체육관광부_정책브리핑_정책뉴스_API' 화면에서 '활용신청'을 누릅니다(무료).",
            "키는 출입국관광통계와 같은 일반 인증키를 씁니다. 이미 DATA_GO_KR_API_KEY에 넣었다면 다시 넣을 필요가 없습니다.",
        ],
        "link": policynews.SITE_URL,
    },
    "subsidy": {
        "steps": [
            "출입국관광통계와 같은 공공데이터포털 인증키(DATA_GO_KR_API_KEY)를 씁니다.",
            "'기획예산처_국고보조금 정보'를 활용신청합니다(무료, 자동승인). 바로 안 되면 1시간쯤 뒤에 다시 해 봅니다.",
        ],
        "link": subsidy.SITE_URL,
    },
    "policydocs": {
        "steps": [
            "출입국관광통계와 같은 공공데이터포털 인증키(DATA_GO_KR_API_KEY)를 씁니다.",
            "'문화체육관광부 국립중앙도서관_국립세종도서관_국내외 정책정보 데이터'를 활용신청합니다(무료). 바로 안 되면 1시간쯤 뒤에 다시 해 봅니다.",
        ],
        "link": policydocs.SITE_URL,
    },
    "company": {
        "steps": [
            "출입국관광통계와 같은 공공데이터포털 인증키(DATA_GO_KR_API_KEY)를 씁니다.",
            f"'금융위원회_기업 재무정보'와 '금융위원회_기업기본정보'({company.INFO_URL})를 둘 다 활용신청합니다(무료, 자동승인).",
        ],
        "link": company.SITE_URL,
    },
    "transit": {
        "steps": [
            "출입국관광통계와 같은 공공데이터포털 인증키(DATA_GO_KR_API_KEY)를 씁니다.",
            f"'국토교통부_최빈교통이용경로데이터'와 '국토교통부_대중교통 이용인원수'({transit.COUNT_URL})를 둘 다 활용신청합니다(무료).",
        ],
        "link": transit.ROUTE_URL,
    },
    "g2b": {
        "steps": [
            "출입국관광통계와 같은 공공데이터포털 인증키(DATA_GO_KR_API_KEY)를 씁니다.",
            "'조달청_나라장터 공공데이터개방표준서비스'를 활용신청합니다(무료, 자동승인).",
        ],
        "link": g2b.SITE_URL,
    },
    "opendata": {
        "steps": [
            "출입국관광통계와 같은 공공데이터포털 인증키(DATA_GO_KR_API_KEY)를 씁니다.",
            "쓰려는 자료마다 활용신청합니다(무료, 자동승인): " + ", ".join(f"{t}({opendata.PORTAL.format(n)})" for n, t in opendata.DATASETS.values()),
        ],
        "link": opendata.page_url("지역별 방문자 수"),
    },
    "ecos": {
        "steps": [
            "한국은행 경제통계시스템 Open API(https://ecos.bok.or.kr/api/)에서 '인증키 신청'을 누르고 약관에 동의한 뒤 필수 항목을 적습니다(무료).",
            "받은 키를 아래 where_to_put 위치의 ECOS_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": ecos.KEY_URL,
    },
    "clik": {
        "steps": [
            "국회도서관 지방의정포털(https://clik.nanet.go.kr)에 로그인합니다(회원가입 필요).",
            "Open API 안내 화면에서 이용신청을 합니다(무료). 승인까지 시간이 걸릴 수 있습니다. 키 하나로 하루 1,000번 조회합니다.",
            "받은 키를 아래 where_to_put 위치의 CLIK_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": council.GUIDE_URL,
    },
    "lofin": {
        "steps": [
            "지방재정365(https://www.lofin365.go.kr)에 로그인합니다.",
            "재정데이터 개방 → 재정 데이터셋에서 아무 데이터셋이나 열어 OpenApi의 '인증키 신청'을 누릅니다(무료). 키 하나로 146개 데이터셋을 모두 씁니다.",
            "받은 키를 아래 where_to_put 위치의 LOFIN365_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": lofin.SITE_URL,
    },
    "openfiscal": {
        "steps": [
            "열린재정(https://www.openfiscaldata.go.kr)에 로그인합니다(회원가입 필요).",
            "'재정자료‧분석실' → '재정정보 공개' → 'OPEN API' → '인증키 발급'에서 활용 목적을 적고 발급받습니다.",
            "'인증키 목록'에서 키를 복사합니다. 키 하나로 열린재정 Open API 데이터셋 모두를 부를 수 있습니다"
            "(데이터셋마다 하루 호출 한도가 있음, 대개 1,000건).",
            "키를 아래 where_to_put 위치의 OPENFISCAL_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": fiscal.KEY_URL,
    },
    "assembly": {
        "steps": [
            "열린국회정보(https://open.assembly.go.kr)에 로그인합니다(회원가입 필요).",
            "'Open API' → '인증키 발급'에서 활용 목적을 적고 발급받습니다.",
            "받은 키를 아래 where_to_put 위치의 ASSEMBLY_API_KEY에 넣고 Claude를 다시 시작합니다.",
        ],
        "link": assembly.KEY_URL,
    },
}


# 확장(.mcpb) 설정 화면의 칸 이름(manifest.json의 user_config title과 같아야 함)
API_BOX = {
    "KOPIS_API_KEY": "KOPIS(공연예술통합전산망) Open API 키",
    "KOBIS_API_KEY": "KOBIS(영화관입장권통합전산망) Open API 키",
    "DATA_GO_KR_API_KEY": "공공데이터포털 인증키(출입국관광통계·관세청·인허가·정책뉴스)",
    "OPENFISCAL_API_KEY": "열린재정 Open API 인증키",
    "ASSEMBLY_API_KEY": "열린국회정보 Open API 인증키",
    "LOFIN365_API_KEY": "지방재정365 Open API 인증키",
    "CLIK_API_KEY": "지방의정포털 Open API 인증키",
}


def _where_to_put(env: str, kind: str | None = None) -> list[str]:
    places = [
        f".mcpb 확장으로 설치했다면: Claude 데스크톱 설정의 확장(Extensions) 목록 → 문화체육관광 연구자용 MCP → '{API_BOX.get(env, env)}' 칸({env})",
        f"설정 파일로 직접 연결했다면: claude_desktop_config.json의 mcpServers.mcst-stat.env.{env}",
        f"개발용 체크아웃이라면: 프로젝트 폴더의 .env 파일({env}=...)",
    ]
    if kind == "cloudrun":
        places.insert(0, (
            f"(지금 쓰는 곳) Cloud Run 개인 원격 서버라면: 운영자 PC의 프로젝트 폴더 .env(또는 Claude 설정 파일)에서 "
            f"{env}를 고친 뒤 scripts/deploy_cloudrun.py를 다시 실행"
        ))
    return places


# ---- 클라이언트 상태 ----

class _State:
    clients: dict[str, ExternalClient] = {}


_state = _State()
_CLASSES: dict[str, type[ExternalClient]] = {
    "kopis": kopis.KopisClient, "kobis": kobis.KobisClient, "datagokr": tourstat.TourStatClient,
    "customs": customs.CustomsClient, "permits": permits.PermitClient, "policynews": policynews.PolicyNewsClient, "lofin": lofin.LofinClient, "subsidy": subsidy.SubsidyClient,
    "policydocs": policydocs.PolicyDocsClient, "company": company.CompanyClient, "transit": transit.TransitClient, "opendata": opendata.OpenDataClient, "ecos": ecos.EcosClient, "g2b": g2b.G2bClient,
    "openfiscal": fiscal.FiscalClient, "clik": council.CouncilClient, "assembly": assembly.AssemblyClient,
}


def get_ext_client(name: str) -> Any:
    client = _state.clients.get(name)
    if client is None:
        try:
            key = external_key(name)
        except ConfigError as e:
            raise ToolError(str(e)) from None
        client = _CLASSES[name](key)
        _state.clients[name] = client
    return client


def set_ext_client(name: str, client: Any | None) -> None:
    """테스트에서 가짜 클라이언트를 끼우거나 지울 때 쓴다."""
    if client is None:
        _state.clients.pop(name, None)
    else:
        _state.clients[name] = client


async def close_ext_clients() -> None:
    for name, client in list(_state.clients.items()):
        if not isinstance(client, ExternalClient):  # 테스트용 가짜 클라이언트는 건드리지 않는다
            continue
        _state.clients.pop(name, None)
        try:
            await client.aclose()
        except Exception as e:  # 종료 중 오류로 멈추지 않게
            logger.warning("%s 클라이언트 종료 중 오류: %s", name, type(e).__name__)


T = TypeVar("T")


async def _guard(fn: Callable[[], Awaitable[T]]) -> T:
    try:
        return await fn()
    except ToolError:
        raise
    except (ExternalApiError, ConfigError, ValueError) as e:
        raise ToolError(str(e)) from None


# ---- 입력값 정리 ----

def parse_date(value: str | None, name: str) -> date | None:
    if value is None or not str(value).strip():
        return None
    s = str(value).strip().replace("-", "").replace(".", "").replace("/", "").replace(" ", "")
    try:
        return datetime.strptime(s, "%Y%m%d").date()
    except ValueError:
        raise ToolError(f"{name}는 날짜(예: 2026-12-01 또는 20261201)여야 합니다.") from None


def date_range(
    start: str | None, end: str | None, *, default_start: date, default_end: date, max_days: int = kopis.MAX_DAYS,
) -> tuple[date, date]:
    span = timedelta(days=(default_end - default_start).days)
    s, e = parse_date(start, "start_date"), parse_date(end, "end_date")
    if s and not e:
        e = min(s + span, s + timedelta(days=max_days - 1))
    elif e and not s:
        s = max(e - span, e - timedelta(days=max_days - 1))
    elif not s and not e:
        s, e = default_start, default_end
    assert s is not None and e is not None
    if e < s:
        raise ToolError("end_date가 start_date보다 앞입니다.")
    days = (e - s).days + 1
    if days > max_days:
        raise ToolError(f"조회 기간은 최대 {max_days}일입니다(지금 {days}일). 기간을 나눠 여러 번 조회하세요.")
    return s, e


def ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def dotted(d: date) -> str:
    return d.strftime("%Y.%m.%d")


def resolve_genre(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    v = value.strip()
    codes = [c.strip().upper() for c in v.split("|")]
    if all(c in kopis.GENRES for c in codes):
        return "|".join(codes)
    key = v.replace(" ", "")
    if key in kopis.GENRE_ALIASES:
        return kopis.GENRE_ALIASES[key]
    for code, name in kopis.GENRES.items():
        if key in name.replace(" ", ""):
            return code
    raise ToolError(
        f"'{value}' 장르를 찾지 못했습니다. 장르 코드나 이름을 쓰세요: "
        + ", ".join(f"{c}={n}" for c, n in kopis.GENRES.items())
    )


def resolve_area(value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    v = str(value).strip()
    if v.isdigit():
        return v
    for code, name in kopis.AREAS.items():
        if v in name or name in v:
            return code
    raise ToolError(
        f"'{value}' 지역을 찾지 못했습니다. 시도 코드나 이름을 쓰세요: "
        + ", ".join(f"{c}={n}" for c, n in kopis.AREAS.items())
    )


def _clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(int(n), hi))


def _labels(rows: list[dict[str, Any]], table: dict[str, str]) -> dict[str, str]:
    keys: list[str] = []
    for r in rows:
        keys.extend(k for k in r if k not in keys)
    return {k: table[k] for k in keys if k in table}


def kopis_source(service: str, start: date | None = None, end: date | None = None) -> dict[str, Any]:
    src: dict[str, Any] = {
        "provider": "공연예술통합전산망(KOPIS) · 예술경영지원센터",
        "service": service,
        "link": kopis.SITE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": KOPIS_CITATION,
        "required_note": KOPIS_REQUIRED_NOTE,
        "notice": EXT_NOTICE,
    }
    if start and end:
        src["period"] = f"{dotted(start)}~{dotted(end)}"
    return src


def kobis_source(service: str, show_range: str | None = None) -> dict[str, Any]:
    src: dict[str, Any] = {
        "provider": "영화관입장권통합전산망(KOBIS) · 영화진흥위원회",
        "service": service,
        "link": kobis.SITE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": KOBIS_CITATION,
        "usage_note": KOBIS_USAGE_NOTE,
        "notice": EXT_NOTICE,
    }
    if show_range:
        src["show_range"] = show_range
    return src


def _names(items: Any, key: str = "peopleNm") -> list[str]:
    if not isinstance(items, list):
        return []
    return [str(i.get(key)) for i in items if isinstance(i, dict) and i.get(key)]


# ---- 키 안내 (server.get_api_key_guide에서 부름) ----

async def key_overview(check: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, api in EXTERNAL_APIS.items():
        status, message, source = external_key_status(name)
        entry: dict[str, Any] = {
            "title": api.title,
            "env": api.env,
            "key_status": status,
            "key_source": source.kind,
            "message": message,
            "steps": KEY_GUIDES[name]["steps"],
            "apply_link": KEY_GUIDES[name]["link"],
            "where_to_put": _where_to_put(api.env, source.kind),
        }
        if check and status == "set":
            try:
                await get_ext_client(name).verify_key()
                entry["verified"] = True
                entry["message"] = message + " 시험 호출 결과 정상입니다."
            except (ExternalApiError, ToolError) as e:
                entry["verified"] = False
                entry["message"] = message + f" 다만 시험 호출이 실패했습니다: {getattr(e, 'message', str(e))}"
        out[name] = entry
    return out


# ---- 도구 등록 ----

BOX_OFFICE_PERIODS = {"daily": None, "weekly": "0", "weekend": "1", "weekdays": "2"}
MOVIE_TYPES = {"all": None, "commercial": "N", "diversity": "Y"}
NATIONS = {"all": None, "korean": "K", "foreign": "F"}


def register(mcp: MCPServer) -> None:  # noqa: C901 - 도구 정의 모음
    # ---------- KOBIS ----------

    @mcp.tool(annotations=READ_ONLY)
    async def kobis_box_office(
        period: str = "daily",
        target_date: str | None = None,
        movie_type: str = "all",
        nation: str = "all",
        area_code: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """영화 박스오피스(관객수·매출액·스크린수·누적 관객) 순위를 KOBIS(영화관입장권통합전산망)에서 가져온다.

        - period: daily(일별, 기본) | weekly(주간 월~일) | weekend(주말 금~일) | weekdays(주중 월~목)
        - target_date: 기준일(예 '2026-12-01'). 비우면 일별은 어제, 주간·주말·주중은 7일 전이 들어간 주
        - movie_type: all | commercial(상업영화) | diversity(다양성영화)
        - nation: all | korean(한국영화) | foreign(외국영화)
        - area_code: 상영 지역 코드(kobis_codes('0105000000')로 확인, 예 서울 '0105001'). 비우면 전국
        - limit: 1~10 (KOBIS는 최대 10위까지 준다)
        답할 때 source(출처·조회기간)를 밝히고, KOBIS 결과는 다른 기관 수치와 섞지 말고 따로 보여 준다.
        """

        async def run() -> dict[str, Any]:
            p = period.strip().lower()
            if p not in BOX_OFFICE_PERIODS:
                raise ToolError("period는 daily, weekly, weekend, weekdays 중 하나입니다.")
            if movie_type not in MOVIE_TYPES or nation not in NATIONS:
                raise ToolError("movie_type은 all/commercial/diversity, nation은 all/korean/foreign 중 하나입니다.")
            default = kobis.yesterday() if p == "daily" else date.today() - timedelta(days=7)
            d = parse_date(target_date, "target_date") or default
            if d >= date.today():
                raise ToolError("오늘이나 앞날의 박스오피스는 아직 집계되지 않았습니다. 어제 이전 날짜를 넣어 주세요.")
            params = {
                "targetDt": ymd(d),
                "itemPerPage": str(_clamp(limit, 1, kobis.MAX_BOX_OFFICE_ROWS)),
                "multiMovieYn": MOVIE_TYPES[movie_type],
                "repNationCd": NATIONS[nation],
                "wideAreaCd": (area_code or "").strip() or None,
            }
            client = get_ext_client("kobis")
            if p == "daily":
                result = await client.daily_box_office(params)
                rows = result.get("dailyBoxOfficeList") or []
            else:
                result = await client.weekly_box_office({**params, "weekGb": BOX_OFFICE_PERIODS[p]})
                rows = result.get("weeklyBoxOfficeList") or []
            movies = [numberize(r, kobis.NUMERIC_FIELDS) for r in rows if isinstance(r, dict)]
            out: dict[str, Any] = {
                "box_office_type": result.get("boxofficeType"),
                "show_range": result.get("showRange"),
                "filters": {"period": p, "target_date": d.isoformat(), "movie_type": movie_type,
                            "nation": nation, "area_code": params["wideAreaCd"]},
                "movies": movies,
                "fields": _labels(movies, kobis.FIELD_LABELS),
                "source": kobis_source("박스오피스", result.get("showRange")),
            }
            if result.get("yearWeekTime"):
                out["year_week"] = result["yearWeekTime"]
            if not movies:
                out["note"] = "자료가 없습니다. 날짜·조건을 확인하세요(어제 자료는 아침 이후에 집계될 수 있음)."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kobis_search_movies(
        movie_name: str | None = None,
        director_name: str | None = None,
        open_year_from: str | None = None,
        open_year_to: str | None = None,
        page: int = 1,
        limit: int = 20,
    ) -> dict[str, Any]:
        """KOBIS에서 영화를 영화명·감독명·개봉연도로 찾는다. 결과의 movie_code를 kobis_movie_info에 넣는다.

        - movie_name, director_name: 이름 일부
        - open_year_from, open_year_to: 개봉연도 범위(YYYY)
        - page, limit: 쪽 번호와 쪽당 개수(최대 100)
        조건을 하나 이상 넣는다.
        """

        async def run() -> dict[str, Any]:
            if not any(x and str(x).strip() for x in (movie_name, director_name, open_year_from, open_year_to)):
                raise ToolError("movie_name, director_name, open_year_from/to 중 하나 이상을 넣어 주세요.")
            for y, n in ((open_year_from, "open_year_from"), (open_year_to, "open_year_to")):
                if y and not (str(y).strip().isdigit() and len(str(y).strip()) == 4):
                    raise ToolError(f"{n}는 4자리 연도(예 2024)여야 합니다.")
            params = {
                "movieNm": (movie_name or "").strip() or None,
                "directorNm": (director_name or "").strip() or None,
                "openStartDt": (open_year_from or "").strip() or None,
                "openEndDt": (open_year_to or "").strip() or None,
                "curPage": str(max(1, int(page))),
                "itemPerPage": str(_clamp(limit, 1, 100)),
            }
            result = await get_ext_client("kobis").movies(params)
            movies = [
                {
                    "movie_code": m.get("movieCd"), "name": m.get("movieNm"), "name_en": m.get("movieNmEn"),
                    "production_year": m.get("prdtYear"), "open_date": m.get("openDt"), "type": m.get("typeNm"),
                    "status": m.get("prdtStatNm"), "nations": m.get("nationAlt"), "genres": m.get("genreAlt"),
                    "directors": _names(m.get("directors")), "companies": _names(m.get("companys"), "companyNm"),
                }
                for m in result.get("movieList") or [] if isinstance(m, dict)
            ]
            return {
                "total": result.get("totCnt"),
                "page": max(1, int(page)),
                "movies": movies,
                "source": kobis_source("영화목록"),
                "next_step": "movie_code를 kobis_movie_info에 넣으면 상영시간·출연·관람등급 등 상세 정보를 볼 수 있습니다.",
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kobis_search_people(name: str | None = None, movie_name: str | None = None, page: int = 1, limit: int = 20) -> dict[str, Any]:
        """KOBIS에서 영화인(감독·배우·제작진)을 이름이나 참여한 영화로 찾아 대표 분야와 작품 목록을 본다.

        - name: 영화인 이름, movie_name: 참여한 영화 이름 일부. 하나 이상 적는다
        - page, limit: 쪽 번호와 쪽당 개수(최대 100)
        이름이 같은 사람이 있으므로 작품을 보고 구분한다.
        """

        async def run() -> dict[str, Any]:
            if not any(x and x.strip() for x in (name, movie_name)):
                raise ToolError("name, movie_name 중 하나 이상을 넣어 주세요.")
            result = await get_ext_client("kobis").people({"peopleNm": (name or "").strip(), "filmoNames": (movie_name or "").strip(), "curPage": str(max(1, int(page))), "itemPerPage": str(_clamp(limit, 1, 100))})
            return {"total": result.get("totCnt"), "page": max(1, int(page)), "people": [
                {"people_code": p.get("peopleCd"), "name": p.get("peopleNm"), "name_en": p.get("peopleNmEn"), "role": p.get("repRoleNm"), "films": [f for f in str(p.get("filmoNames") or "").split("|") if f]}
                for p in result.get("peopleList") or []], "source": kobis_source("영화인목록")}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kobis_search_companies(name: str | None = None, ceo_name: str | None = None, page: int = 1, limit: int = 20) -> dict[str, Any]:
        """KOBIS에서 영화사(제작·배급·수입사 등)를 찾아 분류, 대표자, 작품 목록을 본다.

        - name: 영화사 이름 일부, ceo_name: 대표자 이름. 하나 이상 적는다
        - page, limit: 쪽 번호와 쪽당 개수(최대 100)
        매출 같은 재무 정보는 company_search와 company_finance로 본다.
        """

        async def run() -> dict[str, Any]:
            if not any(x and x.strip() for x in (name, ceo_name)):
                raise ToolError("name, ceo_name 중 하나 이상을 넣어 주세요.")
            result = await get_ext_client("kobis").companies({"companyNm": (name or "").strip(), "ceoNm": (ceo_name or "").strip(), "curPage": str(max(1, int(page))), "itemPerPage": str(_clamp(limit, 1, 100))})
            return {"total": result.get("totCnt"), "page": max(1, int(page)), "companies": [
                {"company_code": c.get("companyCd"), "name": c.get("companyNm"), "name_en": c.get("companyNmEn"), "types": c.get("companyPartNames"), "ceo": c.get("ceoNm"), "films": [f for f in str(c.get("filmoNames") or "").split(",") if f][:50]}
                for c in result.get("companyList") or []], "source": kobis_source("영화사목록")}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kobis_movie_info(movie_code: str) -> dict[str, Any]:
        """KOBIS 영화 상세정보(상영시간·제작국가·장르·감독·주요 배우·영화사·관람등급)를 가져온다.

        - movie_code: kobis_search_movies나 kobis_box_office 결과의 영화코드(movieCd, 예 '20247221', '2025A108')
        """

        async def run() -> dict[str, Any]:
            code = (movie_code or "").strip()
            if not (code.isascii() and code.isalnum() and len(code) <= 12):
                raise ToolError("movie_code는 KOBIS 영화코드입니다(예 '20247221', '2025A108').")
            info = (await get_ext_client("kobis").movie_info(code)).get("movieInfo") or {}
            if not info:
                raise ToolError(f"영화코드 {code}의 정보가 없습니다.")
            actors = info.get("actors") if isinstance(info.get("actors"), list) else []
            return {
                "movie_code": info.get("movieCd"), "name": info.get("movieNm"), "name_en": info.get("movieNmEn"),
                "name_original": info.get("movieNmOg"), "show_minutes": info.get("showTm"),
                "production_year": info.get("prdtYear"), "open_date": info.get("openDt"),
                "status": info.get("prdtStatNm"), "type": info.get("typeNm"),
                "nations": _names(info.get("nations"), "nationNm"), "genres": _names(info.get("genres"), "genreNm"),
                "directors": _names(info.get("directors")),
                "actors": [
                    {"name": a.get("peopleNm"), "cast": a.get("cast")} for a in actors[:20] if isinstance(a, dict)
                ],
                "companies": [
                    {"name": c.get("companyNm"), "role": c.get("companyPartNm")}
                    for c in info.get("companys") or [] if isinstance(c, dict)
                ],
                "audits": [
                    {"no": a.get("auditNo"), "grade": a.get("watchGradeNm")}
                    for a in info.get("audits") or [] if isinstance(a, dict)
                ],
                "source": kobis_source("영화 상세정보"),
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kobis_codes(group: str = "0105000000") -> dict[str, Any]:
        """KOBIS 공통코드 목록을 보여 준다. 박스오피스 지역 코드 등을 찾을 때 쓴다.

        - group: '0105000000'(상영 지역, 기본) | '2204'(국적) | '2201'(영화유형) 등 상위 코드
        """

        async def run() -> dict[str, Any]:
            g = (group or "").strip()
            if not g.isdigit():
                raise ToolError("group은 숫자로 된 상위 코드입니다(예 '0105000000').")
            result = await get_ext_client("kobis").codes(g)
            codes = [
                {"code": c.get("fullCd"), "name": c.get("korNm"), "name_en": c.get("engNm")}
                for c in result.get("codes") or [] if isinstance(c, dict)
            ]
            return {"group": g, "group_name": kobis.CODE_GROUPS.get(g), "codes": codes,
                    "source": kobis_source("공통코드")}

        return await _guard(run)

    # ---------- KOPIS ----------

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_search_performances(
        start_date: str | None = None,
        end_date: str | None = None,
        title: str | None = None,
        venue: str | None = None,
        genre: str | None = None,
        area: str | None = None,
        state: str | None = None,
        kids_only: bool = False,
        open_run_only: bool = False,
        page: int = 1,
        rows: int = 20,
    ) -> dict[str, Any]:
        """KOPIS(공연예술통합전산망)에서 기간 안에 공연하는 공연 목록을 찾는다.

        - start_date, end_date: 기간(최대 31일). 비우면 오늘부터 30일 뒤까지
        - title: 공연명 일부, venue: 공연시설명 일부(예 '예술의전당')
        - genre: 장르 코드나 이름(연극·뮤지컬·클래식·국악·대중음악·무용·대중무용·서커스/마술·복합)
        - area: 시도 이름이나 코드(예 '서울', '11')
        - state: 공연예정 | 공연중 | 공연완료 (또는 01·02·03)
        - kids_only: 아동공연만, open_run_only: 오픈런만
        - page, rows: 쪽 번호와 쪽당 개수(최대 100)
        결과의 performance_id(mt20id)를 kopis_performance_detail에 넣으면 상세 정보를 본다.
        """

        async def run() -> dict[str, Any]:
            today = date.today()
            s, e = date_range(start_date, end_date, default_start=today, default_end=today + timedelta(days=30))
            st = None
            if state and state.strip():
                v = state.strip()
                st = v if v in kopis.PERFORMANCE_STATES else next(
                    (c for c, n in kopis.PERFORMANCE_STATES.items() if n == v.replace(" ", "")), None)
                if st is None:
                    raise ToolError("state는 공연예정, 공연중, 공연완료 중 하나입니다.")
            n = _clamp(rows, 1, kopis.MAX_ROWS)
            params = {
                "stdate": ymd(s), "eddate": ymd(e), "cpage": str(max(1, int(page))), "rows": str(n),
                "shprfnm": (title or "").strip() or None, "shprfnmfct": (venue or "").strip() or None,
                "shcate": resolve_genre(genre), "signgucode": resolve_area(area), "prfstate": st,
                "kidstate": "Y" if kids_only else None, "openrun": "Y" if open_run_only else None,
            }
            result = await get_ext_client("kopis").performances(params)
            items = [dict(r, performance_id=r.get("mt20id")) for r in result]
            out: dict[str, Any] = {
                "period": f"{dotted(s)}~{dotted(e)}",
                "page": max(1, int(page)),
                "count": len(items),
                "performances": items,
                "fields": _labels(items, kopis.FIELD_LABELS),
                "source": kopis_source("공연목록", s, e),
            }
            if len(items) >= n:
                out["note"] = f"한 쪽({n}건)이 가득 찼습니다. page를 늘려 다음 쪽을 보거나 조건을 좁히세요."
            if not items:
                out["note"] = "조건에 맞는 공연이 없습니다."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_search_festivals(start_date: str | None = None, end_date: str | None = None, title: str | None = None, genre: str | None = None, area: str | None = None, page: int = 1, rows: int = 50) -> dict[str, Any]:
        """KOPIS에서 기간 안에 열리는 공연 축제에 속한 공연 목록을 찾는다. 지역 축제(먹거리·꽃 축제 등) 목록은 아니다.

        - start_date, end_date: 기간(최대 31일). 비우면 오늘부터 30일 뒤까지
        - title: 이름 일부, genre: 장르 이름(연극·뮤지컬 등), area: 시도 이름
        - page, rows: 쪽 번호와 쪽당 개수(최대 100)
        한 축제에 공연이 여러 개이면 공연마다 한 줄이다. 축제 수라고 쓰지 않는다. performance_id를 kopis_performance_detail에 넣으면 상세 정보를 본다.
        """

        async def run() -> dict[str, Any]:
            today = date.today()
            s, e = date_range(start_date, end_date, default_start=today, default_end=today + timedelta(days=30))
            n = _clamp(rows, 1, kopis.MAX_ROWS)
            result = await get_ext_client("kopis").festivals({"stdate": ymd(s), "eddate": ymd(e), "cpage": str(max(1, int(page))), "rows": str(n), "shprfnm": (title or "").strip() or None, "shcate": resolve_genre(genre), "signgucode": resolve_area(area)})
            items = [dict(r, performance_id=r.get("mt20id")) for r in result]
            out: dict[str, Any] = {"period": f"{dotted(s)}~{dotted(e)}", "page": max(1, int(page)), "count": len(items), "performances": items, "fields": _labels(items, kopis.FIELD_LABELS), "source": kopis_source("축제목록", s, e)}
            if len(items) >= n:
                out["note"] = f"한 쪽({n}건)이 가득 찼습니다. page를 늘려 다음 쪽을 보거나 조건을 좁히세요."
            elif not items:
                out["note"] = "조건에 맞는 공연이 없습니다."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_performance_detail(performance_id: str) -> dict[str, Any]:
        """KOPIS 공연 상세정보(기간·공연장·출연진·런타임·관람연령·티켓가격·공연시간·제작사·예매처)를 가져온다.

        - performance_id: 공연ID(mt20id, 예 'PF132236')
        """

        async def run() -> dict[str, Any]:
            pid = (performance_id or "").strip().upper()
            if not (pid.startswith("PF") and pid[2:].isdigit()):
                raise ToolError("performance_id는 'PF'로 시작하는 공연ID입니다(예 'PF132236').")
            rows = await get_ext_client("kopis").performance_detail(pid)
            if not rows:
                raise ToolError(f"공연 {pid}의 정보가 없습니다.")
            return {
                "performance": rows[0],
                "fields": _labels(rows[:1], kopis.FIELD_LABELS),
                "link": kopis.SITE_URL,
                "source": kopis_source("공연상세"),
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_search_venues(
        name: str | None = None, area: str | None = None, page: int = 1, rows: int = 20,
    ) -> dict[str, Any]:
        """KOPIS에서 공연시설(공연장)을 이름·지역으로 찾는다. 결과의 venue_id를 kopis_venue_detail에 넣는다.

        - name: 시설명 일부(예 '예술의전당'), area: 시도 이름이나 코드(예 '부산', '26')
        - page, rows: 쪽 번호와 쪽당 개수(최대 100)
        """

        async def run() -> dict[str, Any]:
            if not ((name and name.strip()) or (area and str(area).strip())):
                raise ToolError("name이나 area 중 하나 이상을 넣어 주세요.")
            n = _clamp(rows, 1, kopis.MAX_ROWS)
            params = {
                "shprfnmfct": (name or "").strip() or None, "signgucode": resolve_area(area),
                "cpage": str(max(1, int(page))), "rows": str(n),
            }
            result = await get_ext_client("kopis").venues(params)
            items = [dict(numberize(r, kopis.NUMERIC_FIELDS), venue_id=r.get("mt10id")) for r in result]
            return {
                "count": len(items),
                "venues": items,
                "fields": _labels(items, kopis.FIELD_LABELS),
                "source": kopis_source("공연시설목록"),
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_venue_detail(venue_id: str) -> dict[str, Any]:
        """KOPIS 공연시설 상세(객석 수·주소·위치·편의/장애인 시설·공연장별 객석 수)를 가져온다.

        - venue_id: 공연시설ID(mt10id, 예 'FC001247')
        """

        async def run() -> dict[str, Any]:
            vid = (venue_id or "").strip().upper()
            if not (vid.startswith("FC") and vid[2:].isdigit()):
                raise ToolError("venue_id는 'FC'로 시작하는 공연시설ID입니다(예 'FC001247').")
            rows = await get_ext_client("kopis").venue_detail(vid)
            if not rows:
                raise ToolError(f"공연시설 {vid}의 정보가 없습니다.")
            venue = numberize(rows[0], kopis.NUMERIC_FIELDS)
            if isinstance(venue.get("mt13s"), list):  # 공연장별 객석 수('1,500')도 숫자로
                venue["mt13s"] = [
                    numberize(h, kopis.NUMERIC_FIELDS | {"disabledseatscale"}) if isinstance(h, dict) else h
                    for h in venue["mt13s"]
                ]
            return {
                "venue": venue,
                "fields": _labels(rows[:1], kopis.FIELD_LABELS),
                "source": kopis_source("공연시설상세"),
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_box_office(
        start_date: str | None = None,
        end_date: str | None = None,
        genre: str | None = None,
        area: str | None = None,
        seat_scale: str | None = None,
    ) -> dict[str, Any]:
        """KOPIS 예매상황판: 기간 동안 예매가 많은 공연 순위(최대 50위)를 가져온다.

        - start_date, end_date: 기간(최대 31일). 비우면 어제까지 7일
        - genre: 장르 코드나 이름, area: 시도 이름이나 코드
        - seat_scale: 좌석 규모 0(미상)|100(300석 미만)|300|500|1000|5000|10000(10000석 이상)
        순위만 주고 판매 수량은 주지 않는다. 수량은 kopis_stats를 쓴다.
        답할 때 source.citation과 source.required_note(집계 기준 안내)를 함께 밝힌다.
        """

        async def run() -> dict[str, Any]:
            y = kobis.yesterday()
            s, e = date_range(start_date, end_date, default_start=y - timedelta(days=6), default_end=y)
            if seat_scale is not None and str(seat_scale).strip() and str(seat_scale).strip() not in kopis.SEAT_SCALES:
                raise ToolError("seat_scale은 " + ", ".join(f"{k}({v})" for k, v in kopis.SEAT_SCALES.items()) + " 중 하나입니다.")
            params = {
                "stdate": ymd(s), "eddate": ymd(e), "catecode": resolve_genre(genre),
                "area": resolve_area(area), "srchseatscale": (str(seat_scale).strip() if seat_scale else None),
            }
            result = await get_ext_client("kopis").box_office(params)
            items = sorted(
                (dict(numberize(r, kopis.NUMERIC_FIELDS), performance_id=r.get("mt20id")) for r in result),
                key=lambda r: r.get("rnum") if isinstance(r.get("rnum"), int) else 10**6,
            )
            return {
                "period": f"{dotted(s)}~{dotted(e)}",
                "ranking": items,
                "fields": _labels(items, kopis.FIELD_LABELS),
                "source": kopis_source("예매상황판", s, e),
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def kopis_stats(
        by: str,
        basis: str = "performance",
        start_date: str | None = None,
        end_date: str | None = None,
        genre: str | None = None,
        title: str | None = None,
        venue: str | None = None,
        area: str | None = None,
        page: int = 1,
        rows: int = 50,
    ) -> dict[str, Any]:
        """KOPIS 공연·예매 통계(공연건수·상연횟수·티켓판매수·판매액·점유율)를 기간별로 가져온다.

        - basis: performance(공연통계, 상연일 기준, 기본) | booking(예매통계, 예매일 기준)
        - by (basis별로 쓸 수 있는 값):
          performance → year(연도별) | month(월별) | day(일별) | weekday(요일별, 최대 7일) | area(지역별) | genre(장르별)
                        | performance(공연별, title·genre로 거름) | venue(공연시설별, venue·area로 거름) | price(가격대별, genre)
          booking → year(연도별) | month(월별) | day(일별) | weekday(요일별) | genre(장르별, genre로 거름) | time(시간대별) | price(가격대별)
        - start_date, end_date: 기간(최대 31일). 비우면 어제까지 7일. year·month는 달 단위로 최대 24개월(예 '2025', '2026-03'. 비우면 최근 12개월)이고
          날짜별 값을 더하느라 한 달에 2초쯤 걸린다. 장르 같은 조건은 쓸 수 없고 공연건수는 내지 않는다(겹쳐 세어짐)
        - page, rows: 공연별·공연시설별일 때 쪽 번호와 쪽당 개수(최대 100).
          공연시설별(venue)은 rows가 시설 수라서, 결과 줄(공연장 단위)은 rows보다 많을 수 있다
        금액 단위는 원이다. 답할 때 source.citation, source.period, source.required_note를 함께 밝힌다.
        """

        async def run() -> dict[str, Any]:
            b, k = basis.strip().lower(), by.strip().lower()
            if k in ("month", "year") and (b, "day") in kopis.STATS_SERVICES:
                from .kopis_long import long_stats  # 그쪽이 이 파일의 함수를 쓴다

                return await long_stats(b, k, start_date, end_date, {"genre": genre, "title": title, "venue": venue, "area": area})
            if (b, k) not in kopis.STATS_SERVICES:
                ok = ", ".join(f"{x}/{y}" for x, y in kopis.STATS_SERVICES) + ", 두 basis 모두 month와 year"
                raise ToolError(f"basis/by 조합을 쓸 수 없습니다. 쓸 수 있는 조합: {ok}")
            path, ststype = kopis.STATS_SERVICES[(b, k)]
            max_days = 7 if (path == "prfstsTotal" and ststype == "dayWeek") else kopis.MAX_DAYS
            y = kobis.yesterday()
            s, e = date_range(start_date, end_date, default_start=y - timedelta(days=6), default_end=y,
                              max_days=max_days)
            params: dict[str, Any] = {"stdate": ymd(s), "eddate": ymd(e), "ststype": ststype}
            used: set[str] = set()
            genre_code = resolve_genre(genre)
            if path == "boxStatsCate":
                params["catecode"] = genre_code; used.add("genre")
            elif path in ("prfstsPrfBy", "prfstsPrice"):
                params["shcate"] = genre_code; used.add("genre")
            if path == "prfstsPrfBy":
                params["shprfnm"] = (title or "").strip() or None; used.add("title")
            if path == "prfstsPrfByFct":
                params["shprfnmfct"] = (venue or "").strip() or None
                params["sharea"] = resolve_area(area); used |= {"venue", "area"}
            if path in kopis.PAGED_STATS:
                params["cpage"] = str(max(1, int(page)))
                params["rows"] = str(_clamp(rows, 1, kopis.MAX_ROWS))
            result = await get_ext_client("kopis").stats(path, params)
            items = [numberize(r, kopis.NUMERIC_FIELDS) for r in result]
            given = {"genre": genre, "title": title, "venue": venue, "area": area}
            ignored = [n for n, v in given.items() if v and str(v).strip() and n not in used]
            out: dict[str, Any] = {
                "basis": "공연통계(상연일 기준)" if b == "performance" else "예매통계(예매일 기준)",
                "by": k,
                "period": f"{dotted(s)}~{dotted(e)}",
                "rows": items,
                "fields": _labels(items, kopis.FIELD_LABELS),
                "source": kopis_source(f"{'공연' if b == 'performance' else '예매'}통계({path})", s, e),
            }
            if ignored:
                out["note"] = f"이 통계에서는 {', '.join(ignored)} 조건을 쓰지 않아 무시했습니다."
            if not items:
                out["note"] = (out.get("note", "") + " 조건에 맞는 자료가 없습니다.").strip()
            return out

        return await _guard(run)
