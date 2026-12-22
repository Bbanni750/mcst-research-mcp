"""열린재정(재정정보공개시스템, 기획재정부·한국재정정보원) Open API 호출 담당과 명세 목록.

명세: https://www.openfiscaldata.go.kr/op/ko/ds/UOPKODSA06 (2026-12-18 사이트에서 확인)
- 요청: https://openapi.openfiscaldata.go.kr/{서비스ID}?Key={키}&Type=json&pIndex=1&pSize=100&{검색 요청인자}
- 인증키 하나로 모든 데이터셋(2026-12-18 기준 198개)을 부른다. 데이터셋마다 다른 것은 서비스ID와 검색 요청인자뿐.
  명세는 scripts/build_fiscal_catalog.py가 data/fiscal_catalog.json에 모아 둔다(재정 수치는 담지 않음).
- 실제 호출로 확인한 것(2026-12-18):
  · 정상 응답도 HTTP 201이다
  · Type=json 본문이 JSON 문자열로 한 번 더 감싸여 있다("{\\"OPFI156\\":[…]}") → 두 번 푼다
  · 정상: {서비스ID: [{"head": [{"list_total_count": N}, {"RESULT": {"CODE": "INFO-000", …}}]}, {"row": [...]}]}
  · 오류·자료 없음: {"RESULT": {"CODE": "ERROR-290", "MESSAGE": "…"}} (INFO-200 = 자료 없음)
  · 키 없이 부르면 샘플로 5줄만 준다. 한 번에 최대 1,000줄(ERROR-336)
  · curl 기본 User-Agent는 오류 화면으로 돌려보낸다(이 서버의 'mcst-stat-mcp'는 통과)
- 이용조건: 데이터셋마다 '출처표시+변경금지' 같은 조건이 있다(목록의 license). 일별 요청제한도 데이터셋마다(대개 1,000건).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib import resources
from typing import Any

import httpx2

from .extbase import ExternalClient

BASE_URL = "https://openapi.openfiscaldata.go.kr/"
SITE_URL = "https://www.openfiscaldata.go.kr"
LIST_URL = f"{SITE_URL}/op/ko/ds/UOPKODSA06"
KEY_URL = f"{SITE_URL}/op/ko/ds/UOPKODSA03"
MAX_ROWS = 1000
BASE_PARAMS = {"Key", "Type", "pIndex", "pSize"}

RESULT_MESSAGES = {
    "ERROR-290": "열린재정 인증키가 유효하지 않습니다. OPENFISCAL_API_KEY를 확인해 주세요"
    "(열린재정 → 재정자료‧분석실 → Open API → 인증키 발급).",
    "INFO-300": "관리자가 이 인증키의 사용을 제한했습니다. 열린재정 '인증키 목록'에서 상태를 확인해 주세요.",
    "ERROR-300": "필수 요청인자가 빠졌습니다. fiscal_describe로 필수 인자를 확인해 주세요.",
    "ERROR-310": "해당하는 서비스(데이터셋)가 없습니다. fiscal_search로 서비스 ID를 다시 찾아 주세요.",
    "ERROR-333": "요청 위치(pIndex) 값이 정수가 아닙니다.",
    "ERROR-336": "한 번에 최대 1,000줄까지 받을 수 있습니다.",
    "ERROR-337": "이 데이터셋의 일별 호출 한도를 넘었습니다. 내일 다시 시도해 주세요.",
    "ERROR-500": "열린재정 서버 오류입니다. 잠시 후 다시 시도해 주세요.",
    "ERROR-600": "열린재정 데이터베이스 연결 오류입니다. 잠시 후 다시 시도해 주세요.",
    "ERROR-601": "열린재정 서버의 SQL 오류입니다. 요청인자 값의 형식(예: 연도 4자리)을 확인해 주세요.",
}


class FiscalClient(ExternalClient):
    PROVIDER = "열린재정"
    BASE_URL = BASE_URL
    KEY_PARAM = "Key"
    OK_STATUSES = (200, 201)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        text = resp.text.strip()
        try:
            data: Any = json.loads(text)
            if isinstance(data, str):  # 한 번 더 감싸여 있다
                data = json.loads(data)
        except json.JSONDecodeError:
            if text.startswith("<"):
                raise self._error("FORMAT", "열린재정이 JSON 대신 HTML(오류 화면)을 돌려주었습니다. 잠시 후 다시 시도해 주세요.",
                                  operation) from None
            raise self._error("FORMAT", "응답이 JSON 형식이 아닙니다.", operation) from None
        if not isinstance(data, dict):
            raise self._error("FORMAT", "예상하지 못한 응답 구조입니다.", operation)
        if "RESULT" in data:  # 오류 또는 자료 없음
            code, message = _result(data["RESULT"])
            if code == "INFO-200":
                return {"rows": [], "total": 0}
            raise self._error(code or "UNKNOWN", RESULT_MESSAGES.get(code) or f"열린재정 오류: {message}", operation)
        body = data.get(operation)
        if not isinstance(body, list):
            raise self._error("FORMAT", "응답에 데이터 부분이 없습니다.", operation)
        total: int | None = None
        rows: list[dict[str, Any]] = []
        for part in body:
            if not isinstance(part, dict):
                continue
            for h in part.get("head") or []:
                if isinstance(h, dict) and "list_total_count" in h:
                    try:
                        total = int(h["list_total_count"])
                    except (TypeError, ValueError):
                        pass
                if isinstance(h, dict) and "RESULT" in h:
                    code, message = _result(h["RESULT"])
                    if code and code not in ("INFO-000", "INFO-200"):
                        raise self._error(code, RESULT_MESSAGES.get(code) or f"열린재정 오류: {message}", operation)
            if isinstance(part.get("row"), list):
                rows.extend(r for r in part["row"] if isinstance(r, dict))
        return {"rows": rows, "total": total if total is not None else len(rows)}

    async def fetch(self, service: str, params: dict[str, str], page: int, size: int) -> dict[str, Any]:
        query = {**params, "Type": "json", "pIndex": str(page), "pSize": str(size)}
        return await self._request(service, query, service)

    async def verify_key(self) -> None:
        """가벼운 호출(재정수입구조 1줄, 캐시 안 씀)로 키가 통하는지 본다."""
        resp = await self._fetch("OPFI156", {"Type": "json", "pIndex": "1", "pSize": "1", "ACNT_YR": "2024"}, "OPFI156")
        self._parse("OPFI156", resp)


def _result(r: Any) -> tuple[str, str]:
    if not isinstance(r, dict):
        return "", ""
    return str(r.get("CODE") or "").strip(), str(r.get("MESSAGE") or "").replace("\\n", " ").strip().strip('"')


# ---- 명세 목록 ----

@lru_cache(maxsize=1)
def catalog() -> dict[str, Any]:
    text = resources.files(__package__).joinpath("data/fiscal_catalog.json").read_text(encoding="utf-8")
    return json.loads(text)


def datasets() -> list[dict[str, Any]]:
    return catalog().get("datasets") or []


def find_service(service: str) -> dict[str, Any] | None:
    s = (service or "").strip().upper()
    return next((d for d in datasets() if d["service"].upper() == s), None)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def search(keyword: str | None, category: str | None = None) -> list[tuple[int, dict[str, Any]]]:
    """단어마다 AND. 점수: 이름 > 분류·묶음 > 설명 > 출력 항목. 띄어쓰기는 무시한다."""
    words = [_norm(w) for w in (keyword or "").split() if w.strip()]
    cat = _norm(category or "")
    out: list[tuple[int, dict[str, Any]]] = []
    for d in datasets():
        if cat and cat not in _norm(d.get("category", "")) and cat not in _norm(d.get("group", "")):
            continue
        name = _norm(d.get("name", ""))
        where = _norm(d.get("category", "") + d.get("group", ""))
        desc = _norm(d.get("description", ""))
        cols = _norm(" ".join(f.get("description", "") + f.get("name", "") for f in d.get("fields") or []))
        score = 0
        for w in words:
            if w in name:
                score += 10
            elif w in where:
                score += 5
            elif w in desc:
                score += 3
            elif w in cols:
                score += 1
            else:
                score = -1
                break
        if score < 0:
            continue
        if words and _norm(" ".join(keyword.split() if keyword else [])) in name:
            score += 5  # 구절 전체가 이름에 있으면 앞으로
        out.append((score, d))
    out.sort(key=lambda t: (-t[0], t[1].get("category", ""), t[1].get("name", "")))
    return out


def category_tree(depth: int = 3) -> dict[str, int]:
    counts: dict[str, int] = {}
    for d in datasets():
        parts = [p for p in (d.get("category") or "미분류").split(">") if p]
        key = " > ".join(parts[:depth])
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))
