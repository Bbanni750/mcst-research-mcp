"""지방재정365(지방재정통합공개시스템) Open API 호출 담당.

명세 목록: data/lofin_catalog.json(scripts/build_lofin_catalog.py로 만듦, 146개 데이터셋)
- 요청: https://www.lofin365.go.kr/lf/hub/{서비스ID}?Key=…&Type=json&pIndex=1&pSize=100&fyr=2025
- 응답: {서비스ID: [{"head": [{"list_total_count": N}, {"RESULT": {…}}]}, {"row": […]}]}, 오류·자료 없음: {"RESULT": [{…}]}
- 실제 호출로 확인한 것(2026-12-24): 키를 비우면 5줄까지만 준다. 틀린 키는 ERROR-290, 자료 없음은 INFO-200.
- 이용조건(화면 표시): 출처표시, 상업적·비상업적 이용 가능, 변형 가능
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib import resources
from typing import Any

import httpx2

from .assembly import RESULT_MESSAGES, AssemblyClient
from .extbase import ExternalApiError

BASE_URL = "https://www.lofin365.go.kr/lf/hub/"
SITE_URL = "https://www.lofin365.go.kr/portal/LF5100000.do"
MAX_ROWS = 1000


@lru_cache(maxsize=1)
def catalog() -> dict[str, Any]:
    return json.loads(resources.files("mcst_stat_mcp").joinpath("data/lofin_catalog.json").read_text("utf-8"))


def page_url(d: dict[str, Any]) -> str:
    return f"https://www.lofin365.go.kr/portal/LF5120000.do?pdtaId={d['page']}"


def years(d: dict[str, Any]) -> str:
    return "~".join(re.sub(r"<[^>]+>", " ", str(d.get(k) or "")).strip() for k in ("from", "to"))


def find(service: str) -> dict[str, Any] | None:
    s = str(service or "").strip().upper()
    return next((d for d in catalog()["datasets"] if d["id"] == s), None)


def search(keyword: str | None) -> list[dict[str, Any]]:
    """낱말이 모두 들어 있는 데이터셋. 이름 → 분류·태그 → 설명·항목 순서로 앞세운다."""
    words = [w.replace(" ", "") for w in (keyword or "").split()]
    out = []
    for d in catalog()["datasets"]:
        name = re.sub(r"[\s·]", "", d["name"])
        mid = re.sub(r"[\s·]", "", d["category"] + d["tags"])
        rest = re.sub(r"[\s·]", "", d["desc"] + "".join(d["columns"].values()))
        w = [w.replace("·", "") for w in words]
        if all(x in name + mid + rest for x in w):
            out.append((-sum(3 * (x in name) + (x in mid) for x in w), -int(re.sub(r"\D", "", str(d.get("to")))[:4] or 0), d["name"], d))
    return [d for *_, d in sorted(out, key=lambda z: z[:3])]


class LofinClient(AssemblyClient):
    PROVIDER = "지방재정365"
    BASE_URL = BASE_URL
    KEY_PARAM = "Key"

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        if code == "ERROR-290":
            message = "지방재정365 인증키가 유효하지 않습니다. LOFIN365_API_KEY를 확인해 주세요(지방재정365 로그인 → 재정 데이터셋 → OpenApi의 인증키 신청)."
        return super()._error(code, message.replace("열린국회정보", "지방재정365"), operation)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            data = json.loads(resp.text)
        except json.JSONDecodeError:
            raise self._error("FORMAT", "지방재정365가 JSON이 아닌 응답을 돌려주었습니다. 잠시 후 다시 시도해 주세요.", operation) from None
        r = data.get("RESULT") if isinstance(data, dict) else None
        if isinstance(r, list):  # 열린국회정보와 달리 목록으로 온다
            r = r[0] if r and isinstance(r[0], dict) else {}
            code = str(r.get("CODE") or "UNKNOWN")
            if code == "INFO-200":
                return {"rows": [], "total": 0}
            raise self._error(code, RESULT_MESSAGES.get(code) or f"지방재정365 오류: {str(r.get('MESSAGE') or '').splitlines()[0] if r.get('MESSAGE') else code}", operation)
        return super()._parse(operation, resp)

    async def verify_key(self) -> None:
        resp = await self._fetch("BEDDH", {"Type": "json", "pIndex": "1", "pSize": "1", "fyr": "2025"}, "BEDDH")
        self._parse("BEDDH", resp)
