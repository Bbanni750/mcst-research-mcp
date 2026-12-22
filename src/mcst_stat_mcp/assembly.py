"""열린국회정보(국회사무처) 의안정보 통합 API 호출 담당.

명세(2026-12-22 사이트에서 확인):
- 버전 1 https://open.assembly.go.kr/portal/data/service/selectAPIServicePage.do/OOWY4R001216HX11440
  ALLBILL: 의안번호(BILL_NO) 필수. 의안번호만 알 때 대수를 알아내는 데 쓴다.
- 버전 2 https://open.assembly.go.kr/portal/data/service/selectAPIServicePage.do/OOWY4R001216HX11536
  ALLBILLV2: 대수(ERACO, '제22대' 형식) 필수. 의안명·위원회 등으로 찾고, 심사 단계·보고서 링크가 더 있다.
- 실제 호출로 확인한 것(2026-12-22, 인증키 없이 샘플):
  · 정상: {서비스: [{"head": [{"list_total_count": N}, {"RESULT": {…}}]}, {"row": [...]}]}, 오류: {"RESULT": {…}}, INFO-200 = 자료 없음
  · Content-Type은 text/html이지만 본문은 JSON
  · ERACO='22'는 오류가 아니라 0건. 제안일(PPSL_DT)은 '2026-12-11'의 앞부분('2026', '2026-12')으로 거르고 '20261211'은 0건
  · 명세에 없는 인자(PASSGUBN 등)는 오류 없이 무시된다 → 계류/처리 구분은 받은 뒤에 거른다
  · 옛 의안(16대·10대에서 확인)은 모든 항목이 같은 줄이 두 번 오기도 한다 → distinct()로 하나만 남긴다
  · 키가 없으면 5줄까지만 준다. 한 번에 최대 1,000줄(ERROR-336)
- 이용조건: 공공누리 출처표시.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

import httpx2

from .extbase import ExternalClient

BASE_URL = "https://open.assembly.go.kr/portal/openapi/"
SITE_URL = "https://open.assembly.go.kr"
PAGE_URL = f"{SITE_URL}/portal/data/service/selectAPIServicePage.do/OOWY4R001216HX11536"
KEY_URL = f"{SITE_URL}/portal/openapi/openApiActKeyPage.do?tabIdx=1"
BY_NUMBER = "ALLBILL"
BY_TERM = "ALLBILLV2"
MAX_ROWS = 1000

RESULT_MESSAGES = {
    "ERROR-290": "열린국회정보 인증키가 유효하지 않습니다. ASSEMBLY_API_KEY를 확인해 주세요"
    "(열린국회정보 로그인 → Open API → 인증키 발급).",
    "INFO-300": "관리자가 이 인증키의 사용을 제한했습니다. 열린국회정보에서 인증키 상태를 확인해 주세요.",
    "ERROR-300": "필수 요청인자가 빠졌습니다.",
    "ERROR-310": "해당하는 서비스를 찾을 수 없습니다. 열린국회정보의 API 주소가 바뀌었을 수 있습니다.",
    "ERROR-336": "한 번에 최대 1,000줄까지 받을 수 있습니다.",
    "ERROR-337": "이 인증키의 하루 호출 한도를 넘었습니다. 내일 다시 시도해 주세요.",
    "ERROR-500": "열린국회정보 서버 오류입니다. 잠시 후 다시 시도해 주세요.",
    "ERROR-600": "열린국회정보 데이터베이스 연결 오류입니다. 잠시 후 다시 시도해 주세요.",
}


class AssemblyClient(ExternalClient):
    PROVIDER = "열린국회정보"
    BASE_URL = BASE_URL
    KEY_PARAM = "KEY"

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            data: Any = json.loads(resp.text)
        except json.JSONDecodeError:
            raise self._error("FORMAT", "열린국회정보가 JSON이 아닌 응답(오류 화면 등)을 돌려주었습니다. 잠시 후 다시 시도해 주세요.",
                              operation) from None
        if not isinstance(data, dict):
            raise self._error("FORMAT", "예상하지 못한 응답 구조입니다.", operation)
        if "RESULT" in data:
            if self._check(data["RESULT"], operation) == "INFO-200":
                return {"rows": [], "total": 0}
            raise self._error("FORMAT", "응답에 데이터 부분이 없습니다.", operation)
        body = data.get(operation)
        if not isinstance(body, list):
            raise self._error("FORMAT", "응답에 데이터 부분이 없습니다.", operation)
        total: int | None = None
        rows: list[dict[str, Any]] = []
        for part in body:
            if not isinstance(part, dict):
                continue
            for h in part.get("head") or []:
                if "list_total_count" in h:
                    total = int(h["list_total_count"])
                if "RESULT" in h:
                    self._check(h["RESULT"], operation)
            rows.extend(r for r in part.get("row") or [] if isinstance(r, dict))
        return {"rows": rows, "total": total if total is not None else len(rows)}

    def _check(self, result: Any, operation: str) -> str:
        r = result if isinstance(result, dict) else {}
        code, message = str(r.get("CODE") or "").strip(), str(r.get("MESSAGE") or "").strip()
        if code in ("INFO-000", "INFO-200"):
            return code
        raise self._error(code or "UNKNOWN", RESULT_MESSAGES.get(code) or f"열린국회정보 오류: {message}", operation)

    async def fetch(self, service: str, params: dict[str, str], page: int = 1, size: int = 100) -> dict[str, Any]:
        query = {**params, "Type": "json", "pIndex": str(page), "pSize": str(size)}
        return await self._request(service, query, service)

    async def verify_key(self) -> None:
        """가벼운 호출(의안 1건, 캐시 안 씀)로 키가 통하는지 본다."""
        resp = await self._fetch(BY_NUMBER, {"Type": "json", "pIndex": "1", "pSize": "1", "BILL_NO": "2200001"}, BY_NUMBER)
        self._parse(BY_NUMBER, resp)


def current_term(today: date | None = None) -> int:
    """오늘의 국회 대수. 22대가 2024-05-30에 시작했고 임기는 4년이다."""
    t = today or date.today()
    years = t.year - 2024 - ((t.month, t.day) < (5, 30))
    return 22 + years // 4


def term_name(value: Any) -> str:
    """22, '22', '22대', '제22대' → '제22대'."""
    m = re.fullmatch(r"제?\s*(\d{1,2})\s*대?(?:\s*국회)?", str(value).strip())
    if not m or int(m.group(1)) < 1:
        raise ValueError("term은 국회 대수(예: 22)여야 합니다.")
    return f"제{int(m.group(1))}대"


def distinct(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """모든 항목이 같은 줄은 하나만 남긴다(순서 유지)."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in rows:
        key = json.dumps(r, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out
