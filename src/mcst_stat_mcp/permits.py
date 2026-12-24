"""행정안전부 지방행정 인허가 데이터(공공데이터포털, 195종) Open API 호출 담당.

명세: https://www.data.go.kr/data/15154966/openapi.do(공연장) 등 업종마다 한 화면 (2026-12-24 확인)
- 요청: https://apis.data.go.kr/1741000/{업종}/info?serviceKey=…&pageNo=1&numOfRows=100&returnType=json&cond[항목::연산]=값
  · 자료가 큰 18종은 주소가 {업종}_v2/info_v2(가축사육업은 _v3) 꼴이고, 시도 코드(OPN_ATMY_GRP_CD)를 꼭 넣어야 한다
  · 업종마다 따로 활용신청(자동승인, 개발계정 하루 500건). 키는 다른 공공데이터포털 API와 같다
- 실제 호출로 확인한 것(2026-12-24):
  · 한 쪽 최대 100줄. 건수만 필요하면 numOfRows=1로 부르고 totalCount를 쓴다
  · 시도 코드 뒤에 '_ALL'을 붙이면 그 시도 전체다. 16개 시도의 합이 전체 건수와 일치했다(공연장 2,847)
  · 광주와 전남은 '전남광주통합특별시'(6130000) 하나로 온다. 옛 코드(6290000, 6460000)는 0건이다
  · 시도 코드 없이 _v2 업종을 부르면 오류가 아니라 0건이 온다 → 시도마다 불러 더한다
  · 폐업일(CLSBIZ_YMD) 조건은 명세에 없고 결과도 믿을 수 없다 → 폐업 줄을 모두 읽어 센다
  · 도로명주소는 비어 있는 줄이 있다. 주소의 상세 번호는 '**'로 가려져 온다
- 이용허락범위 제한 없음.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

import httpx2

from .extbase import ExternalApiError, ExternalClient

BASE_URL = "https://apis.data.go.kr/1741000/"
SITE_URL = "https://www.data.go.kr/data/15154966/openapi.do"
PAGE_SIZE = 100
STATUS = {"01": "영업/정상", "02": "휴업", "03": "폐업", "04": "취소/말소/만료/정지/중지", "05": "제외/삭제/전출"}
STATUS_ALIASES = {"영업": "01", "영업중": "01", "정상": "01", "휴업": "02", "폐업": "03", "취소": "04", "말소": "04", "제외": "05", "전출": "05"}
REGIONS = {
    "서울": "6110000", "부산": "6260000", "대구": "6270000", "인천": "6280000", "전남광주": "6130000", "대전": "6300000", "울산": "6310000",
    "세종": "5690000", "경기": "6410000", "강원": "6530000", "충북": "6430000", "충남": "6440000", "전북": "6540000", "경북": "6470000",
    "경남": "6480000", "제주": "6500000",
}
REGION_ALIASES = {
    "광주": "전남광주", "전남": "전남광주", "광주광역시": "전남광주", "전라남도": "전남광주", "전남광주통합특별시": "전남광주",
    "충청북도": "충북", "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "경상북도": "경북", "경상남도": "경남",
}
GATEWAY = {
    "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR": "이 업종의 하루 호출 한도(개발계정 500건)를 넘었습니다. 내일 다시 시도해 주세요.",
    "DEADLINE_HAS_EXPIRED_ERROR": "활용 기간이 끝났습니다. 공공데이터포털에서 연장 신청해 주세요.",
    "NO_OPENAPI_SERVICE_ERROR": "이 업종의 API 주소가 바뀌었거나 없어졌습니다. 공공데이터포털에서 확인해 주세요.",
}
NOT_APPLIED = ("SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "SERVICE_ACCESS_DENIED_ERROR")


@lru_cache(maxsize=1)
def types() -> list[dict[str, str]]:
    return json.loads(resources.files("mcst_stat_mcp").joinpath("data/permit_types.json").read_text("utf-8"))


def apply_url(t: dict[str, str]) -> str:
    return f"https://www.data.go.kr/data/{t['id']}/openapi.do"


def _key(s: str) -> str:
    return "".join(ch for ch in str(s or "") if ch.isalnum())


NICKNAMES = {"PC방": "인터넷컴퓨터게임시설제공업", "피시방": "인터넷컴퓨터게임시설제공업", "노래방": "노래연습장업", "헬스장": "체력단련장업", "호텔": "관광숙박업",
             "박물관": "박물관 및 미술관", "미술관": "박물관 및 미술관", "영화관": "영화상영관", "기획사": "대중문화예술기획업", "카페": "휴게음식점", "태권도장": "체육도장업"}


def resolve_type(value: str) -> dict[str, str]:
    v = _key(NICKNAMES.get(str(value or "").strip().upper(), value))
    if not v:
        raise ValueError("업종 이름을 적어 주세요(예: 공연장, 관광숙박업). 목록은 permit_types에서 볼 수 있습니다.")
    exact = [t for t in types() if _key(t["name"]) in (v, v + "업")]
    if exact:
        return exact[0]
    near = [t for t in types() if v in _key(t["name"])]
    if len(near) == 1:
        return near[0]
    if near:
        raise ValueError(f"'{value}'에 맞는 업종이 여러 개입니다. 하나를 골라 주세요: " + ", ".join(t["name"] for t in near[:15]))
    raise ValueError(f"'{value}' 업종을 찾지 못했습니다. permit_types로 이름을 확인해 주세요.")


def resolve_region(value: str | None) -> str | None:
    """시도 이름 → 짧은 이름. 비우면 None(전국)."""
    v = "".join(str(value or "").split())
    if v in ("", "전국", "전체"):
        return None
    v = REGION_ALIASES.get(v, v)
    for name in REGIONS:
        if v == name or (len(v) > 2 and v.startswith(name)):
            return name
    raise ValueError(f"'{value}' 시도를 찾지 못했습니다. 시도 이름으로 적어 주세요: {', '.join(REGIONS)}")


def resolve_status(value: str | None) -> str | None:
    v = "".join(str(value or "").split())
    if v in ("", "전체"):
        return None
    if v in STATUS:
        return v
    if v in STATUS_ALIASES:
        return STATUS_ALIASES[v]
    for code, name in STATUS.items():
        if v == name:
            return code
    raise ValueError("status는 영업, 휴업, 폐업, 취소, 제외, 전체 중 하나여야 합니다.")


class PermitClient(ExternalClient):
    PROVIDER = "지방행정 인허가"
    BASE_URL = BASE_URL
    KEY_PARAM = "serviceKey"

    def __init__(self, api_key: str, **kw: Any) -> None:
        kw.setdefault("min_interval", 0.1)  # 시도·연도마다 건수를 세느라 한 번에 수십 번 부른다
        super().__init__(api_key, **kw)

    def _gateway(self, operation: str, data: Any) -> ExternalApiError | None:
        head = (data.get("OpenAPI_ServiceResponse") or {}).get("cmmMsgHeader") if isinstance(data, dict) else None
        if not isinstance(head, dict):
            return None
        msg, code = str(head.get("errMsg") or ""), str(head.get("returnReasonCode") or "GATEWAY")
        if msg in NOT_APPLIED:
            t = next((t for t in types() if t["name"] == operation), None)
            return self._error(code, f"이 인증키로는 '{operation}' 업종을 쓸 수 없습니다. 인허가 데이터는 업종마다 따로 활용신청해야 합니다(자동승인, 무료)"
                               f"{': ' + apply_url(t) if t else ''}. 키는 그대로 쓰며, 승인 직후에는 잠시 기다려야 할 수 있습니다.", operation)
        return self._error(code, GATEWAY.get(msg) or f"공공데이터포털 오류: {head.get('returnAuthMsg') or msg}", operation)

    def _status_error(self, operation: str, resp: httpx2.Response) -> ExternalApiError | None:
        try:
            return self._gateway(operation, resp.json())
        except ValueError:
            return None

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            raise self._error("FORMAT", "응답이 JSON 형식이 아닙니다. 잠시 후 다시 시도해 주세요.", operation) from None
        err = self._gateway(operation, data)
        if err:
            raise err
        r = data.get("response") if isinstance(data, dict) else None
        head, body = (r or {}).get("header") or {}, (r or {}).get("body") or {}
        if str(head.get("resultCode")) not in ("0", "00") or "totalCount" not in body:
            raise self._error(str(head.get("resultCode") or "FORMAT"), f"API 오류: {head.get('resultMsg') or '예상하지 못한 응답'}", operation)
        items = body.get("items")
        rows = items.get("item") if isinstance(items, dict) else []
        rows = [rows] if isinstance(rows, dict) else rows or []
        return {"items": rows, "total": int(body["totalCount"])}

    async def fetch(self, t: dict[str, str], conds: dict[str, str], page: int = 1, size: int = 1) -> dict[str, Any]:
        params = {"pageNo": str(page), "numOfRows": str(size), "returnType": "json", **{f"cond[{k}]": v for k, v in conds.items()}}
        return await self._request(f"{t['slug']}/{t['op']}", params, t["name"])

    async def count(self, t: dict[str, str], conds: dict[str, str] | None = None, region: str | None = None) -> int:
        conds = dict(conds or {})
        if region:
            return (await self.fetch(t, {**conds, **region_cond(region)}))["total"]
        if needs_region(t):  # 시도 없이 부르면 오류 없이 0건이 오는 업종
            return sum([(await self.fetch(t, {**conds, **region_cond(r)}))["total"] for r in REGIONS])
        return (await self.fetch(t, conds))["total"]

    async def verify_key(self) -> None:
        t = resolve_type("공연장")
        resp = await self._fetch(f"{t['slug']}/{t['op']}", {"pageNo": "1", "numOfRows": "1", "returnType": "json"}, t["name"])
        self._parse(t["name"], resp)


def region_cond(region: str) -> dict[str, str]:
    return {"OPN_ATMY_GRP_CD::EQ": REGIONS[region] + "_ALL"}


def needs_region(t: dict[str, str]) -> bool:
    return t["op"] != "info"
