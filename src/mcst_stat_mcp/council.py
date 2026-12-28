"""지방의정포털(국회도서관 CLIK) Open API: 지방의회 회의록·의안.

실제 호출로 확인한 것(2026-12-28):
- 정상 응답은 [{"RESULT_CODE": "SUCCESS", "TOTAL_COUNT": n, "LIST": [{"ROW": {…}}]}] (배열), 오류는 {"RESULT_CODE": "ERROR06", …} (배열이 아님)
- startCount는 건너뛸 건수, listCount는 100까지. 하루 1,000회
- 안내서에 있는 searchType=PRMPST_CMIT_NM(위원회명)은 ERROR06으로 거절된다 → 회의 이름(MTGNM)으로 고른다
- 안내서에 있는 의안 searchType=BI_SJ(의안제목)는 ERROR11로 실패한다 → ALL만 쓴다
- 같은 회의가 다른 번호로 두 번 올라온 경우가 있다(서울특별시의회 2026-06-17)
- 회의록에는 날짜로 거르는 항목이 없다 → 최신순으로 놓고 기간의 시작·끝 자리를 찾는다. 의안은 itncStartDt·itncEndDt가 있다
- 회의록 전문(MINTS_HTML)의 모양은 의회마다 다르다. 발언자 칸이 따로 있는 것(BOXES)과 '○'로 시작하는 것(그 밖 대부분)
- 1970-01-01, 1900-01-01은 날짜가 비었다는 뜻이다
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Awaitable, Callable
from datetime import date
from functools import lru_cache
from html.parser import HTMLParser
from importlib import resources
from typing import Any

import httpx2

from .extbase import ExternalApiError, ExternalClient

SITE_URL = "https://clik.nanet.go.kr"
GUIDE_URL = "https://clik.nanet.go.kr/potal/guide/resourceCenter.do"
MAX_ROWS = 100
ALIASES = {"서울": "002001", "부산": "051001", "대구": "053001", "인천": "032001", "광주": "062001", "대전": "042001", "울산": "052001", "세종": "044001", "경기": "031001", "강원": "033001", "강원도": "033001",
           "충북": "043001", "충남": "041001", "전북": "063001", "전라북도": "063001", "전남": "061001", "경북": "054001", "경남": "055001", "제주": "064001", "제주도": "064001", "전남광주": "065001", "광주전남": "065001", "통합특별시": "065001"}
MERGED = {"062001", "061001"}  # 2026년 7월부터 전남광주통합특별시의회(065001)로 나온다


class CouncilClient(ExternalClient):
    PROVIDER = "지방의정포털"
    BASE_URL = "https://clik.nanet.go.kr/openapi/"
    KEY_PARAM = "key"

    def __init__(self, api_key: str, **kw: Any) -> None:
        super().__init__(api_key, **{"timeout": 60.0, **kw})

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            data = json.loads(resp.text)
            data = data[0] if isinstance(data, list) else data
            code = str(data["RESULT_CODE"])
        except (ValueError, KeyError, TypeError, IndexError):
            raise self._error("FORMAT", "응답을 읽을 수 없습니다. 잠시 후 다시 시도해 주세요.", operation) from None
        if code != "SUCCESS":
            raise self._error(code, f"API 오류: {str(data.get('RESULT_MESSAGE') or '').replace(self._api_key, '***')}", operation)
        return data

    async def verify_key(self) -> None:
        await self.find("bill", {"searchType": "ALL"}, 0, 1)

    async def find(self, service: str, params: dict[str, Any], start: int, count: int) -> dict[str, Any]:
        d = await self._request(f"{service}.do", {"type": "json", "displayType": "list", "startCount": str(start), "listCount": str(count), **params}, "회의록 찾기" if service == "minutes" else "의안 찾기")
        return {"total": int(d.get("TOTAL_COUNT") or 0), "rows": [x["ROW"] for x in d.get("LIST") or []]}

    async def detail(self, service: str, doc_id: str) -> dict[str, Any]:
        return await self._request(f"{service}.do", {"type": "json", "displayType": "detail", "docid": doc_id}, "회의록 읽기" if service == "minutes" else "의안 보기")

    async def minutes_span(self, params: dict[str, Any], start: date | None, end: date | None) -> tuple[int, int]:
        """최신순 목록에서 기간에 드는 자리 [처음, 끝)"""
        base = {**params, "sort": "MTG_DE/DESC"}
        total = (await self.find("minutes", base, 0, MAX_ROWS))["total"]

        async def day(i: int) -> str:
            page = i - i % MAX_ROWS
            rows = (await self.find("minutes", base, page, MAX_ROWS))["rows"]
            return str(rows[i - page]["MTG_DE"]) if i - page < len(rows) else "0"

        lo = await first_true(total, lambda i: _le(day, i, end.strftime("%Y%m%d"))) if end else 0
        hi = await first_true(total, lambda i: _lt(day, i, start.strftime("%Y%m%d")), lo) if start else total
        return lo, max(lo, hi)


async def _le(day: Callable[[int], Awaitable[str]], i: int, d: str) -> bool:
    return await day(i) <= d


async def _lt(day: Callable[[int], Awaitable[str]], i: int, d: str) -> bool:
    return await day(i) < d


async def first_true(n: int, test: Callable[[int], Awaitable[bool]], start: int = 0) -> int:
    """거짓…거짓 참…참 순서에서 처음 참인 자리(없으면 n). 앞쪽(최근)일수록 빨리 찾게 걸음을 넓혀 간다."""
    lo, step = start, MAX_ROWS
    hi = n
    while lo < n:
        at = min(lo + step, n) - 1
        if await test(at):
            hi = at
            break
        lo, step = at + 1, step * 2
    else:
        return n
    while lo < hi:
        mid = (lo + hi) // 2
        if await test(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


# ---- 의회 이름 ----

@lru_cache(maxsize=1)
def councils() -> dict[str, str]:
    return json.loads(resources.files("mcst_stat_mcp").joinpath("data/councils.json").read_text(encoding="utf-8"))["councils"]


def find_councils(text: str) -> list[tuple[str, str]]:
    """이름이나 번호로 의회를 찾는다. 하나로 정해지지 않으면 여러 개를 돌려준다."""
    t, table = re.sub(r"\s+", "", text or ""), councils()
    if t in table:
        return [(t, table[t])]
    bare = re.sub(r"(시|도)?의회$", "", t) if t.endswith("의회") else t
    code = ALIASES.get(t) or ALIASES.get(bare)
    if code:
        return [(code, table[code])]
    names = {i: n.replace(" ", "") for i, n in table.items()}
    stem = t.removesuffix("의회")
    exact = [i for i, n in names.items() if n in (t, stem + "의회")]
    last = [i for i, n in table.items() if n.split()[-1].removesuffix("의회") == stem]
    found = exact or last or [i for i, n in table.items() if n.split()[-1].removesuffix("의회").rstrip("시군구") == stem] or [i for i, n in names.items() if stem and stem in n]
    return [(i, table[i]) for i in found]


# ---- 날짜 ----

def day_text(v: Any) -> str | None:
    s = re.sub(r"\D", "", str(v or ""))[:8]
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s not in ("19700101", "19000101") else None


# ---- 회의록 전문을 발언으로 나누기 ----

BOXES = tuple(re.compile(p, re.S) for p in (  # 발언자 칸이 따로 있는 모양
    r'<div class="(?:item lineht|content_name)"[^>]*>(.*?)<a name="viewLine\d+"[^>]*>',  # 인천·전북·전남·통합특별시
    r'<div class="line_name"[^>]*>(.*?)</div>',  # 서초구·영도구
    r'<dt class="spkr-bld"[^>]*>(.*?)</dt>',  # 울릉군
    r'<div class="bx is-icon">\s*<strong>(.*?)</strong>',  # 울주군
    r'<div class="[^"]*\bspeaker bold\b[^"]*"[^>]*>(.*?)</div>',  # 부평구
))
MARK = "○◯◎"
BLOCKS = {"p", "div", "br", "li", "tr", "hr", "h1", "h2", "h3", "h4", "spk"}
INLINE = {"strong", "b", "span", "a", "font", "em", "u"}
VOID = {"br", "hr", "img", "input", "meta", "link", "col", "wbr"}
NOT_SPEAKER = re.compile(r"^[(\[【<]|^(출석|불참|결석|청가|참석|배석|위원아닌|속기|서명|보고사항|개의|산회|정회|속개|의사일정|부의된|심사된|기록|회의록|제안설명|전문위원실)|(\d+인|\d+명)\)?$|참석자$|^(일|장)\s*시?소?\s*:|위원\s*아닌")
TITLES = r"(?:임시|소)?(?:부?위원장|부?의장)(?:직무대리|직무대행|대리|대행)?|위원|의원"
NAME = r"[가-힣](?:\s?[가-힣]){1,3}"
MEMBER_A = re.compile(rf"^({NAME})\s*({TITLES})(?:\s*\(.*\))?$")
MEMBER_B = re.compile(rf"^({TITLES})\s*({NAME})(?:\s*\(.*\))?$")
CHAIR = re.compile(rf"^(?:[가-힣]*특별위원회)\s*(부?위원장(?:직무대리|대리)?)\s*({NAME})$")  # '예산결산특별위원회위원장 홍가짜'
STAFF = re.compile(r"(전문|상임|검토|수석|심사|자문)$")
SPACED = re.compile(r"^(.*?[가-힣)\]])\s+([가-힣](?:\s[가-힣]){1,3})$")  # '국장 홍 가 짜'
END_NAME = re.compile(r"^(.*[가-힣)\]])\s+([가-힣]{2,4})$")
GLUED = re.compile(r"^(.*(?:국장|과장|관장|실장|부장|팀장|단장|원장|소장|이사|대표|총장|센터장|본부장|전문위원|담당관|시장|군수|구청장|도지사|교육감|후보자|사장))([가-힣]{3})$")


def speaker(label: str) -> dict[str, Any] | None:
    """'위원장 홍가짜' → 의원(이름), '문화과장 김가짜' → 공무원 등(직책만). 발언자가 아니면 None"""
    t = re.sub(r"\s+", " ", re.sub(r"^[\s○◯◎↘▶◆◇■□●·]+", "", label)).strip(" :")
    t = re.sub(r"(?<=[가-힣])\s*\([^()]*\)$", "", t) if not re.search(r"\d\s*(인|명)\)$", t) else t  # '팀장 홍가짜(방청석에서)'
    t = re.sub(r"\s*\([^()]*선거구\)|\s*입니다\.?$", "", t)  # '홍가짜(가선거구) 의원', '문화과장 홍가짜입니다.'
    if not t or len(t) > 60 or NOT_SPEAKER.search(t):
        return None
    if (m := MEMBER_A.match(t)) and not STAFF.search(m[1].replace(" ", "")):
        return {"speaker": f"{m[1].replace(' ', '')} {m[2]}", "member": True}
    if (m := MEMBER_B.match(t)) or (m := CHAIR.match(t)):
        return {"speaker": f"{m[2].replace(' ', '')} {m[1]}", "member": True}
    m = SPACED.match(t) or END_NAME.match(t) or GLUED.match(t)
    if m:
        return {"speaker": m[1].strip(), "member": False}
    # 직책 없이 이름만 적힌 사람은 누구인지 알 수 없으므로 이름을 내보내지 않는다
    return {"speaker": t if len(t) > 4 or re.search(r"(장|관|원|사|인|자|수|감)$", t) and len(t) > 3 else "직책이 적히지 않은 발언자", "member": False}


def plain(s: str) -> str:
    s = re.sub(r"<(script|style)\b.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"<(?:br|/p|/div|/li|/tr|hr)\b[^>]*>", "\n", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    return "\n".join(x for x in (re.sub(r"\s+", " ", y).strip() for y in s.split("\n")) if x)


class _Marked(HTMLParser):
    """'○'로 시작하는 회의록. ○가 든 글자 꾸밈(굵게 등)이 닫힐 때까지를 발언자로 본다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.out: list[list[str]] = []   # [발언자, 본문]
        self.depth: int | None = None    # 발언자를 읽는 중이면 닫혀야 할 깊이
        self.fresh = True                # 줄의 처음인가

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in BLOCKS:
            self._line()
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if tag in BLOCKS:
            self._line()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.stack:
            while self.stack.pop() != tag:
                pass
        if self.depth is not None and len(self.stack) < self.depth:
            if self.out[-1][0].strip(MARK + " \xa0\n"):
                self.depth = None
            else:  # ○만 따로 꾸민 경우 다음 덩어리가 발언자다
                self.depth = len(self.stack) + 1 if self.stack else None
        if tag in BLOCKS:
            self._line()

    def _line(self) -> None:
        self.fresh = True
        if self.out and self.depth is None:
            self.out[-1][1] += "\n"

    def handle_data(self, data: str) -> None:
        if self.stack and self.stack[-1] in ("script", "style"):
            return
        s = data.replace("\xa0", " ")
        if self.fresh and s.lstrip()[:1] and s.lstrip()[0] in MARK:
            s, self.fresh = s.lstrip(), False
            if self.stack and self.stack[-1] in INLINE:
                self.out.append([s, ""])
                self.depth = len(self.stack)
            else:
                self.out.append(list(_cut(s)))
                self.depth = None
            return
        if s.strip():
            self.fresh = False
        if self.out:
            self.out[-1][0 if self.depth is not None else 1] += s


def _cut(s: str) -> tuple[str, str]:
    """꾸밈 없이 이어 쓴 '○위원장 홍가짜  말씀하세요'를 발언자와 말로 가른다."""
    m = re.match(rf"^([{MARK}]\s*[^\n]{{2,45}}?)\s{{2,}}(.*)$", s, re.S) or re.match(rf"^([{MARK}]\s*(?:{NAME}\s?(?:{TITLES})|(?:{TITLES})\s?[가-힣]{{2,4}}|[^\n]{{2,30}}?(?:장|관|원|사|자)\s[가-힣]{{2,4}}))\s+(.*)$", s, re.S)
    return (m[1], m[2]) if m else (s, "")


def speeches(raw: str) -> list[dict[str, Any]]:
    """회의록 전문 → [{"no", "speaker", "member", "text"}]"""
    hits = max((list(b.finditer(raw)) for b in BOXES), key=len)
    if hits:
        pairs = [(plain(m[1]).replace("\n", " "), plain(raw[m.end():(hits[i + 1].start() if i + 1 < len(hits) else len(raw))])) for i, m in enumerate(hits)]
    else:
        p = _Marked()
        p.feed(raw)
        p.close()
        pairs = [(a, "\n".join(x for x in (re.sub(r"[ \t\r]+", " ", y).strip() for y in b.split("\n")) if x)) for a, b in p.out]
    out: list[dict[str, Any]] = []
    for label, text in pairs:
        if (m := re.match(r"^([^:]{3,40}?)\s*:\s*(\S.*)$", label, re.S)) and speaker(m[1]) and speaker(label):  # '관광국장 홍가짜: 아닙니다.'가 통째로 이름 칸에 든 경우
            label, text = m[1], (m[2] + "\n" + text).strip()
        who = speaker(label)
        if who is None:
            if out and len(label) > 60:  # 발언 안에서 ○로 시작한 긴 글
                out[-1]["text"] += "\n" + label + text
            continue
        if text:
            out.append({"no": len(out) + 1, **who, "text": text})
    return out


__all__ = ["CouncilClient", "ExternalApiError", "councils", "find_councils", "plain", "speeches", "speaker"]
