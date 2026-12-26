"""한국은행 경제통계시스템(ECOS) 전체 통계 도구: econ_search → econ_describe → econ_get_data. 키는 ECOS_API_KEY.

통계표 이름은 data/ecos_catalog.json(scripts/build_open_catalogs.py로 만듦)에 있고, 항목과 기간은 부를 때마다 한국은행에서 받는다.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import ecos
from .catalogs import rank
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

CYCLES = {"A": "연", "S": "반기", "Q": "분기", "M": "월", "SM": "반월", "D": "일"}
FORMATS = {"A": "2024", "S": "2024S1", "Q": "2024Q1", "M": "202401", "SM": "202401S1", "D": "20240101"}
PATTERNS = {"A": r"\d{4}", "S": r"\d{4}S[12]", "Q": r"\d{4}Q[1-4]", "M": r"\d{4}(0[1-9]|1[0-2])", "SM": r"\d{4}(0[1-9]|1[0-2])S[12]", "D": r"\d{4}(0[1-9]|1[0-2])([0-2]\d|3[01])"}
FIRST = {"A": "", "S": "S1", "Q": "Q1", "M": "01", "SM": "01S1", "D": "0101"}
LAST = {"A": "", "S": "S2", "Q": "Q4", "M": "12", "SM": "12S2", "D": "1231"}
UNIT_NOTE = "단위는 줄마다 unit에 있습니다. 비어 있으면 통계표 이름과 항목 이름에서 확인하고 단정하지 않습니다."


def econ_source(t: dict[str, Any]) -> dict[str, Any]:
    made = f"(작성기관: {t['org']})" if t["org"] else ""
    return {"provider": "한국은행 경제통계시스템(ECOS)", "dataset": t["name"], "table_id": t["id"], "link": ecos.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "citation": f"출처: 한국은행 경제통계시스템(ECOS), {t['name']}{made}, {ecos.SITE_URL}", "license_note": "출처를 밝힙니다. 다른 기관이 작성한 통계는 그 기관의 이용조건도 확인합니다.",
            "notice": "한국은행과 무관한 비공식 도구입니다. 수치는 ECOS Open API 응답을 옮긴 것입니다."}


def _need(table: str) -> dict[str, Any]:
    if t := ecos.find(table):
        return t
    near = ", ".join(f"{h['id']} {h['name']}" for h in rank(table, ecos.catalog()["tables"])[:5])
    raise ToolError(f"'{table}' 통계표를 찾지 못했습니다. econ_search로 찾아 주세요." + (f" 비슷한 통계표: {near}" if near else ""))


def period(value: Any, cycle: str, end: bool = False) -> str:
    """'2024', '2024-01', '2024-01-01', '2024년 1분기', '2024Q1' → 그 주기의 표기. 연도만 쓰면 그해 처음이나 끝"""
    raw = re.sub(r"[\s.\-/]", "", str(value)).upper()
    raw = re.sub(r"년", "", raw).replace("상반기", "S1").replace("하반기", "S2")
    raw = re.sub(r"([1-4])/?분기", r"Q\1", raw)
    if re.fullmatch(r"\d{4}", raw):
        raw += (LAST if end else FIRST)[cycle]
    if cycle == "D" and re.fullmatch(r"\d{6}", raw):
        raw += "31" if end else "01"
    if not re.fullmatch(PATTERNS[cycle], raw):
        raise ToolError(f"{CYCLES[cycle]} 자료의 기간은 '{FORMATS[cycle]}'처럼 씁니다(받은 값: {value}). 연도만 써도 됩니다.")
    return raw


def groups_of(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """항목 목록을 나눔 기준별로 묶는다: [{name, items: {code: {name, parent, unit, cycles: {A: (처음, 끝)}}}}]"""
    out: dict[str, dict[str, Any]] = {}
    for r in items:
        g = out.setdefault(str(r["GRP_CODE"]), {"code": str(r["GRP_CODE"]), "name": (r["GRP_NAME"] or "").strip(), "items": {}})
        i = g["items"].setdefault(str(r["ITEM_CODE"]), {"name": (r["ITEM_NAME"] or "").strip(), "parent": (r["P_ITEM_NAME"] or "").strip(), "unit": (r["UNIT_NAME"] or "").strip(), "cycles": {}})
        i["cycles"][str(r["CYCLE"])] = (str(r["START_TIME"]), str(r["END_TIME"]))
    return [out[k] for k in sorted(out, key=lambda k: (len(k), k))]


def empty_note(t: dict[str, Any]) -> str:
    return f"한국은행이 {t['id']} '{t['name']}'의 자료를 주지 않습니다(통계표 목록에는 있으나 항목이 비어 있음). econ_search로 비슷한 통계표를 찾아보세요."


def cycles_of(groups: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    span: dict[str, tuple[str, str]] = {}
    for i in (groups[0]["items"].values() if groups else ()):
        for c, (a, b) in i["cycles"].items():
            old = span.get(c, (a, b))
            span[c] = (min(old[0], a), max(old[1], b))
    return dict(sorted(span.items(), key=lambda z: list(CYCLES).index(z[0]) if z[0] in CYCLES else 9))


def pick(groups: list[dict[str, Any]], wanted: list[str]) -> list[set[str]]:
    """적은 이름이나 코드를 나눔 기준마다 코드 모음으로 바꾼다. 비어 있는 모음은 '모두'"""
    got: list[set[str]] = [set() for _ in groups]
    norm = lambda s: re.sub(r"\s", "", str(s)).lower()  # noqa: E731
    for w in wanted:
        k = norm(w)
        for test in (lambda c, i: norm(c) == k, lambda c, i: norm(i["name"]) == k, lambda c, i: k in norm(i["name"])):
            hits = [(n, c) for n, g in enumerate(groups) for c, i in g["items"].items() if test(c, i)]
            if hits:
                break
        if not hits:
            raise ToolError(f"'{w}' 항목이 없습니다. econ_describe(table, keyword)로 항목 이름을 확인해 주세요.")
        if len({n for n, _ in hits}) > 1 or len(hits) > 30:
            shown = ", ".join(f"{groups[n]['items'][c]['name']}({c})" for n, c in hits[:12])
            raise ToolError(f"'{w}'에 맞는 항목이 {len(hits)}개라 하나로 정할 수 없습니다. 코드로 적어 주세요: {shown}")
        for n, c in hits:
            got[n].add(c)
    return got


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def econ_search(keyword: str | None = None, limit: int = 20) -> dict[str, Any]:
        """한국은행 경제통계시스템(ECOS)의 통계표 636개에서 맞는 것을 찾는다. 물가·소비자동향·서비스업 생산·국민계정·환율·국제수지·고용 같은 경제 배경 자료를 물으면 먼저 쓴다.

        - keyword: 찾을 말(예 '소비자물가', '소비자동향', '서비스업 생산', '여행수지'). 띄어 쓴 말이 모두 들어 있는 것만. 비우면 분야별 개수
        - limit: 최대 결과 수(기본 20, 최대 100)
        콘텐츠 분야 서비스 무역은 content_service_trade가 더 알맞다. 결과의 table을 econ_describe에 넣어 항목과 기간을 확인한 뒤 econ_get_data로 수치를 받는다.
        """

        async def run() -> dict[str, Any]:
            cat = ecos.catalog()
            if not (keyword or "").strip():
                return {"total_tables": len(cat["tables"]), "categories": dict(Counter(t["path"].split(" > ")[0] for t in cat["tables"]).most_common()), "catalog_built": cat["built"]}
            hits, n = rank(keyword or "", cat["tables"]), _clamp(limit, 1, 100)
            out: dict[str, Any] = {"keyword": keyword, "matched": len(hits), "tables": [{"table": t["id"], "name": t["name"], "path": t["path"], "main_cycle": CYCLES.get(t["cycle"], t["cycle"]), "org": t["org"] or None} for t in hits[:n]]}
            if not hits:
                out["note"] = "이름에 맞는 통계표가 없습니다. 더 짧은 말로 찾아보세요. 세부 항목(예 '숙박', '오락')은 통계표 이름에 없으므로, 큰 통계표를 찾은 뒤 econ_describe(table, keyword)로 찾습니다."
            elif len(hits) > n:
                out["note"] = f"{len(hits)}개 중 앞 {n}개만 보였습니다."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def econ_describe(table: str, keyword: str | None = None, limit: int = 60) -> dict[str, Any]:
        """한국은행 통계표 하나의 항목(이름과 코드), 주기, 있는 기간을 본다.

        - table: econ_search 결과의 통계표 번호(예 '901Y009'=소비자물가지수)
        - keyword: 항목 이름으로 거르기(예 '오락', '숙박'). 항목이 많은 통계표에서 쓴다
        - limit: 나눔 기준마다 보일 항목 수(기본 60, 최대 300)
        """

        async def run() -> dict[str, Any]:
            t, n = _need(table), _clamp(limit, 1, 300)
            groups = groups_of(await get_ext_client("ecos").items(t["id"]))
            k = re.sub(r"\s", "", keyword or "").lower()
            shown = []
            for g in groups:
                hit = [{"code": c, "name": i["name"], "parent": i["parent"] or None, "unit": i["unit"] or None} for c, i in g["items"].items() if k in re.sub(r"\s", "", i["name"]).lower()]
                shown.append({"group": g["name"], "total": len(g["items"]), "matched": len(hit), "items": hit[:n]})
            return {"table": t["id"], "name": t["name"], "path": t["path"], "cycles": [{"cycle": c, "name": CYCLES.get(c, c), "from": a, "to": b} for c, (a, b) in cycles_of(groups).items()], "groups": shown,
                    "unit_note": UNIT_NOTE, "source": econ_source(t), "next_step": "econ_get_data(table, items=[항목 이름이나 코드], cycle, start, end)로 수치를 받습니다." if groups else empty_note(t)}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def econ_get_data(table: str, items: list[str] | None = None, cycle: str | None = None, start: str | None = None, end: str | None = None, rows: int = 200, page: int = 1) -> dict[str, Any]:
        """한국은행 통계표의 수치를 받는다(인증키 ECOS_API_KEY).

        - table: 통계표 번호(예 '901Y009'=소비자물가지수, '511Y002'=소비자동향조사)
        - items: 항목 이름이나 코드 목록(예 ['총지수', '오락 및 문화']). 나눔 기준이 둘이면 함께 적는다(예 ['여행비지출전망CSI', '전체']). 비우면 모든 항목
        - cycle: 연 | 반기 | 분기 | 월 | 일(또는 A·S·Q·M·D). 비우면 그 통계표에 있는 주기 중 가장 긴 것
        - start, end: 기간(예 '2020', '2024-01', '2024Q1'). 비우면 가장 새 자료에서 거슬러 10년(월은 2년, 일은 석 달)
        - rows: 한 쪽 줄 수(기본 200, 최대 1000), page: 쪽 번호
        지수의 기준연도(예 2020=100)와 원계열·계절조정, 명목·실질을 구분해 밝힌다. 서로 다른 통계표의 값을 이어 붙이지 않는다.
        """

        async def run() -> dict[str, Any]:
            t, client = _need(table), get_ext_client("ecos")
            groups = groups_of(await client.items(t["id"]))
            span = cycles_of(groups)
            if not span:
                raise ToolError(empty_note(t))
            c = {v: k for k, v in CYCLES.items()}.get(str(cycle or "").strip(), str(cycle or "").strip().upper()) or next(iter(span))
            if c not in span or c not in CYCLES:
                raise ToolError(f"{t['id']}에는 '{cycle}' 자료가 없습니다. 있는 주기: " + ", ".join(CYCLES.get(x, x) for x in span))
            sets = pick(groups, [str(x) for x in items or [] if str(x).strip()])
            z = period(end, c, True) if end else span[c][1]
            if start:
                a = period(start, c)
            else:
                back = {"M": 2, "SM": 2, "D": 0}.get(c, 9)
                a = str(int(z[:4]) - back) + z[4:] if back else str(int(z[:4]) - (int(z[4:6]) <= 3)) + f"{(int(z[4:6]) - 4) % 12 + 1:02d}" + "01"
            if a > z:
                raise ToolError("start가 end보다 늦습니다.")
            # 한 기준에서 하나만 고른 것은 기관에 넘겨 거르고, 여러 개 고른 것은 받은 뒤에 거른다
            path = [next(iter(s)) if len(s) == 1 else "?" for s in sets]
            while path and path[-1] == "?":
                path.pop()
            got = await client.data(t["id"], c, a, z, path)
            hit = [r for r in got["rows"] if all(not s or str(r.get(f"ITEM_CODE{n}") or "") in s for n, s in enumerate(sets, 1))]
            size, pg = _clamp(rows, 1, 1000), max(1, int(page))
            part = [{"period": r["TIME"], **{f"item{n}": (r.get(f"ITEM_NAME{n}") or "").strip() for n in range(1, 5) if r.get(f"ITEM_NAME{n}")}, "value": ecos.number(r["DATA_VALUE"]), "unit": (r.get("UNIT_NAME") or "").strip() or None}
                    for r in hit[(pg - 1) * size: pg * size]]
            out: dict[str, Any] = {"table": t["id"], "name": t["name"], "cycle": CYCLES[c], "from": a, "to": z, "available": {"from": span[c][0], "to": span[c][1]}, "groups": [g["name"] for g in groups], "matched": len(hit), "page": pg, "rows": part, "unit_note": UNIT_NOTE}
            notes = []
            if len(got["rows"]) < got["total"]:
                notes.append(f"자료가 {got['total']:,}줄이라 앞 {len(got['rows']):,}줄만 읽었습니다. items나 기간을 좁혀야 빠짐이 없습니다.")
            if not hit:
                notes.append("조건에 맞는 자료가 없습니다. available의 기간과 econ_describe의 항목을 확인해 주세요.")
            elif len(hit) > pg * size:
                notes.append(f"{len(hit):,}줄 중 {len(part)}줄입니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = econ_source(t)
            return out

        return await _guard(run)
