"""문화셈터 통계표 Open API 호출 담당.

- 문화셈터가 공개한 Open API 경로(/portal/openapi/stats/)만 호출한다.
- 성공 여부는 HTTP 상태가 아니라 rspnsRslt.rspnsCd == "0" 으로 판단한다
  (API 오류도 HTTP 200으로 오기 때문, docs/api_notes.md 참고).
- 인증키(ctfcnVl)는 요청 직전에만 붙이고, 로그·오류 메시지·캐시에 남기지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx2

from .cache import ResponseCache, make_cache_key
from .config import Settings

logger = logging.getLogger(__name__)

# httpx 계열 라이브러리는 INFO 로그에 요청 URL 전체(=인증키 포함)를 남긴다. 꺼 둔다.
for _name in ("httpx2", "httpcore2", "httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

BASE_URL = "https://stat.mcst.go.kr/portal/openapi/stats/"
STATS_TYPE = "01"  # 주제별통계 (02 지표통계는 현재 빈 응답)
DEFAULT_TIMEOUT = 30.0
DEFAULT_MIN_INTERVAL = 0.5  # 실제 호출 사이 최소 간격(초)

ERROR_MESSAGES: dict[str, str] = {
    "1": "요청한 ID를 찾을 수 없거나 처리 중 오류가 발생했습니다(APPLICATION_ERROR). ID를 확인해 주세요.",
    "2": "문화셈터 데이터베이스 오류입니다(DB_ERROR). 잠시 후 다시 시도해 주세요.",
    "3": "해당 조건의 데이터가 없습니다(NODATA_ERROR).",
    "4": "문화셈터 서버 HTTP 오류입니다(HTTP_ERROR).",
    "5": "문화셈터 서버 응답 시간이 초과되었습니다(SERVICETIMEOUT_ERROR).",
    "10": "요청 값이 올바르지 않습니다(INVALID_REQUEST_PARAMETER_ERROR).",
    "11": "필수 요청 값이 빠졌습니다(NO_MANDATORY_REQUEST_PARAMETERS_ERROR).",
    "12": "해당 Open API 서비스가 없습니다(NO_OPENAPI_SERVICE_ERROR).",
    "13": "하위 분류가 있는 ID입니다(LOWER_CLASSIFICATION_EXISTENCE). 분류 목록에서 더 아래로 내려가 통계표 ID를 사용해 주세요.",
    "20": "서비스 접근이 거부되었습니다(SERVICE_ACCESS_DENIED_ERROR).",
    "21": "인증키가 잘못되었거나 사용이 중지되었습니다(TEMPORARILY_DISABLE_THE_SERVICEKEY_ERROR). MCST_API_KEY 값을 확인해 주세요. 발급 방법은 get_api_key_guide 도구로 볼 수 있습니다.",
    "99": "알 수 없는 오류입니다(UNKNOWN_ERROR).",
}


class McstApiError(Exception):
    """문화셈터 API 호출 실패. 메시지에 인증키나 키가 들어간 URL은 넣지 않는다."""

    def __init__(self, code: str, message: str, operation: str) -> None:
        super().__init__(f"[{operation}] {message} (코드 {code})")
        self.code = code
        self.message = message
        self.operation = operation


class McstClient:
    def __init__(
        self,
        settings: Settings,
        *,
        cache: ResponseCache | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api_key = settings.api_key
        self._cache = cache if cache is not None else ResponseCache(
            settings.cache_dir, settings.cache_ttl_seconds
        )
        self._http = httpx2.AsyncClient(
            base_url=BASE_URL,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "mcst-stat-mcp"},
        )
        self._min_interval = min_interval
        self._sleep = sleep
        self._monotonic = monotonic
        self._lock = asyncio.Lock()
        self._last_call: float | None = None

    async def __aenter__(self) -> McstClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ---- 공개 메서드: API 4개와 1:1 ----

    async def get_categories(self) -> list[dict[str, Any]]:
        """분야(대분류) 목록: getStatsLclsfList"""
        return await self._request("getStatsLclsfList", {"statsType": STATS_TYPE})

    async def get_classifications(self, clsf_id: str) -> list[dict[str, Any]]:
        """하위 분류 목록: getStatsClsfList (lwrClsfEn가 None이면 통계표)"""
        return await self._request(
            "getStatsClsfList", {"statsType": STATS_TYPE, "statsClsfNo": clsf_id}
        )

    async def get_table_list(self, clsf_id: str) -> list[dict[str, Any]]:
        """분류 바로 아래 항목 목록: getStatsList (통계표/분류 구분 정보 없음)"""
        return await self._request(
            "getStatsList", {"statsType": STATS_TYPE, "statsClsfNo": clsf_id}
        )

    async def get_table_data(self, table_ids: Sequence[str]) -> list[dict[str, Any]]:
        """통계표 수치: getStatsInfo (여러 ID는 쉼표로 묶어 한 번에 조회)"""
        ids = [t.strip() for t in table_ids if t and t.strip()]
        if not ids:
            raise ValueError("통계표 ID가 비어 있습니다.")
        return await self._request(
            "getStatsInfo", {"statsType": STATS_TYPE, "statsMngNo": ",".join(ids)}
        )

    async def verify_key(self) -> None:
        """캐시를 쓰지 않고 가장 가벼운 오퍼레이션(분야 목록)을 한 번 호출해 키를 확인한다.

        키가 잘못되었으면 McstApiError(코드 20·21 등)를 낸다. 캐시된 성공 응답이 있어도
        키가 바뀌었을 수 있으므로 여기서는 캐시를 보지 않는다.
        """
        operation = "getStatsLclsfList"
        payload = await self._fetch_json(operation, {"statsType": STATS_TYPE})
        result = payload.get("rspnsRslt") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise McstApiError("FORMAT", "예상하지 못한 응답 형식입니다.", operation)
        code = str(result.get("rspnsCd", "")).strip()
        if code != "0":
            msg = ERROR_MESSAGES.get(code) or f"API 오류: {result.get('rspnsMsg')}"
            raise McstApiError(code, msg, operation)

    # ---- 내부 ----

    async def _request(self, operation: str, params: dict[str, str]) -> list[dict[str, Any]]:
        key = make_cache_key(operation, params)
        cached = self._cache.get(key)
        if cached is not None:
            logger.debug("캐시 사용: %s %s", operation, params)
            return cached

        payload = await self._fetch_json(operation, params)

        result = payload.get("rspnsRslt") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise McstApiError("FORMAT", "예상하지 못한 응답 형식입니다.", operation)
        code = str(result.get("rspnsCd", "")).strip()
        if code != "0":
            msg = ERROR_MESSAGES.get(code) or f"API 오류: {result.get('rspnsMsg')}"
            raise McstApiError(code, msg, operation)
        rows = result.get("rspnsData") or []
        if not isinstance(rows, list):
            raise McstApiError("FORMAT", "예상하지 못한 응답 형식입니다(rspnsData).", operation)

        self._cache.set(key, rows)  # 성공 응답만 저장
        return rows

    async def _fetch_json(self, operation: str, params: dict[str, str]) -> Any:
        query = {**params, "ctfcnVl": self._api_key}
        attempts = 2  # 시간 초과·연결 오류·5xx일 때 1번만 다시 시도
        async with self._lock:
            for attempt in range(1, attempts + 1):
                await self._wait_interval()
                logger.info("API 호출: %s %s (시도 %d)", operation, params, attempt)
                try:
                    resp = await self._http.get(operation, params=query)
                except (httpx2.TimeoutException, httpx2.NetworkError) as e:
                    # 예외 문자열에는 키가 들어간 URL이 있을 수 있으므로 종류 이름만 쓴다.
                    if attempt < attempts:
                        logger.warning("%s: 네트워크 오류(%s), 다시 시도", operation, type(e).__name__)
                        continue
                    raise McstApiError(
                        "NETWORK",
                        f"문화셈터 서버에 연결하지 못했습니다({type(e).__name__}). 잠시 후 다시 시도해 주세요.",
                        operation,
                    ) from None
                except httpx2.HTTPError as e:
                    raise McstApiError(
                        "NETWORK", f"HTTP 요청 오류({type(e).__name__})", operation
                    ) from None

                if resp.status_code >= 500 and attempt < attempts:
                    logger.warning("%s: 서버 오류 HTTP %d, 다시 시도", operation, resp.status_code)
                    continue
                if resp.status_code != 200:
                    raise McstApiError(
                        f"HTTP_{resp.status_code}",
                        f"문화셈터 서버가 HTTP {resp.status_code}로 응답했습니다. 요청 값을 확인해 주세요.",
                        operation,
                    )
                try:
                    return resp.json()
                except ValueError:
                    raise McstApiError(
                        "FORMAT", "응답이 JSON 형식이 아닙니다.", operation
                    ) from None
        raise McstApiError("NETWORK", "요청에 실패했습니다.", operation)  # 도달하지 않음

    async def _wait_interval(self) -> None:
        now = self._monotonic()
        if self._last_call is not None:
            remaining = self._min_interval - (now - self._last_call)
            if remaining > 0:
                await self._sleep(remaining)
        self._last_call = self._monotonic()
