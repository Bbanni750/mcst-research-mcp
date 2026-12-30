"""library_search(전국 도서관 찾기·세기), library_records(국립중앙도서관 서지 정보의 종류별 건수).

실제 호출로 확인한 것(2026-12-30): 요청 인자는 쪽 번호와 줄 수뿐이라 이름·지역·종류로 거를 수 없고 한 번에 20줄까지만 온다.
그래서 도서관 목록은 통째로 받아 여기서 거르고, 책은 찾을 수 없어 건수만 본다. 주소·위도·경도 칸은 비어 있다.
작은도서관의 전화 칸에 개인 휴대전화가 섞여 있어 01로 시작하는 번호는 받자마자 버린다(저장소에도 남지 않는다).
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import opendata as od
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .region_tools import source

LIBRARY, BOOKS = "도서관 정보", "서지 정보"
P_LIBRARY, P_BOOKS = "1371029/LibraryInformationService/getLibraryList", "1371029/BookInformationService_v2/"
KINDS = {"작은도서관": "작은도서관", "공공": "공공도서관", "전문․특수": "전문·특수도서관", "초등학교도서관": "초등학교", "중학교도서관": "중학교", "고등학교 도서관": "고등학교", "대학": "대학도서관", "국립중앙도서관": "국립도서관"}
RECORDS = {"도서": "getbookList_v2", "비도서": "getNonbookList_v2", "전자책": "getElectronicBookList_v2", "전자저널 기사": "getElectronicJournalList_v2", "멀티미디어": "getMultimediaList_v2"}
# 도서관부호의 둘째 자리(권역)와 전화 지역번호가 서로 맞을 때만 시도를 짐작한다
AREA = {"1": {"*": "서울"}, "5": {"*": "세종"}, "2": {"051": "부산", "053": "대구", "032": "인천", "062": "광주"}, "3": {"042": "대전", "052": "울산"},
        "4": {"02": "경기", "031": "경기", "032": "경기", "033": "강원", "043": "충북", "041": "충남", "063": "전북", "061": "전남", "062": "전남", "054": "경북", "053": "경북", "055": "경남", "064": "제주"}}
REGIONS = ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주")
NOTES = ["도서관부호를 받은 곳의 목록이라 전국의 모든 도서관이 아닙니다. 공공도서관의 공식 수와 이용자는 culture_facilities(총람)로 봅니다.",
         "원자료에 주소가 없습니다. region은 도서관부호와 전화 지역번호로 짐작한 값이고, 알 수 없는 곳이 약 20%라 지역끼리 수를 견주는 데는 알맞지 않습니다.",
         "문 연 해, 쉬는 날, 여는 시간은 적지 않은 곳이 많고 바뀌었을 수 있습니다. 문 연 해로 센 수는 실제보다 적습니다."]


def guess_region(code: str, tel: str) -> str:
    m = re.match(r"\D*(02|0[3-6]\d)", tel or "")
    a = m[1] if m else None
    t = AREA.get(code[1:2], {})
    r = t.get("*") or t.get(a or "", "")
    return "" if (r == "서울" and a not in (None, "02")) or (r == "세종" and a not in (None, "044")) else r


def clean_phone(t: str) -> str:
    t = re.sub(r"[^\d-]", "", t or "")
    return t if re.fullmatch(r"(02|0[3-6]\d|070)-?\d{3,4}-?\d{4}|1\d{3}-?\d{4}", t) else ""


def clean_url(u: str) -> str:
    u = (u or "").strip()
    if not re.match(r"https?://", u, re.I):
        u = "http://" + u if re.match(r"[\w-]+(\.[\w-]+)+", u) else ""
    return u if re.fullmatch(r"https?://[^\s\"'<>]+", u, re.I) and not re.search(r"(?<!\d)01\d{8,9}(?!\d)", u) else ""


def clean_text(t: str) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return "" if re.search(r"01\d[- .]?\d{3,4}[- .]?\d{4}", t) else t[:80]


def is_junk(name: str) -> bool:
    """이름이 기호뿐이거나 시험용으로 넣은 줄"""
    return not re.search(r"[가-힣A-Za-z0-9]", name) or bool(re.search(r"test$", name, re.I))


def tidy(r: dict[str, Any]) -> dict[str, Any]:
    g = lambda k: str(r.get(k) or "").strip()  # noqa: E731
    code, tel, y, kind = g("LIBRARY_ID"), g("FOAF_phone"), g("NLON_openingYear"), g("NLON_libraryType")
    return {"id": code, "name": clean_text(g("RDFS_label")), "kind": KINDS.get(kind, kind), "region": guess_region(code, tel), "phone": clean_phone(tel), "homepage": clean_url(g("FOAF_homepage")),
            "opened": int(y) if y.isdigit() and 1880 <= int(y) <= date.today().year else None, "summer_hours": clean_text(g("NLON_summerOpenTime")), "winter_hours": clean_text(g("NLON_winterOpenTime")), "closed_days": clean_text(g("NLON_dateOfClosed"))}


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def library_search(name: str | None = None, region: str | None = None, kind: str | None = None, opened_from: int | None = None, opened_to: int | None = None, by: str | None = None, limit: int = 30) -> dict[str, Any]:
        """전국의 도서관을 이름·종류·지역으로 찾거나 센다(국립중앙도서관 도서관 정보, 약 1만 4천 곳. 작은도서관·학교·대학·전문도서관 포함).

        - name: 도서관 이름의 일부(예 '만화', '어린이')
        - region: 시도(예 '전북'). 짐작한 값이라 빠지는 곳이 있다. 지역을 모르는 곳만 보려면 '모름'
        - kind: 작은도서관 | 공공도서관 | 전문·특수도서관 | 대학도서관 | 초등학교 | 중학교 | 고등학교 | 국립도서관
        - opened_from, opened_to: 문 연 해의 범위. 쓰면 문 연 해가 적힌 곳만 나온다
        - by: 비우면 목록. kind(종류별) | region(시도별) | opened(문 연 해별)로 묶으면 수
        - limit: 목록에서 보일 수(기본 30, 최대 200)
        처음 부를 때는 전체를 받느라 1분 가까이 걸릴 수 있다. 공공도서관의 공식 수·이용자·예산은 culture_facilities를 쓴다. cautions를 함께 밝힌다.
        """

        async def run() -> dict[str, Any]:
            if by not in (None, "kind", "region", "opened"):
                raise ToolError("by는 kind, region, opened 중 하나이거나 비웁니다.")
            k = None
            if kind:
                v = re.sub(r"[\s·․ㆍ,/]", "", kind)
                k = next((n for n in KINDS.values() if v == n.replace("·", "")), None) or {"공공": "공공도서관", "대학": "대학도서관", "전문": "전문·특수도서관", "전문도서관": "전문·특수도서관", "특수도서관": "전문·특수도서관", "국립중앙도서관": "국립도서관"}.get(v.removesuffix("도서관") if v.endswith("학교도서관") else v)
                k = k or next((n for n in KINDS.values() if v.removesuffix("도서관") == n), None)
                if k is None:
                    raise ToolError(f"kind는 {', '.join(KINDS.values())} 중 하나입니다.")
            r = None
            if region:
                s = od.short(region)
                r = "" if s == "모름" else next((n for n in REGIONS if s.startswith(n)), None)
                if r is None:
                    raise ToolError(f"'{region}' 시도를 찾지 못했습니다. 쓸 수 있는 이름: {', '.join(REGIONS)}, 모름. 시군구로는 찾을 수 없으니 name에 지역 이름을 적어 보세요.")
            if opened_from and opened_to and opened_from > opened_to:
                raise ToolError("opened_from이 opened_to보다 늦습니다.")
            got = await get_ext_client("opendata").every_page(LIBRARY, P_LIBRARY, tidy)
            q = "".join((name or "").split()).lower()
            rows = [x for x in got["items"] if not is_junk(x["name"]) and (k is None or x["kind"] == k) and (r is None or x["region"] == r) and (not q or q in "".join(x["name"].split()).lower())]
            unknown_year = sum(x["opened"] is None for x in rows)
            if opened_from or opened_to:
                rows = [x for x in rows if x["opened"] and (opened_from or 0) <= x["opened"] <= (opened_to or 9999)]
            out: dict[str, Any] = {"name": name, "region": region, "kind": k, "matched": len(rows)}
            if by:
                c = Counter(x[by] for x in rows)
                order = sorted(((g, n) for g, n in c.items() if g not in (None, "")), key=(lambda z: z[0]) if by == "opened" else (lambda z: (-z[1], z[0])))
                out["groups"] = [{by: g, "libraries": n} for g, n in order]
                if by != "kind":
                    out["unknown"] = c.get(None, 0) + c.get("", 0)
            else:
                n = _clamp(limit, 1, 200)
                out["libraries"] = [{f: v for f, v in x.items() if v not in (None, "")} for x in sorted(rows, key=lambda x: x["name"])[:n]]
                if len(rows) > n:
                    out["note"] = f"{len(rows)}곳 중 이름 순서로 {n}곳만 보였습니다."
            if opened_from or opened_to:
                out["excluded_without_year"] = unknown_year
            if not rows:
                out["note"] = "맞는 도서관이 없습니다. 이름을 짧게 하거나 조건을 넓혀 보세요. 지역을 짐작하지 못한 곳은 region을 쓰면 빠집니다."
            out["cautions"] = NOTES
            out["source"] = source(LIBRARY, "도서관 목록")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def library_records() -> dict[str, Any]:
        """국립중앙도서관 서지 정보(책·자료의 제목과 지은이 등을 적은 기록)가 종류마다 몇 건인지 본다. 도서·비도서·전자책·전자저널 기사·멀티미디어.

        기관의 API가 제목·지은이·연도·주제로 찾는 기능을 주지 않아 책은 찾을 수 없고 지금의 전체 건수만 알 수 있다. 소장한 책의 수(권)와 다르다.
        """

        async def run() -> dict[str, Any]:
            client = get_ext_client("opendata")
            counts = {}
            for label, op in RECORDS.items():
                counts[label] = (await client.first_page(BOOKS, P_BOOKS + op))["total"]
            return {"records": counts, "unit": "건", "cautions": ["기록의 수라서 소장 권수와 다르고, 전자저널은 기사 한 편이 한 건입니다.", "지난 시점의 건수는 알 수 없습니다. 책을 찾으려면 국립중앙도서관 누리집(https://www.nl.go.kr)을 씁니다."], "source": source(BOOKS, "종류별 건수")}

        return await _guard(run)
