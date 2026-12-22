"""응답 캐시: 같은 요청은 일정 기간 파일(+메모리)에서 다시 쓴다.

- 캐시 키는 오퍼레이션 이름과 파라미터로 만든다. 인증키는 절대 넣지 않는다.
- 성공 응답만 저장한다(저장 여부는 호출하는 쪽이 결정).
- 저장/읽기 중 오류가 나도 조회 자체는 실패하지 않도록 로그만 남긴다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def make_cache_key(operation: str, params: Mapping[str, str]) -> str:
    """오퍼레이션 + 파라미터(정렬)로 짧은 고유 문자열을 만든다."""
    canonical = json.dumps(
        {"op": operation, "params": dict(sorted(params.items()))},
        ensure_ascii=False,
        sort_keys=True,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    return f"{operation}_{digest}"


class ResponseCache:
    def __init__(
        self,
        cache_dir: Path,
        ttl_seconds: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._memory: dict[str, tuple[float, Any]] = {}

    def _path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def _fresh(self, saved_at: float) -> bool:
        return (self._clock() - saved_at) < self.ttl_seconds

    def get(self, key: str) -> Any | None:
        hit = self._memory.get(key)
        if hit is not None:
            if self._fresh(hit[0]):
                return hit[1]
            del self._memory[key]

        path = self._path(key)
        if not path.is_file():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            saved_at = float(entry["saved_at"])
            data = entry["data"]
        except Exception:  # 깨진 캐시 파일은 무시
            logger.warning("캐시 파일을 읽을 수 없어 무시합니다: %s", path.name)
            return None
        if not self._fresh(saved_at):
            return None
        self._memory[key] = (saved_at, data)
        return data

    def set(self, key: str, data: Any) -> None:
        saved_at = self._clock()
        self._memory[key] = (saved_at, data)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._path(key)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"saved_at": saved_at, "data": data}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, path)  # 쓰다가 중단돼도 반쪽 파일이 남지 않게
        except Exception as e:
            logger.warning("캐시 저장 실패(조회는 계속됨): %s", type(e).__name__)
