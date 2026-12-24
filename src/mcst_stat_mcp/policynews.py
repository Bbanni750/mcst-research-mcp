"""문화체육관광부 정책브리핑 정책뉴스(공공데이터포털) Open API 호출 담당.

명세: https://www.data.go.kr/data/15095335/openapi.do (2026-12-24 확인)
- 요청: https://apis.data.go.kr/1371000/policyNewsService2/policyNewsList2?serviceKey=…&startDate=YYYYMMDD&endDate=YYYYMMDD
- 응답: XML. NewsItem마다 Title, SubTitle1~3, DataContents(HTML), MinisterCode(부처 이름), ApproveDate('12/23/2026 18:18:00'), OriginalUrl, KoglType
- 실제 호출로 확인한 것(2026-12-24): 이틀을 넘는 간격이면 THREE_DAYS_OVER_ERROR. 이 도구는 사흘씩 나눠 부른다. 낱말·부처 조건은 없어 받은 뒤 거른다.
- 이용조건: 공공누리 제1유형(출처표시). 개발계정 하루 1,000건
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from typing import Any

import httpx2

from .extbase import ExternalApiError
from .tourstat import TourStatClient

BASE_URL = "https://apis.data.go.kr/1371000/policyNewsService2/"
SITE_URL = "https://www.data.go.kr/data/15095335/openapi.do"
OPERATION = "policyNewsList2"
SPAN = 3
NOT_APPLIED = f"이 인증키로는 정책뉴스를 쓸 수 없습니다. 공공데이터포털에서 '문화체육관광부_정책브리핑_정책뉴스_API'를 활용신청했는지 확인해 주세요({SITE_URL})."


def plain(s: str | None) -> str:
    """HTML → 글. 문단은 줄바꿈으로 남긴다."""
    t = re.sub(r"(?is)<(script|style|table|figure)[^>]*>.*?</\1>", " ", s or "")
    t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?i)</p>|<br\s*/?>|</div>|</li>", "\n", t))).replace("\xa0", " ")
    return "\n".join(x for x in (re.sub(r"\s+", " ", line).strip() for line in t.split("\n")) if x)


def approved(s: str | None) -> str | None:
    try:
        return datetime.strptime((s or "").strip(), "%m/%d/%Y %H:%M:%S").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return (s or "").strip() or None


class PolicyNewsClient(TourStatClient):
    PROVIDER = "정책브리핑 정책뉴스"
    BASE_URL = BASE_URL

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        return super()._error(code, NOT_APPLIED if code in ("20", "30") else message, operation)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError:
            raise self._error("FORMAT", "응답이 XML 형식이 아닙니다. 잠시 후 다시 시도해 주세요.", operation) from None
        if root.tag == "OpenAPI_ServiceResponse":
            raise self._status_error(operation, resp) or self._error("GATEWAY", "공공데이터포털 오류 응답입니다.", operation)
        code, msg = (root.findtext("header/resultCode") or "").strip(), (root.findtext("header/resultMsg") or "").strip()
        if code not in ("0", "00", "0000") or msg not in ("", "NORMAL_SERVICE"):
            if "NODATA" in msg.replace("_", "").upper():
                return {"items": [], "total": 0}
            raise self._error(code or "FORMAT", f"API 오류: {msg}", operation)
        items = []
        for n in root.findall("body/NewsItem"):
            g = lambda k: (n.findtext(k) or "").strip()  # noqa: E731
            items.append({
                "id": g("NewsItemId"), "title": plain(g("Title")).replace("\n", " "), "subtitle": plain(g("SubTitle1")), "ministry": g("MinisterCode"),
                "approved": approved(g("ApproveDate")), "body": plain(g("DataContents")), "link": g("OriginalUrl").split("&call_from")[0], "kogl": g("KoglType"),
            })
        return {"items": items, "total": len(items)}

    async def between(self, start: date, end: date) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        s = start
        while s <= end:
            e = min(s + timedelta(days=SPAN - 1), end)
            for n in (await self._request(OPERATION, {"startDate": s.strftime("%Y%m%d"), "endDate": e.strftime("%Y%m%d")}, OPERATION))["items"]:
                seen[n["id"]] = n
            s = e + timedelta(days=1)
        return sorted(seen.values(), key=lambda n: n["approved"] or "", reverse=True)

    async def verify_key(self) -> None:
        d = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
        self._parse("키 확인", await self._fetch(OPERATION, {"startDate": d, "endDate": d}, "키 확인"))
