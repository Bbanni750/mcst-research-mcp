"""함께 쓰는 저장소(시범): 잘 안 바뀌는 API 자료를 파일로 남겨 두고 먼저 읽는다. MCST_STORE_DIR를 정했거나 이 PC의 앱 폴더에 store_on.txt가 있을 때만 켜진다.

- 값이 gs://버킷이름이면 Google Cloud Storage의 비공개 버킷을 쓴다(CloudStore, Cloud Run 전용).
- 끄기: store_on.txt를 지우거나 MCST_STORE_DIR=off. 검산 프로그램은 늘 off로 돌려 기관에서 직접 받은 값과 견준다.

- **허락한 자료만** 저장한다(keep_days에 적힌 것). 이용조건을 2026-12-30에 확인했다: 출입국관광통계·날씨는 공공누리 제1유형, 국고보조금·도서관 정보는 제한 없음.
  KOBIS는 약관(제6조 2항)이 저장을 금지하므로 절대 넣지 않는다. KOPIS도 확인하기 전에는 넣지 않는다.
- 국고보조금은 예산 기능 두 개만 저장한다. 다른 기능에는 담당자 이름·이메일이 섞여 온다. 그래도 PRIVATE 칸은 저장하기 전에 한 번 더 뺀다.
- 인증키는 저장하지 않는다. 내용에 키가 보이면 저장을 그만둔다.
- 빈 결과와 다 받지 못한 결과는 저장하지 않는다. 쪽이 여럿인 자료는 통째로 한 파일이라 받은 날이 다른 쪽이 섞이지 않는다.
- 파일 이름은 요청의 해시뿐이고, 읽을 때 요청·확인값(sha256)·크기를 확인한다. 어긋나면 없는 것으로 치고 새로 받는다. JSON만 쓴다(읽을 때 코드가 실행되지 않게).
- 저장한 자료로 답하면 받은 날을 used()에 적어 출처에 밝힌다(citations.py).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx2

from .config import default_app_dir

logger = logging.getLogger(__name__)

ENV = "MCST_STORE_DIR"
FORMAT = 1
LONG, SHORT = 30, 1  # 다 끝난 기간은 30일, 아직 바뀔 수 있는 기간은 하루
OLDEST = 365  # 기관 서버가 멈췄을 때 대신 보여 줄 수 있는 가장 오래된 자료(일)
MAX_FILE = 30_000_000  # 푼 크기
MAX_TOTAL = 300_000_000
PRIVATE = frozenset({"CHARGER_NM", "CHARGER_EMAIL"})
_NAME = re.compile(r"[0-9a-f]{64}\.json\.gz")
_used: ContextVar[list[tuple[date, bool]] | None] = ContextVar("store_used", default=None)


def keep_days(provider: str, path: str, params: Mapping[str, str], today: date) -> int | None:
    """며칠 동안 그대로 쓸지. None이면 저장하지 않는 자료"""
    try:
        if provider == "출입국관광통계":
            ym = str(params["YM"])
            age = (today.year - int(ym[:4])) * 12 + today.month - int(ym[4:6])
            return LONG if age >= 6 else SHORT
        if provider == "국고보조금" and path in ("T_OPD_PCMNOF_SBBGST", "T_OPD_PEXTM_SBBGST"):
            return LONG if int(params["bsnsyear"]) < today.year else SHORT
        if provider == "공공데이터포털" and path == "1360000/AsosDalyInfoService/getWthrDataList":
            end = datetime.strptime(str(params["endDt"]), "%Y%m%d").date()
            return LONG if (today - end).days >= 30 else SHORT
        if provider == "공공데이터포털" and path == "1371029/LibraryInformationService/getLibraryList":  # 개인 휴대전화를 뺀 뒤의 목록만 온다
            return 7
    except (KeyError, ValueError, IndexError):
        pass
    return None


@contextmanager
def used() -> Iterator[list[tuple[date, bool]]]:
    """도구 하나가 도는 동안 저장소에서 꺼낸 자료의 (받은 날, 기관 서버가 멈춰 대신 쓴 것인지)"""
    seen: list[tuple[date, bool]] = []
    token = _used.set(seen)
    try:
        yield seen
    finally:
        _used.reset(token)


def mark(day: date, instead: bool) -> None:
    seen = _used.get()
    if seen is not None:
        seen.append((day, instead))


def note(seen: list[tuple[date, bool]]) -> str:
    first, last = min(d for d, _ in seen), max(d for d, _ in seen)
    text = f"{first}" if first == last else f"{first}~{last}"
    return f"{text}에 받아 둔 자료" + ("(기관 서버가 응답하지 않아 대신 씀)" if any(i for _, i in seen) else "")


def _scrub(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k not in PRIVATE} for r in items]


class Store:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self._writes = 0

    @classmethod
    def from_env(cls) -> Store | None:
        raw = os.environ.get(ENV, "").strip().strip("'\"")
        if raw.lower() == "off":
            return None
        if raw.startswith("gs://"):
            return CloudStore(raw[5:].strip("/"))
        if raw:
            return cls(Path(raw).expanduser())
        app = default_app_dir()
        return cls(app / "store") if (app / "store_on.txt").is_file() else None

    @staticmethod
    def request(provider: str, path: str, params: Mapping[str, str]) -> str:
        return json.dumps([provider, path, dict(sorted(params.items()))], ensure_ascii=False)

    def _path(self, request: str) -> Path:
        return self.folder / f"{hashlib.sha256(request.encode('utf-8')).hexdigest()}.json.gz"

    def get(self, request: str) -> tuple[date, dict[str, Any]] | None:
        path = self._path(request)
        packed = self._read(path.name)
        if packed is None:
            return None
        try:
            with gzip.open(io.BytesIO(packed), "rb") as f:
                raw = f.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:
                raise ValueError("너무 큼")
            entry = json.loads(raw)
            body = entry["body"]
            if entry["format"] != FORMAT or entry["request"] != request or entry["sha256"] != hashlib.sha256(body.encode("utf-8")).hexdigest():
                raise ValueError("요청이나 확인값이 다름")
            data = json.loads(body)
            if not isinstance(data["items"], list) or not data["items"]:
                raise ValueError("내용 없음")
            return date.fromisoformat(entry["saved"]), data
        except Exception as e:  # 깨지거나 바뀐 파일은 없는 것으로 치고 새로 받는다
            logger.warning("저장소 파일을 쓸 수 없어 새로 받습니다: %s (%s)", path.name[:12], type(e).__name__)
            return None

    def put(self, request: str, data: dict[str, Any], today: date, secret: str = "") -> bool:
        if not data.get("items") or data.get("truncated") or len(data["items"]) < int(data.get("total") or 0):
            return False
        body = json.dumps({**data, "items": _scrub(data["items"])}, ensure_ascii=False)
        if secret and (secret in body or secret in request):
            logger.warning("내용에 인증키가 보여 저장하지 않습니다.")
            return False
        raw = json.dumps({"format": FORMAT, "saved": today.isoformat(), "request": request, "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(), "body": body}, ensure_ascii=False).encode("utf-8")
        if len(raw) > MAX_FILE:
            return False
        return self._write(self._path(request).name, gzip.compress(raw, 6))

    def _read(self, name: str) -> bytes | None:
        path = self.folder / name
        try:
            return path.read_bytes() if path.is_file() else None
        except OSError as e:
            logger.warning("저장소를 읽지 못했습니다: %s", type(e).__name__)
            return None

    def _write(self, name: str, packed: bytes) -> bool:
        path = self.folder / name
        tmp = self.folder / f"{uuid.uuid4().hex}.tmp"  # 아침 작업과 Claude가 함께 써도 서로 덮지 않게
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(packed)
            os.replace(tmp, path)
        except OSError as e:
            logger.warning("저장소에 쓰지 못했습니다(조회는 계속됨): %s", type(e).__name__)
            tmp.unlink(missing_ok=True) if tmp.exists() else None
            return False
        self._writes += 1
        if self._writes % 50 == 1:
            self.trim()
        return True

    def trim(self, limit: int = MAX_TOTAL) -> None:
        """전체 크기가 limit을 넘으면 오래된 것부터 지운다. 이 저장소가 만든 이름의 파일만 건드린다."""
        try:
            files = sorted(((p.stat().st_mtime, p.stat().st_size, p) for p in self.folder.iterdir() if _NAME.fullmatch(p.name)), key=lambda f: f[0])
            total = sum(f[1] for f in files)
            for _, size, p in files:
                if total <= limit:
                    break
                p.unlink(missing_ok=True)
                total -= size
        except OSError as e:
            logger.warning("저장소를 정리하지 못했습니다: %s", type(e).__name__)


GCS = "https://storage.googleapis.com"
METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
REST = 60.0


def _metadata_token(http: httpx2.Client) -> tuple[str, float]:
    """Cloud Run이 주는 짧은 출입증(약 1시간). 열쇠 파일을 만들거나 저장하지 않는다."""
    r = http.get(METADATA, headers={"Metadata-Flavor": "Google"}, timeout=2.0)
    r.raise_for_status()
    d = r.json()
    return d["access_token"], float(d["expires_in"])


class CloudStore(Store):
    """비공개 버킷에 같은 형식의 파일을 둔다. 저장소가 느리거나 멈춰도 조회는 계속된다(없는 것으로 치고, 1분 쉰 뒤 다시 본다).

    오래된 파일은 버킷의 수명 규칙이 지운다. 출입증은 storage.googleapis.com에만 보내고 다른 주소로 넘기지 않는다.
    """

    def __init__(self, bucket: str, *, transport: httpx2.BaseTransport | None = None, token: Callable[[httpx2.Client], tuple[str, float]] = _metadata_token, clock: Callable[[], float] = time.monotonic) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]", bucket):
            raise ValueError(f"{ENV}의 버킷 이름이 올바르지 않습니다.")
        super().__init__(Path("gs"))
        self.bucket = bucket
        self._http = httpx2.Client(timeout=5.0, transport=transport, follow_redirects=False)
        self._get_token, self._clock = token, clock
        self._token, self._until, self._rest = "", 0.0, 0.0

    def _call(self, method: str, url: str, **kw: Any) -> httpx2.Response | None:
        if self._clock() < self._rest:
            return None
        try:
            if self._clock() >= self._until:
                self._token, left = self._get_token(self._http)
                self._until = self._clock() + max(0.0, left - 120)
            r = self._http.request(method, GCS + url, headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/octet-stream"}, **kw)
            if r.status_code == 404 and method == "GET":
                return None
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            return r
        except Exception as e:  # 저장소 때문에 조회가 실패하지 않게. 출입증이 든 내용은 적지 않는다
            logger.warning("클라우드 저장소를 쓰지 못했습니다(조회는 계속됨): %s", e if isinstance(e, RuntimeError) else type(e).__name__)
            self._rest, self._until = self._clock() + REST, 0.0
            return None

    def _read(self, name: str) -> bytes | None:
        r = self._call("GET", f"/storage/v1/b/{self.bucket}/o/{quote(name, safe='')}?alt=media")
        return r.content if r is not None and len(r.content) <= MAX_FILE else None

    def _write(self, name: str, packed: bytes) -> bool:
        return self._call("POST", f"/upload/storage/v1/b/{self.bucket}/o?uploadType=media&name={quote(name, safe='')}", content=packed) is not None

    def trim(self, limit: int = MAX_TOTAL) -> None:
        return None
