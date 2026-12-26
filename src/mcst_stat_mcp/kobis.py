"""KOBIS(영화관입장권통합전산망, 영화진흥위원회) Open API 호출 담당.

명세: https://www.kobis.or.kr/kobisopenapi/homepg/apiservice/searchServiceInfo.do (2026-12-16 사이트에서 확인)
- 요청: https://www.kobis.or.kr/kobisopenapi/webservice/rest/{분류}/{서비스}.json?key={키}&...
- 응답: JSON. 예 {"boxOfficeResult": {"boxofficeType", "showRange", "dailyBoxOfficeList": [...]}}
- 오류도 HTTP 200: {"faultInfo": {"message": "유효하지않은 키값입니다.", "errorCode": "320010"}}
- 이용약관: 결과를 다른 정보와 섞지 않고 따로 보여 주며 출처를 밝힌다(제3조 5항),
  결과를 복사·저장하지 않고 실시간으로 쓴다(제6조 2항) → 캐시는 메모리에만 짧게 둔다(extbase).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx2

from .extbase import ExternalClient

BASE_URL = "https://www.kobis.or.kr/kobisopenapi/webservice/rest/"
SITE_URL = "https://www.kobis.or.kr"
MAX_BOX_OFFICE_ROWS = 10

# 공통코드 조회(searchCodeList)의 상위 코드
CODE_GROUPS = {
    "0105000000": "상영 지역(박스오피스 wideAreaCd)",
    "2204": "국적(영화목록 repNationCd)",
    "2201": "영화유형(영화목록 movieTypeCd)",
}

FIELD_LABELS = {
    "boxofficeType": "박스오피스 종류", "showRange": "조회 기간", "yearWeekTime": "연도·주차(YYYYIW)",
    "rnum": "순번", "rank": "순위", "rankInten": "전일(전주) 대비 순위 증감", "rankOldAndNew": "신규 진입(NEW)/기존(OLD)",
    "movieCd": "영화코드", "movieNm": "영화명", "openDt": "개봉일", "salesAmt": "매출액(원)",
    "salesShare": "매출 비율(%)", "salesInten": "매출액 증감", "salesChange": "매출액 증감률(%)",
    "salesAcc": "누적 매출액(원)", "audiCnt": "관객수", "audiInten": "관객수 증감", "audiChange": "관객수 증감률(%)",
    "audiAcc": "누적 관객수", "scrnCnt": "스크린수", "showCnt": "상영횟수",
}
NUMERIC_FIELDS = {
    "rnum", "rank", "rankInten", "salesAmt", "salesShare", "salesInten", "salesChange", "salesAcc",
    "audiCnt", "audiInten", "audiChange", "audiAcc", "scrnCnt", "showCnt",
}

ERROR_HINTS = {
    # 2026-12-16 키 없이 호출해 확인한 코드. 다른 코드는 응답의 message를 그대로 전한다.
    "320010": "KOBIS 인증키가 올바르지 않습니다. KOBIS_API_KEY를 확인해 주세요.",
}


class KobisClient(ExternalClient):
    PROVIDER = "KOBIS"
    BASE_URL = BASE_URL
    KEY_PARAM = "key"

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            payload = resp.json()
        except ValueError:
            raise self._error("FORMAT", "응답이 JSON 형식이 아닙니다.", operation) from None
        if not isinstance(payload, dict):
            raise self._error("FORMAT", "예상하지 못한 응답 형식입니다.", operation)
        fault = payload.get("faultInfo")
        if isinstance(fault, dict):
            code = str(fault.get("errorCode", "")).strip() or "FAULT"
            msg = ERROR_HINTS.get(code) or f"API 오류: {fault.get('message')}"
            raise self._error(code, msg, operation)
        # 대부분 'xxxResult' 하나에 담겨 온다(공통코드처럼 바로 {'codes': [...]}로 오는 것도 있다)
        for key, value in payload.items():
            if key.endswith("Result") and isinstance(value, dict):
                return value
        return payload

    # ---- 공개 메서드 ----

    async def daily_box_office(self, params: dict[str, str]) -> dict[str, Any]:
        return await self._request("boxoffice/searchDailyBoxOfficeList.json", params, "일별 박스오피스")

    async def weekly_box_office(self, params: dict[str, str]) -> dict[str, Any]:
        return await self._request("boxoffice/searchWeeklyBoxOfficeList.json", params, "주간/주말 박스오피스")

    async def movies(self, params: dict[str, str]) -> dict[str, Any]:
        return await self._request("movie/searchMovieList.json", params, "영화목록")

    async def people(self, params: dict[str, str]) -> dict[str, Any]:
        return await self._request("people/searchPeopleList.json", params, "영화인목록")

    async def companies(self, params: dict[str, str]) -> dict[str, Any]:
        return await self._request("company/searchCompanyList.json", params, "영화사목록")

    async def movie_info(self, movie_cd: str) -> dict[str, Any]:
        return await self._request("movie/searchMovieInfo.json", {"movieCd": movie_cd}, "영화 상세정보")

    async def codes(self, com_code: str) -> dict[str, Any]:
        return await self._request("code/searchCodeList.json", {"comCode": com_code}, "공통코드")

    async def verify_key(self) -> None:
        """가벼운 호출(국적 코드 목록, 캐시 안 씀)로 키가 통하는지 본다."""
        resp = await self._fetch("code/searchCodeList.json", {"comCode": "2204"}, "키 확인")
        self._parse("키 확인", resp)


def yesterday() -> date:
    return date.fromordinal(date.today().toordinal() - 1)
