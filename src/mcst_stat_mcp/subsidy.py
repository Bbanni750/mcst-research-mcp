"""기획예산처 국고보조금 정보(공공데이터포털) Open API 호출 담당.

명세: https://www.data.go.kr/data/15097584/openapi.do, 기능 10개 목록은 data/subsidy_catalog.json
- 요청: https://apis.data.go.kr/1051000/MoefOpenAPI/{기능}?serviceKey=…&resultType=json&bsnsyear=2026
- 이용허락범위 제한 없음, 개발계정 하루 10,000건
- 실제 호출로 확인한 것(2026-12-24):
  · 예산 기능 3개(분야부문별·중앙부처별·비목별)는 달마다 쌓인 같은 줄이 겹쳐 있어 그대로 더하면 부풀려진다. 2017~2025년은 12번, 2026년은 10번이다.
    12로 나눈 2023년 합은 102.3조 원이다. 이 도구는 해마다 겹친 횟수를 비목별 자료에서 재서 나눈다(repeats).
  · 분야부문별 2024년 합은 중앙부처별보다 약 4.8조 원 적어, 예산은 중앙부처별·비목별만 쓴다.
  · 내역사업현황의 예산현액은 명세에 '천원'이라고 되어 있으나 실제 값은 원 단위다.
  · 부처·분야 이름은 정확히 같아야 걸리고, 보조사업명은 일부만 넣어도 걸린다. 목록 기능은 처음 부를 때 40초 넘게 걸리기도 한다.
"""

from __future__ import annotations

import html
import json
from collections import Counter
from functools import lru_cache
from importlib import resources
from typing import Any

import httpx2

from .extbase import ExternalApiError
from .tourstat import GATEWAY_ERRORS, TourStatClient

BASE_URL = "https://apis.data.go.kr/1051000/MoefOpenAPI/"
SITE_URL = "https://www.data.go.kr/data/15097584/openapi.do"
BY_MINISTRY, BY_ITEM = "T_OPD_PCMNOF_SBBGST", "T_OPD_PEXTM_SBBGST"
BUDGET = {"T_OPD_PRMSCT_SBBGST", BY_MINISTRY, BY_ITEM}
PAGE = 1000  # 더 크게 불러도 1,000줄까지만 온다
HIDDEN = {"CHARGER_NM", "CHARGER_EMAIL", "STDR_DE"}  # 담당자 개인 정보와 되풀이되는 기준일
NOT_APPLIED = f"이 인증키로는 국고보조금 정보를 쓸 수 없습니다. 공공데이터포털에서 '기획예산처_국고보조금 정보'를 활용신청했는지 확인해 주세요({SITE_URL}). 승인 직후에는 1시간쯤 걸릴 수 있습니다."


@lru_cache(maxsize=1)
def operations() -> list[dict[str, Any]]:
    return json.loads(resources.files("mcst_stat_mcp").joinpath("data/subsidy_catalog.json").read_text("utf-8"))["operations"]


def find(name: str) -> dict[str, Any] | None:
    s = "".join(str(name or "").split())
    return next((d for d in operations() if s in (d["id"], d["name"])), None)


def unfold(rows: list[dict[str, Any]]) -> Counter[tuple[tuple[str, Any], ...]]:
    """기준일만 다르거나 똑같은 줄 → 몇 번 들어 있는지"""
    return Counter(tuple(sorted((k, v) for k, v in r.items() if k != "STDR_DE")) for r in rows)


class SubsidyClient(TourStatClient):
    PROVIDER = "국고보조금"
    REFRESH_WAIT = 40.0  # 평소에도 느리다
    BASE_URL = BASE_URL

    def __init__(self, api_key: str, **kw: Any) -> None:
        super().__init__(api_key, **{"timeout": 90.0, **kw})

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        return super()._error(code, NOT_APPLIED if code in ("20", "30") else message, operation)

    def _status_error(self, operation: str, resp: httpx2.Response) -> ExternalApiError | None:
        try:
            head = json.loads(resp.text)["OpenAPI_ServiceResponse"]["cmmMsgHeader"]
        except (ValueError, KeyError, TypeError):
            return super()._status_error(operation, resp)
        msg = str(head.get("errMsg") or "")
        return self._error(str(head.get("returnReasonCode") or "GATEWAY"), GATEWAY_ERRORS.get(msg) or f"공공데이터포털 오류: {msg}", operation)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        if err := self._status_error(operation, resp):
            raise err
        try:
            r = json.loads(resp.text)["response"]
        except (ValueError, KeyError, TypeError):
            raise self._error("FORMAT", "응답을 읽을 수 없습니다. 잠시 후 다시 시도해 주세요.", operation) from None
        code = str(r["header"].get("resultCode"))
        if code == "03":
            return {"items": [], "total": 0}
        if code not in ("00", "0"):
            raise self._error(code, f"API 오류: {r['header'].get('resultMsg')}", operation)
        body = r.get("body") or {}
        items = body.get("items") or {}
        items = items.get("item") or [] if isinstance(items, dict) else items
        items = items if isinstance(items, list) else [items]
        return {"items": [{k: html.unescape(v).strip() if isinstance(v, str) else v for k, v in x.items()} for x in items], "total": int(body.get("totalCount") or 0)}

    async def fetch(self, op: str, params: dict[str, str], page: int, size: int) -> dict[str, Any]:
        return await self._request(op, {**params, "resultType": "json", "pageNo": str(page), "numOfRows": str(size)}, op)

    async def every(self, op: str, params: dict[str, str], size: int = PAGE, max_pages: int = 30) -> dict[str, Any]:
        return await self._whole(op, params, lambda: self._all_items(op, params, size, max_pages))

    async def _all_items(self, op: str, params: dict[str, str], size: int, max_pages: int) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        total = 0
        for p in range(1, max_pages + 1):
            got = await self.fetch(op, params, p, size)
            items, total = items + got["items"], got["total"]
            if len(items) >= total or not got["items"]:
                break
        return {"items": items, "total": total}

    async def repeats(self, year: int) -> int:
        """그 해 예산 자료에 같은 줄이 몇 번씩 들어 있는지. 줄이 적은 국회 자료에서 가장 흔한 횟수를 쓴다. 자료가 없으면 0"""
        got = await self.every(BY_ITEM, {"bsnsyear": str(year), "jrsd_nm": "국회"})
        c = Counter(unfold(got["items"]).values())
        return c.most_common(1)[0][0] if c else 0

    async def verify_key(self) -> None:
        self._parse("키 확인", await self._fetch(BY_MINISTRY, {"bsnsyear": "2025", "resultType": "json", "pageNo": "1", "numOfRows": "1"}, "키 확인"))
