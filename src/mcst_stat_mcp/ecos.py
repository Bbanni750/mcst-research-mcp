"""한국은행 경제통계시스템(ECOS) Open API. 지식서비스 무역통계(series)와 모든 통계표(items, data)를 부른다.

명세: https://ecos.bok.or.kr/api/#/DevGuide/StatisticalCodeSearch (2026-12-26 실제 호출로 확인)
- 요청: https://ecos.bok.or.kr/api/StatisticSearch/{인증키}/json/kr/{시작 줄}/{끝 줄}/{통계표}/{주기 A·S·Q}/{시작}/{끝}/{수지·수출·수입}/{항목}
  · 인증키가 주소 안에 들어간다. 그래서 주소를 기록이나 오류 문구에 남기지 않는다. 항목을 비우면 모든 항목이 온다.
- 응답: {"StatisticSearch": {"list_total_count": n, "row": [{"TIME", "ITEM_CODE1", "ITEM_NAME1", "ITEM_CODE2", "ITEM_NAME2", "DATA_VALUE", "UNIT_NAME"}]}}
  · 오류와 '자료 없음'은 {"RESULT": {"CODE": "INFO-200", "MESSAGE": …}}
- 나라와 산업을 함께 나눈 표는 공개되어 있지 않다(지역별 표는 지식서비스 전체 금액뿐이다).
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any
from urllib.parse import quote

import httpx2

from .extbase import ExternalApiError, ExternalClient, to_number

SITE_URL = "https://ecos.bok.or.kr/"
KEY_URL = "https://ecos.bok.or.kr/api/#/AuthKeyApply"
FLOWS = {"수지": "AA0100", "수출": "AA0200", "수입": "AA0300"}
TABLES = {
    "콘텐츠산업": ("304Y106", "콘텐츠 산업 특수분류(콘텐츠산업별)"),
    "유형": ("304Y101", "지식서비스 무역통계(유형별)"),
    "저작권": ("304Y107", "지식재산권 무역수지(유형별)"),
    "지역": ("304Y104", "지식서비스 무역통계(지역별)"),
}
FIRST_YEAR = 2010
CONTENT = tuple(f"ISF01{i:02d}" for i in range(13))  # 콘텐츠산업 합계와 12개 산업
MESSAGES = {
    "INFO-100": "한국은행 인증키가 유효하지 않습니다. ECOS_API_KEY를 확인해 주세요.",
    "ERROR-602": "한국은행이 정한 호출 한도를 넘었습니다. 잠시 후 다시 시도해 주세요.",
}


MAX_ROWS = 10000  # 한 번 조회에서 읽는 가장 많은 줄


@lru_cache(maxsize=1)
def catalog() -> dict[str, Any]:
    return json.loads(resources.files("mcst_stat_mcp").joinpath("data/ecos_catalog.json").read_text("utf-8"))


def find(table: str) -> dict[str, Any] | None:
    k = str(table or "").strip().upper()
    return next((t for t in catalog()["tables"] if t["id"] == k), None)


def number(v: Any) -> int | float | None:
    n = to_number(v)
    return n if isinstance(n, (int, float)) else None


class EcosClient(ExternalClient):
    PROVIDER = "한국은행 ECOS"
    BASE_URL = "https://ecos.bok.or.kr/api/"
    PAGE = 1000
    TIMEOUT = 90.0  # 기업경영분석(503Y001 등)은 몇 줄만 받아도 응답에 30~50초가 걸린다(2026-12-26 확인)
    DATA_BUDGET = 60.0  # 수치를 여러 쪽 받을 때 이 시간이 지나면 더 받지 않는다

    def __init__(self, api_key: str, **options: Any) -> None:
        options.setdefault("timeout", self.TIMEOUT)
        super().__init__(api_key, **options)

    async def _fetch(self, path: str, params: dict[str, str], operation: str) -> httpx2.Response:
        # 인증키는 부르기 직전에만 주소에 넣는다(캐시 이름과 기록에는 {key} 그대로 남는다)
        return await super()._fetch(path.replace("{key}", self._api_key), params, operation)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            data = json.loads(resp.text)
            if "RESULT" in data:
                code = str(data["RESULT"].get("CODE"))
                if code == "INFO-200":
                    return {"rows": [], "total": 0}
                raise self._error(code, MESSAGES.get(code) or "한국은행이 요청을 받지 않았습니다. 기간과 항목을 확인해 주세요.", operation)
            d = data.get("StatisticSearch") or data["StatisticItemList"]
            return {"rows": d["row"], "total": int(d["list_total_count"])}
        except ExternalApiError:
            raise
        except (ValueError, KeyError, TypeError, AttributeError):
            raise self._error("FORMAT", "한국은행의 응답을 읽을 수 없습니다. 잠시 후 다시 시도해 주세요.", operation) from None

    async def series(self, table: str, cycle: str, start: str, end: str, flow: str, item: str = "") -> list[dict[str, Any]]:
        """[{code, name, period, value, unit}]. value가 숫자가 아니면 None"""
        rows: list[dict[str, Any]] = []
        while True:
            a = len(rows) + 1
            got = await self._request(f"StatisticSearch/{{key}}/json/kr/{a}/{a + self.PAGE - 1}/{table}/{cycle}/{start}/{end}/{flow}" + (f"/{item}" if item else ""), {}, table)
            rows += got["rows"]
            if len(rows) >= got["total"] or not got["rows"]:
                break
        if len(rows) != got["total"]:
            raise self._error("COUNT", "한국은행 자료를 끝까지 받지 못했습니다. 다시 시도해 주세요.", table)
        num = lambda v: v if isinstance(v, (int, float)) else None  # noqa: E731
        return [{"code": r["ITEM_CODE2"], "name": r["ITEM_NAME2"].strip(), "period": r["TIME"], "value": num(to_number(r["DATA_VALUE"])), "unit": r["UNIT_NAME"]} for r in rows]

    async def _all(self, head: str, tail: str, operation: str, most: int, budget: float | None = None) -> dict[str, Any]:
        """여러 쪽을 이어 받는다. budget(초)을 넘기면 받은 데까지만 돌려준다"""
        rows: list[dict[str, Any]] = []
        began = self._monotonic()
        while True:
            a = len(rows) + 1
            got = await self._request(f"{head}/{{key}}/json/kr/{a}/{a + self.PAGE - 1}/{tail}", {}, operation)
            rows += got["rows"]
            if len(rows) >= min(got["total"], most) or not got["rows"] or (budget is not None and self._monotonic() - began > budget):
                return {"rows": rows, "total": got["total"]}

    async def items(self, table: str) -> list[dict[str, Any]]:
        """통계표의 항목 목록. 끝까지 받지 못하면 오류"""
        got = await self._all("StatisticItemList", table, table, 100_000)
        if len(got["rows"]) != got["total"]:
            raise self._error("COUNT", "한국은행 항목 목록을 끝까지 받지 못했습니다. 다시 시도해 주세요.", table)
        return got["rows"]

    async def data(self, table: str, cycle: str, start: str, end: str, path: list[str]) -> dict[str, Any]:
        """수치 {rows, total}. path는 나눔 기준 순서의 항목 코드('?'는 모두)이고 많으면 MAX_ROWS까지만, 느리면 DATA_BUDGET까지만 읽는다."""
        tail = "/".join([table, cycle, start, end, *("?" if p == "?" else quote(p, safe="") for p in path)])
        return await self._all("StatisticSearch", tail.replace("?", "%3F"), table, MAX_ROWS, self.DATA_BUDGET)

    async def verify_key(self) -> None:
        self._parse("키 확인", await self._fetch("StatisticSearch/{key}/json/kr/1/1/304Y106/A/2024/2024/AA0200/ISF0100", {}, "키 확인"))
