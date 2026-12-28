"""공공데이터포털의 문화·관광·체육 자료 여러 개를 함께 부르는 담당(자료마다 활용신청이 따로다).

실제 호출로 확인한 것(2026-12-26):
- 관광공사(B551011): 명세에 없는 요청값이 섞이면 거절한다. 오류는 {"resultCode", "resultMsg"}만 오고, 처음 부를 때 DuplicateKeyException이 날 수 있어 한 번 더 부른다. 한 쪽 10,000줄까지 됨
  · 방문자수는 시도 또는 시군구 전체가 날짜마다 온다(지역으로 거를 수 없음). 2018-01-01부터, 한 달쯤 늦음
  · 수요 지표는 명세에 '선택'인 지표 코드를 빼면 오류 없이 0건이다. 2020년 1월분은 있고 2018년 1월분은 없음. 시군구코드 '0'이 시도 전체
- 총람(B553457): 줄이 body.data에 온다. instNm은 필수라고 적혀 있지만 비워도 된다. 시군구코드 5자리만 거른다(시도 두 자리는 0건)
- 체육기금(B551014): 연도 인자는 biz_yr. 2025년 '종합지원실적'과 '단체별 연간지원'의 지원액 합계가 같음
- 공항(B551178): 한 쪽 100줄까지(300줄은 HTTP_ERROR). 서비스 주소가 daily-expect-passenger이고 아직 지나지 않은 시간의 값도 있다
- 2026-07부터 광주 29·전남 46이 12로, 인천의 구가 바뀌었다(data/tour_regions.json)
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

import httpx2

from .extbase import ExternalApiError
from .gokr import JsonClient
from .transit import LONG

PORTAL = "https://www.data.go.kr/data/{}/openapi.do"
KTO = "B551011/"
EXTRA = {"B090041": {"_type": "json"}, "1360000": {"dataType": "JSON"}, "1741000": {"type": "json"}, "B552015": {"dataType": "json"}}  # JSON을 달라는 인자 이름이 기관마다 다르다
# 자료 이름: (포털 번호, 포털에 적힌 이름)
DATASETS = {
    "지역별 방문자 수": ("15101972", "한국관광공사_빅데이터_지역별 방문자수_GW"), "관광 수요 강도": ("15151868", "한국관광공사_지역별 관광 수요 강도"), "관광 자원 수요": ("15152138", "한국관광공사_지역별 관광 자원 수요"),
    "관광 다양성": ("15151365", "한국관광공사_지역별 관광 다양성"), "관광지 집중률 예측": ("15128555", "한국관광공사_관광지 집중률 방문자 추이 예측 정보"), "연관 관광지": ("15128560", "한국관광공사_관광지별 연관 관광지 정보"),
    "문화기반시설총람": ("15125097", "한국문화정보원_전국문화기반시설총람 정보 조회서비스"), "체육기금 지원": ("15107664", "서울올림픽기념국민체육진흥공단_국민체육진흥기금 지원 정보_GW"),
    "체육기금 실적": ("15107662", "서울올림픽기념국민체육진흥공단_국민체육진흥기금 종합지원실적지표 정보_GW"), "공휴일": ("15012690", "한국천문연구원_특일 정보"), "날씨": ("15059093", "기상청_지상(종관, ASOS) 일자료 조회서비스"),
    "주민등록 인구": ("15108072", "행정안전부_행정동별(통반단위) 성/연령별 주민등록 인구수"), "국민연금 사업장": ("3046071", "국민연금공단_국민연금 가입 사업장 내역"),
    "공항 탑승객": ("15167062", "한국공항공사_전국공항 시간대별 탑승승객 수 조회_GW"),
}


def load(name: str) -> Any:
    return json.loads(resources.files("mcst_stat_mcp").joinpath(f"data/{name}").read_text("utf-8"))


@lru_cache(maxsize=1)
def region_table() -> dict[str, Any]:
    return load("tour_regions.json")


@lru_cache(maxsize=1)
def facility_kinds() -> dict[str, Any]:
    return load("culture_facilities.json")


def page_url(dataset: str) -> str:
    return PORTAL.format(DATASETS[dataset][0])


def short(name: str) -> str:
    v = "".join(name.split())
    for long, s in LONG.items():
        v = v.replace(long, s)
    return v


def sido_codes(region: str) -> list[str]:
    """시도 이름 → 코드들. 2026년 7월에 합쳐진 광주·전남은 앞뒤 코드를 함께 준다."""
    v = short(region)
    names = {c: short(n) for c, n in region_table()["sido"].items()}
    if v.startswith("전남광주"):
        return ["12", "29", "46"]
    hit = [c for c, n in names.items() if c != "12" and v and (n.startswith(v) or v.startswith(n[:2]))]
    if len(hit) != 1:
        raise ValueError(f"'{region}' 시도를 찾지 못했습니다. 쓸 수 있는 이름: {', '.join(n for n in names.values())}")
    return hit + (["12"] if hit[0] in ("29", "46") else [])


def _belongs(code: str, name: str, codes: list[str]) -> bool:
    if code[:2] not in codes:
        return False
    if code[:2] == "12" and codes[0] in ("29", "46"):  # 합친 뒤의 코드에서 옛 광주와 옛 전남을 가른다
        return name.endswith("구") == (codes[0] == "29")
    return True


def districts(region: str) -> dict[str, str]:
    codes = sido_codes(region)
    return {c: d["name"] for c, d in region_table()["districts"].items() if _belongs(c, d["name"], codes)}


def find_districts(region: str, district: str) -> dict[str, str]:
    """이름이 맞는 시군구코드. '수원'이면 수원시 하나(있으면), '수원시 장안구'면 그 구. 해마다 코드가 바뀐 곳은 여러 개"""
    v, names = "".join(district.split()), districts(region)
    flat = {c: "".join(n.split()) for c, n in names.items()}
    hit = [c for c, n in flat.items() if n == v or n in (v + "시", v + "군", v + "구")] or [c for c, n in flat.items() if v and v in n]
    if not hit:
        raise ValueError(f"'{district}' 시군구를 찾지 못했습니다. 쓸 수 있는 이름: {', '.join(dict.fromkeys(names.values()))}")
    if len({flat[c] for c in hit}) > 1:
        raise ValueError(f"'{district}'에 맞는 곳이 여럿입니다. 하나를 골라 주세요: {', '.join(dict.fromkeys(names[c] for c in hit))}")
    return {c: names[c] for c in hit}


class OpenDataClient(JsonClient):
    """operation에는 DATASETS의 이름을 넣는다(활용신청 안내에 쓴다)."""

    PROVIDER = "공공데이터포털"
    BASE_URL = "https://apis.data.go.kr/"

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        if code in ("20", "30") and operation in DATASETS:
            message = f"이 인증키로는 이 자료를 쓸 수 없습니다. 공공데이터포털에서 '{DATASETS[operation][1]}'({page_url(operation)})를 활용신청해 주세요. 신청하면 바로 승인되고, 쓸 수 있게 되기까지 1시간쯤 걸릴 수 있습니다."
        return ExternalApiError(self.PROVIDER, code, message, operation)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            data = json.loads(resp.text)
        except ValueError:
            data = None
        if isinstance(data, dict) and "resultCode" in data:  # 관광공사의 오류
            msg = str(data.get("resultMsg") or "")
            code = "AGAIN" if "DuplicateKey" in msg else str(data["resultCode"])
            raise self._error(code, "기관 서버의 일시 오류입니다. 다시 시도해 주세요." if code == "AGAIN" else f"API 오류: {msg.splitlines()[0][:120] if msg else code}", operation)
        if isinstance(data, dict) and "head" in (data.get("Response") or {}):  # 행정안전부 인구: 틀이 head와 items뿐이다
            head, items = data["Response"]["head"], data["Response"].get("items") or {}
            code, rows = str(head.get("resultCode")), items.get("item") or [] if isinstance(items, dict) else []
            if head.get("resultMsg") == "NODATA_ERROR":
                return {"items": [], "total": 0}
            if code.strip("0"):
                raise self._error(code, f"API 오류: {head.get('resultMsg')}", operation)
            return {"items": rows if isinstance(rows, list) else [rows], "total": int(head.get("totalCount") or 0)}
        body = (data.get("response") or {}).get("body") if isinstance(data, dict) else None
        if isinstance(body, dict) and "data" in body and "items" not in body:
            rows = body["data"] or []
            return {"items": rows if isinstance(rows, list) else [rows], "total": int(body.get("totalCount") or 0)}
        return super()._parse(operation, resp)

    async def rows(self, dataset: str, path: str, params: dict[str, str], *, size: int, max_pages: int) -> dict[str, Any]:
        """{items, total, truncated}. 줄이 많아 원자료는 기억하지 않는다(도구가 계산한 결과만 기억한다)."""
        extra = {"MobileOS": "ETC", "MobileApp": "research", "_type": "json"} if path.startswith(KTO) else {"type": "json"} if path.startswith("B551178/") else {"resultType": "json"} if path.startswith("B551014/") else EXTRA.get(path.split("/")[0], {})
        items: list[dict[str, Any]] = []
        total = 0
        for p in range(1, max_pages + 1):
            q = {**params, **extra, "pageNo": str(p), "numOfRows": str(size)}
            for attempt in (1, 2, 3):
                try:
                    got = self._parse(dataset, await self._fetch(path, q, dataset))
                    break
                except ExternalApiError as e:
                    if e.code != "AGAIN" or attempt == 3:
                        raise
                    await self._sleep(1.0)
            items, total = items + got["items"], got["total"]
            if len(items) >= total or not got["items"]:
                break
        return {"items": items, "total": total, "truncated": len(items) < total}

    def remembered(self, key: str) -> Any | None:
        return self._cache.get(key)

    def remember(self, key: str, value: Any) -> Any:
        self._cache.set(key, value)
        return value

    async def verify_key(self) -> None:
        await self.rows("지역별 방문자 수", KTO + "DataLabService/metcoRegnVisitrDDList", {"startYmd": "20250101", "endYmd": "20250101"}, size=1, max_pages=1)
