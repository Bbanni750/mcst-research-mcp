"""문예연감 도구: yearbook_info, yearbook_stats, yearbook_search. scripts/load_yearbook.py로 만든 yearbook.duckdb를 읽기 전용으로 쓴다."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import duckdb
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import opendata as od
from . import yearbook as yb
from .ext_tools import _clamp, _guard
from .yearbook_scan_tools import scan_years

BY = {"year": "year", "genre": "genre", "region": "region", "category": "category", "month": "month", "venue": "venue", "operator": "operator", "district": "district", "host": "host", "subgenre": "sub"}
COUNT_NOTE = "문예연감 편람에 실린 건수입니다. 조사에서 찾은 공연·전시·책만 들어 있어 실제 전체와 다를 수 있습니다. KOPIS(티켓 발권 집계)와도 세는 방법이 다릅니다."
RUNS_NOTE = "횟수는 원자료에 적힌 공연 횟수를 더한 값입니다. 해를 넘겨 이어진 공연은 전체 횟수가 적혀 있는 경우가 있습니다."
EARLY = "2007~2009년은 보고서의 공식 건수와 대조하지 않았고, 2007·2008년은 편람의 범위가 달라 이후 해와 이어서 비교하면 안 됩니다."


def source(kind: str | None = None, years: str | None = None) -> dict[str, Any]:
    return {k: v for k, v in {
        "provider": "한국문화예술위원회", "dataset": f"문예연감 편람{f'({kind})' if kind else ''}", "years": years, "link": yb.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 한국문화예술위원회, 『문예연감』 편람{f'({kind}, {years}년)' if kind and years else ''}, {yb.SITE_URL}",
        "license_note": "공공누리 제2유형: 출처를 밝히고 비상업적으로만 쓸 수 있습니다.", "notice": "한국문화예술위원회와 무관한 비공식 도구입니다. 합계는 이 도구가 편람의 줄을 센 값입니다.",
    }.items() if v}


def query(sql: str, args: list[Any]) -> list[tuple[Any, ...]]:
    db = yb.default_db()
    if not db.exists():
        raise ToolError(f"문예연감 자료가 아직 없습니다. {yb.SITE_URL} 의 'PDF 다운로드'에서 연도별 편람(엑셀)을 내려받아 scripts/load_yearbook.py로 적재해 주세요.")
    con = duckdb.connect(str(db), read_only=True, config={"enable_external_access": "false"})
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def conditions(kind: str, y0: int, y1: int, genre: str | None, region: str | None, category: str | None) -> tuple[str, list[Any]]:
    where, args = ["kind = ?", "year BETWEEN ? AND ?"], [kind, y0, y1]
    if (genre or "").strip():
        where.append("(genre = ? OR list_contains(string_split(coalesce(subgenre, ''), ';'), ?))")
        args += [genre.strip()] * 2
    if (region or "").strip():
        r = yb.region(region)
        if r not in yb.SHORT:
            raise ToolError(f"'{region}' 시도를 찾지 못했습니다: {', '.join(yb.SHORT)}")
        where.append("region = ?")
        args.append(r)
    if (category or "").strip():
        where.append("contains(coalesce(category, ''), ?)")
        args.append(category.strip())
    return " AND ".join(where), args


def check(kind: str, start: int | None, end: int | None) -> tuple[int, int]:
    if kind not in yb.KINDS:
        raise ToolError(f"kind는 {', '.join(yb.KINDS)} 중 하나여야 합니다.")
    lo, hi = query("SELECT min(year), max(year) FROM items WHERE kind = ?", [kind])[0]
    b = int(end or start or hi)
    a = int(start or b)
    if not lo <= a <= b <= hi:
        old = [y for y in scan_years() if a <= y <= b]
        raise ToolError(f"{kind} 자료는 {lo}~{hi}년에 있습니다." + (f" {', '.join(map(str, old))}년은 스캔한 책을 옮긴 자료가 따로 있으니 yearbook_scan_search로 찾으세요." if old else ""))
    return a, b


def silent_places(by: str, region: str | None, a: int, w: str, args: list[Any]) -> list[str]:
    """조건에 맞는 기록이 0건이라 표에 나오지 않는 시도·시군구.

    2014년까지는 '전주'와 '전주시'처럼 표기가 섞여 있어 가려낼 수 없다. 그 뒤에 새로 생기거나 다른 시도로 옮긴 곳은
    (미추홀구, 대구 군위군 등) 자료에 처음 나온 해부터만 세고, 옮기기 전의 시도(경북 군위군)로는 세지 않는다.
    """
    got = {tuple(r) for r in query(f"SELECT DISTINCT region, district FROM items WHERE {w}", args)}
    want = yb.region(region) if (region or "").strip() else None
    if by == "region":
        have = {r for r, _ in got}
        return [] if want else [r for r in yb.SHORT if r not in have]
    table = od.region_table()
    now = {(yb.region(table["sido"].get(c[:2], "")), d["name"].split()[0]) for c, d in table["districts"].items()}
    seen = {(r, d): (lo, hi) for r, d, lo, hi in query("SELECT region, district, min(year), max(year) FROM items WHERE counted AND district IS NOT NULL GROUP BY 1, 2", [])}

    def there(place: tuple[str, str]) -> bool:
        lo, hi = seen.get(place, (9999, 0))
        moved = hi < a and any(d == place[1] and r != place[0] and other > hi for (r, d), (other, _) in seen.items())
        return lo <= a and not moved

    return [f"{r} {d}" for r, d in sorted(now, key=lambda x: (yb.SHORT.index(x[0]) if x[0] in yb.SHORT else 99, x[1]))
            if (want is None or r == want) and (r, d) not in got and there((r, d))]


def cautions(kind: str, a: int, b: int) -> list[str]:
    out = [COUNT_NOTE]
    if kind in yb.BREAKS and a <= 2014 < b:
        out.append(yb.BREAKS[kind])
    if kind in yb.BREAKS and a < 2010:
        out.append(EARLY)
    return out


def register(mcp: MCPServer, read_only: Any) -> None:
    @mcp.tool(annotations=read_only)
    async def yearbook_info() -> dict[str, Any]:
        """한국문화예술위원회 『문예연감』 편람에 무엇이 들어 있는지 본다: 종류(공연·전시·단행본·상·행사 등)별 연도와 건수, 나눌 수 있는 장르, 해마다 다른 점, 이용조건."""

        async def run() -> dict[str, Any]:
            k = await asyncio.to_thread(query, "SELECT kind, min(year), max(year), count(*) FROM items GROUP BY 1 ORDER BY 4 DESC", [])
            g = await asyncio.to_thread(query, "SELECT kind, genre, count(*) n FROM items WHERE year >= 2016 AND genre IS NOT NULL AND kind IN ('공연','전시','단행본') GROUP BY 1, 2 ORDER BY 1, n DESC", [])
            c = await asyncio.to_thread(query, "SELECT DISTINCT kind, category FROM items WHERE year >= 2020 AND category IS NOT NULL ORDER BY 1, 2", [])
            return {"kinds": [{"kind": a, "from": x, "to": y, "items": n} for a, x, y, n in k], "genres": {a: [z[1] for z in g if z[0] == a] for a in ("공연", "전시", "단행본")},
                    "categories": {a: [z[1] for z in c if z[0] == a] for a in ("공연", "전시", "단행본")}, "official_check": "2010~2024년의 분야별·공연 장르별 건수가 보고서의 공식 건수와 일치합니다.",
                    "breaks": yb.BREAKS, "scanned": {"years": await asyncio.to_thread(scan_years), "tool": "yearbook_scan_search", "note": "스캔한 옛 문예연감을 글자 인식으로 옮긴 자료. 위 건수에는 들어 있지 않음"}, "cautions": [COUNT_NOTE, EARLY], "source": source()}

        return await _guard(run)

    @mcp.tool(annotations=read_only)
    async def yearbook_stats(kind: str, by: str = "year", start_year: int | None = None, end_year: int | None = None, genre: str | None = None, region: str | None = None,
                             category: str | None = None, measure: str = "count", limit: int = 30) -> dict[str, Any]:
        """『문예연감』 편람에서 공연·전시·문학 단행본의 건수를 센다.

        - kind: 공연 | 전시 | 단행본 | 상 | 행사 | 학술행사 | 번역도서
        - by: year(연도) | genre(장르) | subgenre(공연 세부 장르: 뮤지컬·기악·한국무용 등) | region(시도) | district(시군구) | month(시작한 달) | category(창작초연·재공연, 개인전·단체전) | operator(공공·민간, 2018년부터) | venue(장소) | host(주최·출판사)
        - start_year, end_year: 대상 연도. 비우면 가장 최근 해(by=year이면 2015년부터)
        - genre: 장르로 좁히기. 공연은 국악·양악·연극·무용·혼합 또는 세부 장르(뮤지컬, 오페라, 발레 등), 전시는 회화·사진 등, 단행본은 시·소설 등
        - region: 시도 이름, category: 예 '창작초연', '개인전', '번역'
        - measure: count(건수) | runs(공연 횟수의 합, 공연만)
        - limit: 보일 줄 수(기본 30, 최대 200)
        by=district의 줄에는 region(시도)이 함께 있다. '중구'처럼 여러 시도에 있는 이름은 시도까지 밝힌다. zero는 기록이 0건인 곳이다.
        2014년까지와 2015년부터는 조사 방식이 달라 이어서 비교하면 안 된다. 결과의 cautions를 수치와 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            if by not in BY:
                raise ToolError(f"by는 {', '.join(BY)} 중 하나여야 합니다.")
            if measure not in ("count", "runs") or measure == "runs" and kind != "공연":
                raise ToolError("measure는 count 또는 runs이며, runs는 공연에만 쓸 수 있습니다.")
            a, b = await asyncio.to_thread(check, kind, start_year or (2015 if by == "year" and not end_year else None), end_year or (yb_last(kind) if by == "year" else None))
            w, args = conditions(kind, a, b, genre, region, category)
            w += " AND counted"
            val = "count(*)" if measure == "count" else "coalesce(sum(runs), 0)::BIGINT"
            col = {"month": "CASE WHEN year(start_date) = year THEN month(start_date) END"}.get(by, "x" if by == "subgenre" else BY[by])
            frm = "items, unnest(string_split(subgenre, ';')) t(x)" if by == "subgenre" else "items"
            n = _clamp(limit, 1, 200)
            total = (await asyncio.to_thread(query, f"SELECT {val} FROM items WHERE {w}", args))[0][0]
            place = by == "district"  # '중구'처럼 여러 시도에 있는 이름이 합쳐지지 않게 시도와 함께 묶는다
            got = await asyncio.to_thread(query, f"SELECT {col} k, {val} v{', region r' if place else ''} FROM {frm} WHERE {w} GROUP BY {'1, 3' if place else '1'} ORDER BY " + ("k NULLS LAST" if by in ("year", "month") else "v DESC, r, k" if place else "v DESC, k"), args)
            blank = {"month": "해를 넘겨 이어지거나 날짜 없음"}.get(by, "표시 없음")
            notes, shown = [], got[:n]
            if len(got) > n:
                notes.append(f"{len(got)}개 중 많은 순서로 {n}개만 보였습니다. 나머지 합은 {sum(g[1] for g in got[n:]):,}입니다.")
            if by == "subgenre":
                notes.append("한 공연에 세부 장르가 여러 개면 각각 세므로 합이 전체보다 큽니다.")
            cau = cautions(kind, a, b) + ([RUNS_NOTE] if measure == "runs" else [])
            if kind == "전시" and by == "genre" and a < 2015:
                cau.append("2014년까지 전시 장르는 원자료 표기가 제각각이고 비어 있는 것이 많아 장르별 비교에 알맞지 않습니다.")
            if by == "operator" and a < 2018:
                cau.append("운영 주체(공공·민간)는 2018년부터만 있습니다.")
            if by in ("venue", "host"):
                cau.append("장소·주최 이름은 해마다 표기가 달라 같은 곳이 나뉘어 있을 수 있습니다.")
            out: dict[str, Any] = {"kind": kind, "by": by, "measure": "건수" if measure == "count" else "공연 횟수", "years": f"{a}~{b}" if a != b else str(a),
                                   "filters": {k: v for k, v in {"genre": genre, "region": region, "category": category}.items() if v}, "total": total,
                                   "rows": [{**({"region": g[2] or blank} if place else {}), by: blank if g[0] is None else g[0], "value": g[1]} for g in shown], "cautions": cau}
            if by in ("region", "district"):
                if a >= 2015:
                    out["zero"] = await asyncio.to_thread(silent_places, by, region, a, w, args)
                    if out["zero"]:
                        cau.append(f"zero의 {len(out['zero'])}곳은 조건에 맞는 기록이 0건입니다. 편람에 실린 것이 없다는 뜻이며, 실제로 없었다는 뜻은 아닙니다.")
                else:
                    cau.append("2014년까지는 지역 이름의 표기가 섞여 있어, 기록이 0건인 곳을 따로 알려 주지 못합니다. 표에 없는 곳을 0건이라고 단정하지 마세요.")
            if by == "year" and not genre and not region and not category and measure == "count" and kind in ("공연", "전시", "단행본"):
                off = {y: sum(o[g] for g in ("국악", "양악", "연극", "무용", "혼합")) if kind == "공연" else o[kind] for y, o in yb.OFFICIAL.items()}
                for r in out["rows"]:
                    if r["year"] in off:
                        r["official"] = off[r["year"]]
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = source(kind, out["years"])
            return out

        return await _guard(run)

    @mcp.tool(annotations=read_only)
    async def yearbook_search(kind: str, keyword: str | None = None, start_year: int | None = None, end_year: int | None = None, genre: str | None = None, region: str | None = None,
                              category: str | None = None, venue: str | None = None, rows: int = 20, page: int = 1) -> dict[str, Any]:
        """『문예연감』 편람에서 개별 공연·전시·책·상·행사를 찾는다(제목, 단체·작가, 기간, 장소).

        - kind: 공연 | 전시 | 단행본 | 상 | 행사 | 학술행사 | 번역도서
        - keyword: 제목·부제·단체·작가·주최·행사명에 들어 있는 낱말. 띄어 쓰면 모두 들어 있는 것만
        - start_year, end_year: 대상 연도. 둘 다 비우면 모든 해
        - genre, region, category: yearbook_stats와 같음. venue: 장소 이름 일부
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        기록에 없다고 해서 그 공연·전시가 없었다고 말하지 않는다. 건수만 필요하면 yearbook_stats를 쓴다.
        """

        async def run() -> dict[str, Any]:
            if start_year or end_year:
                a, b = await asyncio.to_thread(check, kind, start_year or end_year, end_year or yb_last(kind))
            else:
                await asyncio.to_thread(check, kind, None, None)
                a, b = 1900, 2999
            w, args = conditions(kind, a, b, genre, region, category)
            for word in (keyword or "").split():
                w += " AND contains(lower(concat_ws(' ', title, subtitle, people, host, event)), lower(?))"
                args.append(word)
            if (venue or "").strip():
                w += " AND contains(replace(concat_ws(' ', venue, hall), ' ', ''), ?)"
                args.append(venue.replace(" ", ""))
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            total = (await asyncio.to_thread(query, f"SELECT count(*) FROM items WHERE {w}", args))[0][0]
            cols = ("year", "title", "subtitle", "genre", "subgenre", "category", "people", "start_date", "end_date", "runs", "host", "region", "district", "venue", "hall", "event", "note")
            got = await asyncio.to_thread(query, f"SELECT {', '.join(cols)} FROM items WHERE {w} ORDER BY year DESC, start_date DESC NULLS LAST, title LIMIT {size} OFFSET {(pg - 1) * size}", args)
            items = [{k: (str(v) if k.endswith("_date") else int(v) if k == "runs" else v[:200] if isinstance(v, str) else v) for k, v in zip(cols, r) if v is not None} for r in got]
            out: dict[str, Any] = {"kind": kind, "matched": total, "page": pg, "items": items, "cautions": [COUNT_NOTE]}
            if not items:
                out["note"] = "맞는 기록이 없습니다. 낱말을 줄이거나 연도를 넓혀 보세요. 편람에 없다고 해서 열리지 않았다는 뜻은 아닙니다."
            elif total > pg * size:
                out["note"] = f"{total:,}건 중 {len(items)}건을 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = source(kind, None if a == 1900 else f"{a}~{b}" if a != b else str(a))
            return out

        return await _guard(run)


def yb_last(kind: str) -> int | None:
    return query("SELECT max(year) FROM items WHERE kind = ?", [kind])[0][0]
