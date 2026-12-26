"""KOPIS(공연예술통합전산망, 예술경영지원센터) Open API 호출 담당.

명세: https://www.kopis.or.kr/por/cs/openapi/openApiList.do (2026-12-16 사이트에서 확인)
- 요청: https://kopis.or.kr/openApi/restful/{서비스}?service={키}&...  (문서는 http, https도 동작 확인)
- 응답: XML. 목록은 <dbs><db>…</db></dbs>, 예매상황판은 <boxofs><boxof>…, 통계는 서비스마다 감싸는 이름이 다르다
  → 뿌리 요소의 자식 하나하나를 한 줄로 읽는다.
- 오류도 HTTP 200: <dbs><db><returncode>02</returncode><errmsg>SERVICE KEY IS NOT REGISTERED ERROR</errmsg>…
- 목록·통계는 최대 31일, 한 번에 최대 100건(요일별 공연통계는 7일).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from typing import Any

import httpx2

from .extbase import ExternalClient

BASE_URL = "https://kopis.or.kr/openApi/restful/"
SITE_URL = "https://www.kopis.or.kr"
MAX_DAYS = 31
MAX_ROWS = 100

ERROR_MESSAGES = {
    "01": "요청 값이 올바르지 않습니다(INVALID REQUEST PARAMETER ERROR).",
    "02": "KOPIS 인증키가 등록되어 있지 않거나 승인이 취소되었습니다(SERVICE KEY IS NOT REGISTERED). "
          "KOPIS 키는 발급 후 1년이 지나거나 3개월 이상 쓰지 않으면 취소됩니다. KOPIS_API_KEY를 확인해 주세요.",
    "03": "KOPIS 데이터베이스 오류입니다(DB_ERROR). 잠시 후 다시 시도해 주세요.",
    "04": "해당 조건의 자료가 없습니다(NODATA).",
    "05": "조회 기간은 최대 31일까지입니다.",
    "06": "한 번에 최대 100건까지 조회할 수 있습니다.",
}

# 장르 코드(공연목록 shcate, 예매상황판 catecode). 2026-12-25 실제 응답의 장르명(genrenm·cate)과 맞춰 확인함.
GENRES = {
    "AAAA": "연극",
    "GGGA": "뮤지컬",
    "CCCA": "서양음악(클래식)",
    "CCCC": "한국음악(국악)",
    "CCCD": "대중음악",
    "BBBC": "무용(서양/한국무용)",
    "BBBE": "대중무용",
    "EEEA": "복합",
    "EEEB": "서커스/마술",
}
GENRE_ALIASES = {
    "연극": "AAAA", "뮤지컬": "GGGA", "클래식": "CCCA", "서양음악": "CCCA", "오페라": "CCCA",
    "국악": "CCCC", "한국음악": "CCCC", "대중음악": "CCCD", "콘서트": "CCCD", "무용": "BBBC",
    "한국무용": "BBBC", "서양무용": "BBBC", "대중무용": "BBBE", "서커스": "EEEB", "마술": "EEEB", "복합": "EEEA",
}
# 지역(시도) 코드. 2026-12 KOPIS 화면 기준(전남·광주 통합 12 등 행정구역 개편이 반영되어 있음).
AREAS = {
    "11": "서울", "12": "전남광주통합특별시", "26": "부산", "27": "대구", "28": "인천", "30": "대전",
    "31": "울산", "36": "세종", "41": "경기", "43": "충북", "44": "충남", "47": "경북", "48": "경남",
    "50": "제주", "51": "강원", "52": "전북",
}
PERFORMANCE_STATES = {"01": "공연예정", "02": "공연중", "03": "공연완료"}
SEAT_SCALES = {
    "0": "미상", "100": "1~300석 미만", "300": "300~500석 미만", "500": "500~1000석 미만",
    "1000": "1000~5000석 미만", "5000": "5000~10000석 미만", "10000": "10000석 이상",
}

# 출력 필드 설명(사이트 명세의 '출력결과 필드')
FIELD_LABELS = {
    "mt20id": "공연ID", "prfnm": "공연명", "prfpdfrom": "공연시작일", "prfpdto": "공연종료일",
    "fcltynm": "공연시설명", "poster": "포스터 이미지", "area": "지역", "genrenm": "장르", "openrun": "오픈런",
    "prfstate": "공연상태", "mt10id": "공연시설ID", "mt13id": "공연장ID", "prfcast": "출연진", "prfcrew": "제작진",
    "prfruntime": "런타임", "prfage": "관람 연령", "entrpsnm": "기획제작사", "pcseguidance": "티켓가격",
    "dtguidance": "공연시간", "sty": "줄거리", "mt13cnt": "공연장 수", "fcltychartr": "시설특성",
    "sidonm": "시도", "gugunnm": "구군", "opende": "개관연도", "seatscale": "객석 수", "adres": "주소",
    "rnum": "순위", "prfpd": "공연기간", "cate": "장르", "catenm": "장르", "prfplcnm": "공연장",
    "seatcnt": "좌석수", "prfdt": "날짜", "prfcnt": "공연건수", "prfprocnt": "개막편수",
    "prfdtcnt": "상연횟수", "ntssnmrssm": "예매수", "cancelnmrssm": "취소수", "totnmrssm": "총 티켓판매수",
    "ntssamountsm": "총 티켓판매액(원)", "ntssnmrs": "판매수", "cancelnmrs": "취소수", "nmrs": "티켓판매수(예매수)",
    "nmrcancl": "취소수", "totnmrs": "총 티켓판매수", "amount": "티켓판매액(원)", "fcltycnt": "공연시설 수",
    "prfplccnt": "공연장 수", "nmrsshr": "관객점유율(%)", "amountshr": "티켓판매액 점유율(%)",
    "timename": "시간대", "price": "가격대", "pertotnmrssm": "총 티켓판매수 장르별 비중(%)",
    "amountsmratio": "예매액 비중(%)", "prfnmfct": "공연시설명", "prfnmplc": "공연장명",
}
NUMERIC_FIELDS = {
    "rnum", "seatcnt", "mt13cnt", "seatscale", "prfcnt", "prfprocnt", "prfdtcnt", "ntssnmrssm", "cancelnmrssm",
    "totnmrssm", "ntssamountsm", "ntssnmrs", "cancelnmrs", "nmrs", "nmrcancl", "totnmrs", "amount", "fcltycnt",
    "prfplccnt", "nmrsshr", "amountshr", "pertotnmrssm", "amountsmratio",
}

# 통계 서비스: (분류, 기준) → (경로, ststype)
# 예매통계(booking) = 예매 시점 기준, 공연통계(performance) = 공연(상연) 시점 기준
STATS_SERVICES: dict[tuple[str, str], tuple[str, str | None]] = {
    ("booking", "day"): ("boxStats", "day"),
    ("booking", "weekday"): ("boxStats", "dayWeek"),
    ("booking", "genre"): ("boxStatsCate", None),
    ("booking", "time"): ("boxStatsTime", None),
    ("booking", "price"): ("boxStatsPrice", None),
    ("performance", "day"): ("prfstsTotal", "day"),
    ("performance", "weekday"): ("prfstsTotal", "dayWeek"),
    ("performance", "area"): ("prfstsArea", None),
    ("performance", "genre"): ("prfstsCate", None),
    ("performance", "performance"): ("prfstsPrfBy", None),
    ("performance", "venue"): ("prfstsPrfByFct", None),
    ("performance", "price"): ("prfstsPrice", None),
}
PAGED_STATS = {"prfstsPrfBy", "prfstsPrfByFct"}


def _element_to_value(el: ET.Element) -> Any:
    children = list(el)
    if not children:
        return (el.text or "").strip()
    # <styurls><styurl>…</styurl></styurls>, <mt13s><mt13>…</mt13></mt13s> 처럼 묶음이면 목록(하나뿐이어도)
    tags = {c.tag for c in children}
    if len(tags) == 1 and (len(children) > 1 or el.tag == f"{children[0].tag}s"):
        return [_element_to_value(c) for c in children]
    return {c.tag: _element_to_value(c) for c in children}


def parse_xml_rows(text: str) -> list[dict[str, Any]]:
    """뿌리 요소의 자식 하나하나를 dict로 바꾼다. 비어 있으면 []."""
    root = ET.fromstring(text)
    rows: list[dict[str, Any]] = []
    for rec in root:
        value = _element_to_value(rec)
        if isinstance(value, dict):
            rows.append(value)
        elif isinstance(value, list):
            rows.extend(v for v in value if isinstance(v, dict))
    return rows


class KopisClient(ExternalClient):
    PROVIDER = "KOPIS"
    BASE_URL = BASE_URL
    KEY_PARAM = "service"

    def _parse(self, operation: str, resp: httpx2.Response) -> list[dict[str, Any]]:
        text = resp.text.strip()
        if not text:
            return []
        try:
            rows = parse_xml_rows(text)
        except ET.ParseError:
            raise self._error("FORMAT", "응답이 XML 형식이 아닙니다.", operation) from None
        for row in rows[:1]:
            code = str(row.get("returncode", "")).strip()
            if code and code != "00":
                if code == "04":
                    return []
                msg = ERROR_MESSAGES.get(code) or f"API 오류: {row.get('errmsg')}"
                raise self._error(code, msg, operation)
        return [r for r in rows if "returncode" not in r]

    # ---- 공개 메서드 ----

    async def performances(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return await self._request("pblprfr", params, "공연목록")

    async def festivals(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return await self._request("prffest", params, "축제목록")

    async def performance_detail(self, mt20id: str) -> list[dict[str, Any]]:
        return await self._request(f"pblprfr/{mt20id}", {}, "공연상세")

    async def venues(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return await self._request("prfplc", params, "공연시설목록")

    async def venue_detail(self, mt10id: str) -> list[dict[str, Any]]:
        return await self._request(f"prfplc/{mt10id}", {}, "공연시설상세")

    async def box_office(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return await self._request("boxoffice", params, "예매상황판")

    async def stats(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        return await self._request(path, params, path)

    async def verify_key(self) -> None:
        """가벼운 호출(오늘 하루 예매통계, 캐시 안 씀)로 키가 통하는지 본다. 자료 없음(04)은 통과로 친다."""
        day = date.today().strftime("%Y%m%d")
        resp = await self._fetch("boxStats", {"ststype": "day", "stdate": day, "eddate": day}, "키 확인")
        self._parse("키 확인", resp)
