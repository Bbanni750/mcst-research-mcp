"""공공데이터포털 JSON Open API 공통 부분(정책정보, 기업 재무, 대중교통).

- 응답 틀은 {"response"|"Response": {"header": …, "body": {"items": {"item": […]}, "totalCount": n}}} 이고, 국토교통부는 오류를 {"Error": {"code": "50"}} 로 준다.
- 실제 호출로 확인한 것(2026-12-25): 연달아 부르면 HTTP 429(초당 요청 제한)가 온다. 1초 남짓 쉬고 다시 부르면 풀린다.
"""

from __future__ import annotations

import html
import json
from typing import Any

import httpx2

from .extbase import ExternalApiError
from .tourstat import GATEWAY_ERRORS, TourStatClient

OK, EMPTY = {"0", "00", "0000", "200"}, {"3", "03", "50"}  # 정상, 자료 없음
RATE, RATE_TRIES, RATE_WAIT = "RATE", 12, 1.1


class JsonClient(TourStatClient):
    """하위 클래스가 PROVIDER, BASE_URL, NOT_APPLIED(활용신청 안내)를 정한다."""

    NOT_APPLIED = ""

    def __init__(self, api_key: str, **kw: Any) -> None:
        super().__init__(api_key, **{"timeout": 60.0, **kw})

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        return super()._error(code, self.NOT_APPLIED if code in ("20", "30") else message, operation)

    def _status_error(self, operation: str, resp: httpx2.Response) -> ExternalApiError | None:
        try:
            head = json.loads(resp.text)["OpenAPI_ServiceResponse"]["cmmMsgHeader"]
        except (ValueError, KeyError, TypeError):
            err = super()._status_error(operation, resp)
            return self._error(RATE, "기관 서버가 잠시 호출을 막고 있습니다(초당 요청 제한). 잠시 후 다시 시도해 주세요.", operation) if err is not None and err.code == "23" else err
        msg = str(head.get("errMsg") or "")
        if "PER_SECOND" in msg:
            return self._error(RATE, "기관 서버가 잠시 호출을 막고 있습니다(초당 요청 제한). 잠시 후 다시 시도해 주세요.", operation)
        return self._error(str(head.get("returnReasonCode") or "GATEWAY"), GATEWAY_ERRORS.get(msg) or f"공공데이터포털 오류: {msg}", operation)

    async def _fetch(self, path: str, params: dict[str, str], operation: str) -> httpx2.Response:
        for n in range(1, RATE_TRIES + 1):
            try:
                return await super()._fetch(path, params, operation)
            except ExternalApiError as e:
                if e.code not in (RATE, "HTTP_429") or n == RATE_TRIES:
                    raise
            await self._sleep(RATE_WAIT)
        raise AssertionError  # 도달하지 않음

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        if err := self._status_error(operation, resp):
            raise err
        try:
            data = json.loads(resp.text)
            if "Error" in data:
                code, msg, body = str(data["Error"].get("code")), data["Error"].get("message"), {}
            else:
                r = data.get("response") or data["Response"]
                code, msg, body = str(r["header"].get("resultCode")), r["header"].get("resultMsg"), r.get("body") or {}
        except (ValueError, KeyError, TypeError, AttributeError):
            raise self._error("FORMAT", "응답을 읽을 수 없습니다. 잠시 후 다시 시도해 주세요.", operation) from None
        if code in EMPTY:
            return {"items": [], "total": 0}
        if code not in OK:
            raise self._error(code, f"API 오류: {msg}", operation)
        items = body.get("items") or {}
        items = (items.get("item") or []) if isinstance(items, dict) else items
        items = items if isinstance(items, list) else [items]
        return {"items": [{k: html.unescape(v).strip() if isinstance(v, str) else v for k, v in x.items()} for x in items], "total": int(body.get("totalCount") or 0)}

    async def pages(self, path: str, params: dict[str, str], operation: str, max_pages: int, size: int = 1000) -> dict[str, Any]:
        """쪽을 넘기며 모두 받는다. truncated=True면 max_pages에서 멈춘 것"""
        items: list[dict[str, Any]] = []
        total = 0
        for p in range(1, max_pages + 1):
            got = await self._request(path, {**params, "pageNo": str(p), "numOfRows": str(size)}, operation)
            items, total = items + got["items"], got["total"]
            if len(items) >= total or not got["items"]:
                break
        return {"items": items, "total": total, "truncated": len(items) < total}


def drop_empty(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}
