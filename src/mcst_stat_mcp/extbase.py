"""KOPIS·KOBIS Open API 호출의 공통 부분: 호출 간격, 1회 재시도, 메모리 캐시, 키 숨기기.

- 키는 요청 직전에만 붙이고, 로그·오류 메시지·캐시 키에 넣지 않는다.
- 캐시는 **메모리에만** 짧게(기본 1시간) 둔다. KOBIS 이용약관이 조회 결과를 복사·저장하지 말고
  실시간으로 쓰라고 하므로(제6조 2항) 문화셈터 도구처럼 디스크에 7일 동안 두지 않는다.
  KOPIS도 예매 집계가 매일 바뀌므로 같은 방식으로 둔다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx2

from .cache import make_cache_key

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30.0
DEFAULT_MIN_INTERVAL = 0.3
DEFAULT_MEMORY_TTL = 3600.0


class ExternalApiError(Exception):
    """KOPIS·KOBIS 호출 실패. 메시지에 키나 키가 든 URL은 넣지 않는다."""

    def __init__(self, provider: str, code: str, message: str, operation: str) -> None:
        super().__init__(f"[{provider} {operation}] {message} (코드 {code})")
        self.provider = provider
        self.code = code
        self.message = message
        self.operation = operation


class MemoryCache:
    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic, max_entries: int = 500) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        hit = self._data.get(key)
        if hit is None:
            return None
        if self._clock() - hit[0] >= self.ttl_seconds:
            del self._data[key]
            return None
        return hit[1]

    def set(self, key: str, value: Any) -> None:
        if len(self._data) > self.max_entries:  # 오래 켜 둔 서버에서 메모리가 늘지 않게
            self._data.clear()
        self._data[key] = (self._clock(), value)


class ExternalClient:
    """하위 클래스가 PROVIDER, BASE_URL, KEY_PARAM과 _parse(operation, response)를 정한다."""

    PROVIDER = ""
    BASE_URL = ""
    KEY_PARAM = ""
    OK_STATUSES: tuple[int, ...] = (200,)  # 열린재정은 정상 응답도 HTTP 201로 준다

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        cache_ttl: float = DEFAULT_MEMORY_TTL,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api_key = api_key
        self._http = httpx2.AsyncClient(
            base_url=self.BASE_URL,
            timeout=timeout,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": "mcst-stat-mcp"},
        )
        self._cache = MemoryCache(cache_ttl, monotonic)
        self._min_interval = min_interval
        self._sleep = sleep
        self._monotonic = monotonic
        self._lock = asyncio.Lock()
        self._last_call: float | None = None

    async def __aenter__(self) -> ExternalClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        return ExternalApiError(self.PROVIDER, code, message, operation)

    def _parse(self, operation: str, resp: httpx2.Response) -> Any:  # pragma: no cover - 하위 클래스
        raise NotImplementedError

    def _status_error(self, operation: str, resp: httpx2.Response) -> ExternalApiError | None:
        """200이 아닌 응답의 본문에 오류 설명이 있으면 그것으로 오류를 만든다(하위 클래스에서 정함)."""
        return None

    async def _request(self, path: str, params: Mapping[str, str], operation: str) -> Any:
        clean = {k: str(v) for k, v in params.items() if v is not None and str(v) != ""}
        key = make_cache_key(f"{self.PROVIDER}:{path}", clean)
        cached = self._cache.get(key)
        if cached is not None:
            logger.debug("캐시 사용: %s %s", operation, clean)
            return cached
        resp = await self._fetch(path, clean, operation)
        data = self._parse(operation, resp)  # 오류면 여기서 예외 → 저장하지 않음
        self._cache.set(key, data)
        return data

    async def _fetch(self, path: str, params: dict[str, str], operation: str) -> httpx2.Response:
        query = {**params, self.KEY_PARAM: self._api_key} if self.KEY_PARAM else dict(params)  # 키 없는 API(EIS)
        attempts = 2
        async with self._lock:
            for attempt in range(1, attempts + 1):
                await self._wait_interval()
                logger.info("%s API 호출: %s %s (시도 %d)", self.PROVIDER, operation, params, attempt)
                try:
                    resp = await self._http.get(path, params=query)
                except (httpx2.TimeoutException, httpx2.NetworkError) as e:
                    if attempt < attempts:
                        logger.warning("%s: 네트워크 오류(%s), 다시 시도", operation, type(e).__name__)
                        continue
                    raise self._error(
                        "NETWORK",
                        f"{self.PROVIDER} 서버에 연결하지 못했습니다({type(e).__name__}). 잠시 후 다시 시도해 주세요.",
                        operation,
                    ) from None
                except httpx2.HTTPError as e:
                    raise self._error("NETWORK", f"HTTP 요청 오류({type(e).__name__})", operation) from None
                if resp.status_code >= 500 and attempt < attempts:
                    logger.warning("%s: 서버 오류 HTTP %d, 다시 시도", operation, resp.status_code)
                    continue
                if resp.status_code not in self.OK_STATUSES:
                    explained = self._status_error(operation, resp)
                    if explained is not None:
                        raise explained
                    raise self._error(
                        f"HTTP_{resp.status_code}",
                        f"{self.PROVIDER} 서버가 HTTP {resp.status_code}로 응답했습니다. 요청 값을 확인해 주세요.",
                        operation,
                    )
                return resp
        raise self._error("NETWORK", "요청에 실패했습니다.", operation)  # 도달하지 않음

    async def _wait_interval(self) -> None:
        now = self._monotonic()
        if self._last_call is not None:
            remaining = self._min_interval - (now - self._last_call)
            if remaining > 0:
                await self._sleep(remaining)
        self._last_call = self._monotonic()


def to_number(value: Any) -> Any:
    """'1,234' → 1234, '12.8' → 12.8, '-989500' → -989500. 숫자가 아니면 그대로."""
    if not isinstance(value, str):
        return value
    s = value.strip().replace(",", "")
    if not s:
        return None
    try:
        if s.lstrip("-").isdigit():
            return int(s)
        return float(s)
    except ValueError:
        return value


def numberize(row: dict[str, Any], fields: set[str]) -> dict[str, Any]:
    return {k: (to_number(v) if k in fields else v) for k, v in row.items()}
