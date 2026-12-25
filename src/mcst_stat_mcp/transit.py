"""국토교통부 교통카드 자료(공공데이터포털) Open API 호출 담당: 최빈교통이용경로, 대중교통 이용인원수.

명세: https://www.data.go.kr/data/15154303/openapi.do (경로), https://www.data.go.kr/data/15142080/openapi.do (이용인원) (2026-12-25 확인)
- 두 자료는 활용신청이 따로다. 이용허락범위 제한 없음
- 실제 호출로 확인한 것(2026-12-25):
  · 한 쪽 최대 1,000줄(5,000줄은 INVALID_PARAMETER). 명세에 없는 조건(시군구 등)을 넣어도 INVALID_PARAMETER
  · 자료는 2024년부터. 달별 자료는 두 달쯤 늦다(12월 25일에 10월분까지)
  · 경로는 출발지가 서울·인천·경기·부산·대구·광주·대전·울산·제주인 것만 있고, 출발시도코드는 무시된다(기능 이름이 출발지를 정함).
    광주는 전남과 합쳐진 2026-07부터 자료가 없다. 서울 종로구 출발(2026-10)에 부산은 1통행, 강릉은 없어 고속열차·고속버스 이동은 빠진 것으로 보인다
  · 이용인원은 정류장·노선·이용자마다 한 줄이라 시도 한 달이 3만~50만 줄이다. 시군구·읍면동 코드 순서로 놓여 있어, 쪽을 반씩 좁혀 필요한 시군구만 읽는다
  · 시군구를 모르는 줄은 시군구코드가 '시도+000'이다(광주 2026-06 이용의 약 1%)
  · 골라 읽은 합계가 전체를 읽은 합계와 같음을 확인했다(강릉시 2026-10-17 11,299, 광주 동구 2026-06 632,785)
  · 서울 종로구 2026-10은 이용인원 312만, 경로 자료의 출발 통행 1,436만으로 크게 다르다. 까닭은 모른다. 두 자료를 섞지 않는다
  · 2026-07부터 광주 29·전남 46이 전남광주통합특별시 12로, 인천 중구·동구·서구가 제물포구·영종구·서해구·검단구로 바뀌었다
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .emp import regions
from .extbase import to_number
from .gokr import JsonClient

BASE_URL = "https://apis.data.go.kr/1613000/"
ROUTE_URL = "https://www.data.go.kr/data/15154303/openapi.do"
COUNT_URL = "https://www.data.go.kr/data/15142080/openapi.do"
FIRST_YEAR = 2024
PAGE = 1000
MAX_PAGES = 40
MERGED = "202607"  # 전남광주통합특별시 출범

ORIGINS = {"서울": "Seoul", "인천": "Incheon", "경기": "Gyeonggi", "부산": "Busan", "대구": "Daegu", "광주": "Gwangju", "대전": "Daejeon", "울산": "Ulsan", "제주": "Jeju"}
CODES = {"서울": "11", "부산": "26", "대구": "27", "인천": "28", "광주": "29", "대전": "30", "울산": "31", "세종": "36", "경기": "41", "충북": "43", "충남": "44",
         "전남": "46", "경북": "47", "경남": "48", "제주": "50", "강원": "51", "전북": "52", "전남광주": "12"}
LONG = {"충청북": "충북", "충청남": "충남", "전라남": "전남", "전라북": "전북", "경상북": "경북", "경상남": "경남"}
OLD_DISTRICTS = {  # 합치기 전 광주·전남의 시군구코드(지금 코드표에는 12로 시작하는 새 코드만 있다)
    "29": {"동구": "29110", "서구": "29140", "남구": "29155", "북구": "29170", "광산구": "29200"},
    "46": {"목포시": "46110", "여수시": "46130", "순천시": "46150", "나주시": "46170", "광양시": "46230", "담양군": "46710", "곡성군": "46720", "구례군": "46730", "고흥군": "46770", "보성군": "46780", "화순군": "46790",
           "장흥군": "46800", "강진군": "46810", "해남군": "46820", "영암군": "46830", "무안군": "46840", "함평군": "46860", "영광군": "46870", "장성군": "46880", "완도군": "46890", "진도군": "46900", "신안군": "46910"},
}
MODES = {"B": "버스", "T": "도시철도"}


def sido(value: str) -> str:
    v = "".join(value.split())
    for long, short in LONG.items():
        v = v.replace(long, short)
    if v.startswith("전남광주"):
        return "전남광주"
    for name in CODES:
        if v.startswith(name):
            return name
    raise ValueError(f"'{value}' 시도를 찾지 못했습니다. 쓸 수 있는 이름: {', '.join(CODES)}")


def sido_code(name: str, period: str) -> str:
    """기간에 맞는 시도 코드. period는 '2026', '202610', '20261017'"""
    merged = period[:6] >= MERGED if len(period) >= 6 else period >= "2026"
    if name in ("광주", "전남") and merged:
        return "12"
    if name == "전남광주" and not merged:
        raise ValueError("전남광주통합특별시는 2026년 7월부터 있습니다. 그 전 기간은 '광주'나 '전남'으로 찾아 주세요.")
    return CODES[name]


def districts(code: str) -> dict[str, str]:
    """시군구코드 → 이름"""
    if code in OLD_DISTRICTS:
        return {c: n for n, c in OLD_DISTRICTS[code].items()}
    return {r["code"]: r["name"].split(" ", 1)[-1] for r in regions() if r["code"].startswith(code)}


def find_district(code: str, value: str) -> dict[str, str]:
    """이름이 맞는 시군구코드들. '수원'이면 수원시와 그 구를 모두, '중구'이면 중구만 고른다."""
    v, names = "".join(value.split()), districts(code)
    flat = {c: "".join(n.split()) for c, n in names.items()}
    hit = [c for c, n in flat.items() if n == v or n == v + "시" or n == v + "군" or n == v + "구"]
    if hit and flat[hit[0]].endswith("시"):
        hit = [c for c, n in flat.items() if n.startswith(flat[hit[0]])]
    hit = hit or [c for c, n in flat.items() if v in n]
    if not hit:
        raise ValueError(f"'{value}' 시군구를 찾지 못했습니다. 쓸 수 있는 이름: {', '.join(names.values())}")
    return {c: names[c] for c in hit}


class TransitClient(JsonClient):
    PROVIDER = "국토교통부 교통카드"
    BASE_URL = BASE_URL
    NOT_APPLIED = (f"이 인증키로는 교통카드 자료를 쓸 수 없습니다. 공공데이터포털에서 '국토교통부_최빈교통이용경로데이터'({ROUTE_URL})와 '국토교통부_대중교통 이용인원수'({COUNT_URL})를 "
                   "둘 다 활용신청했는지 확인해 주세요. 승인 직후에는 1시간쯤 걸릴 수 있습니다.")

    async def routes(self, origin: str, period: str) -> list[dict[str, Any]]:
        """period는 '2025'(연) 또는 '202610'(월)"""
        yearly = len(period) == 4
        path = f"MostFrequentTransportationRouteData/get{ORIGINS[origin]}MostFrequentTransportationRouteData{'Yearly' if yearly else 'Monthly'}"
        got = await self.pages(path, {"opr_yr" if yearly else "opr_ym": period, "dptre_ctpv_cd": CODES[origin], "dataType": "JSON"}, "최빈교통이용경로", 10)
        return [{"from_sido": r.get("dptre_ctpv_nm") or "표시 없음", "from": r.get("dptre_sgg_nm") or "", "to_sido": r.get("arvl_ctpv_nm") or "표시 없음", "to": r.get("arvl_sgg_nm") or "", "trips": to_number(r.get("od_trfvlm")) or 0,
                 "same": r.get("dptre_sgg_cd") == r.get("arvl_sgg_cd")} for r in got["items"]]

    async def passengers(self, code: str, period: str, wanted: dict[str, str]) -> dict[str, Any]:
        """시군구 몇 곳의 이용인원. 정렬된 자료에서 첫 쪽을 반씩 좁혀 찾고, 넘어갈 때까지 읽는다. 원자료 줄은 커서 더한 결과만 기억한다."""
        kind, name = {4: ("Annual", "opr_yr"), 6: ("Monthly", "opr_ym"), 8: ("Daily", "opr_ymd")}[len(period)]
        key = f"{self.PROVIDER}:{code}:{period}:{','.join(sorted(wanted))}"
        if (hit := self._cache.get(key)) is not None:
            return hit
        op = "대중교통 이용인원수"
        seen: dict[int, list[dict[str, Any]]] = {}
        total = 0

        async def page(n: int) -> list[dict[str, Any]]:
            nonlocal total
            if n not in seen:
                resp = await self._fetch(f"PublicTransportationPassengerCount/get{kind}PublicTransportationPassengerCount",
                                         {name: period, "ctpv_cd": code, "dataType": "JSON", "pageNo": str(n), "numOfRows": str(PAGE)}, op)
                got = self._parse(op, resp)
                seen[n], total = got["items"], got["total"] or total
            return seen[n]

        first, last = min(wanted), max(wanted)
        await page(1)
        lo, hi = 1, max(1, -(-total // PAGE))
        end = hi
        while lo < hi:  # 마지막 줄이 first 이상인 첫 쪽
            mid = (lo + hi) // 2
            rows = await page(mid)
            if rows and str(rows[-1]["sgg_cd"]) >= first:
                hi = mid
            else:
                lo = mid + 1
        sums: dict[tuple[str, str, str, str], int] = defaultdict(int)
        read, truncated, prev = 0, False, ""
        for n in range(lo, end + 1):
            rows = await page(n)
            for r in rows:
                c = str(r["sgg_cd"])
                if c < prev:
                    raise self._error("ORDER", "원자료의 순서가 달라져 필요한 지역만 골라 읽을 수 없습니다. 프로그램을 고쳐야 합니다.", op)
                prev = c
                if c in wanted:
                    sums[(c, r.get("emd_nm") or "읍면동 표시 없음", r.get("users_type_nm") or "표시 없음", MODES.get(r.get("trfc_mns_se_cd"), "표시 없음"))] += to_number(r.get("utztn_nope")) or 0
                    read += 1
            if not rows or prev > last:
                break
            if n - lo + 1 >= MAX_PAGES and n < end:
                truncated = True
                break
        out = {"cells": [(*k, v) for k, v in sums.items()], "rows_read": read, "total_rows": total, "truncated": truncated}
        self._cache.set(key, out)
        return out

    async def verify_key(self) -> None:
        q = {"dataType": "JSON", "pageNo": "1", "numOfRows": "1"}
        for path, extra in (("MostFrequentTransportationRouteData/getJejuMostFrequentTransportationRouteDataYearly", {"opr_yr": "2025", "dptre_ctpv_cd": "50"}),
                            ("PublicTransportationPassengerCount/getAnnualPublicTransportationPassengerCount", {"opr_yr": "2025", "ctpv_cd": "36"})):
            self._parse("키 확인", await self._fetch(path, {**q, **extra}, "키 확인"))
