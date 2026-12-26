"""스캔본 문예연감 도구: yearbook_scan_search. scripts/load_yearbook_scan.py로 만든 yearbook_scan.duckdb를 읽기 전용으로 쓴다."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import duckdb
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import yearbook as yb
from . import yearbook_scan as ys
from .ext_tools import _clamp, _guard

BY = {"field": "field", "section": "field || ' > ' || section", "month": "month", "region": "region"}
OCR_NOTE = "스캔한 책을 글자 인식 프로그램으로 옮긴 자료라 틀린 글자가 있습니다. check에 적힌 칸은 특히 자신 없는 칸입니다. 글이나 보고서에 쓰기 전에 책의 해당 쪽(page)을 확인하세요."
ROW_NOTE = "줄 수는 편람에 적힌 줄을 옮긴 수이며 공식 공연·전시·출판 건수가 아닙니다. 해마다 싣는 기준이 다르고 2007년 이후 자료(yearbook_stats)와 이어서 비교하면 안 됩니다."


def query(sql: str, args: list[Any]) -> list[tuple[Any, ...]]:
    db = ys.scan_db()
    if not db.exists():
        raise ToolError("스캔본 문예연감을 옮긴 자료가 아직 없습니다. 옮긴 엑셀을 scripts/load_yearbook_scan.py로 넣어 주세요. 2007년 이후 자료는 yearbook_search로 봅니다.")
    con = duckdb.connect(str(db), read_only=True, config={"enable_external_access": "false"})
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def scan_years() -> list[int]:
    return [r[0] for r in query("SELECT year FROM meta ORDER BY 1", [])] if ys.scan_db().exists() else []


def source(years: list[int]) -> dict[str, Any]:
    y = ", ".join(map(str, years))
    return {"provider": "한국문화예술위원회", "dataset": f"문예연감 {y}년도판 편람(스캔본을 글자 인식으로 옮긴 자료)", "years": y, "link": yb.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "citation": f"출처: 한국문화예술위원회, 『문예연감』 {y}년도판 편람, {yb.SITE_URL} (스캔본을 글자 인식으로 옮긴 비공식 자료)",
            "license_note": "공공누리 제2유형: 출처를 밝히고 비상업적으로만 쓸 수 있습니다.", "notice": "한국문화예술위원회와 무관한 비공식 도구입니다."}


def register(mcp: MCPServer, read_only: Any) -> None:
    @mcp.tool(annotations=read_only)
    async def yearbook_scan_search(keyword: str | None = None, field: str | None = None, section: str | None = None, venue: str | None = None, region: str | None = None, month: int | None = None,
                                   year: int | None = None, count_by: str | None = None, similar: bool = True, rows: int = 20, page: int = 1) -> dict[str, Any]:
        """옛 『문예연감』(2006년도판까지, 스캔한 책)의 편람을 글자 인식으로 옮긴 자료에서 공연·전시·책·음반·수상 기록을 찾는다. 지금은 2005년도판이 들어 있다.

        - keyword: 제목·사람·단체·내용에 들어 있는 낱말. 띄어 쓰면 모두 들어 있는 것만
        - field: 문학 | 시각예술 | 국악 | 양악 | 연극 | 무용
        - section: 책 안의 목록 이름 일부(예: 뮤지컬, 단행본, 해외공연, 음반). 이름은 count_by="section"으로 본다
        - venue: 장소 이름 일부, month: 시작한 달(1~12)
        - region: 시도 이름. 원본에 지역이 적힌 목록만 찾아지며 '경상도'처럼 묶인 목록도 함께 나온다. 연극과 문학은 지역이 적혀 있지 않다
        - year: 해(비우면 모두), count_by: field | section | month | region을 적으면 기록 대신 편람에 적힌 줄 수를 센다
        - similar: 네 글자 이상 낱말에서 한 글자만 다르게 읽힌 기록도 함께 찾는다(match가 '비슷함')
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        글자 인식 자료라는 점과 cautions를 반드시 함께 알린다. 2007년 이후는 yearbook_search를 쓴다.
        """

        async def run() -> dict[str, Any]:
            meta = {r[0]: r[1] for r in await asyncio.to_thread(query, "SELECT year, accuracy FROM meta ORDER BY 1", [])}
            if year and year not in meta:
                raise ToolError(f"{year}년도판은 없습니다. 옮겨 둔 해: {', '.join(map(str, meta))}. 2007년 이후는 yearbook_search로 찾으세요.")
            if field and field not in ys.FIELDS:
                raise ToolError(f"field는 {', '.join(ys.FIELDS)} 중 하나여야 합니다.")
            if count_by and count_by not in BY:
                raise ToolError(f"count_by는 {', '.join(BY)} 중 하나여야 합니다.")
            if month and not 1 <= month <= 12:
                raise ToolError("month는 1~12입니다.")
            where, args = ["true"], []
            for col, v in (("year", year), ("field", field), ("month", month)):
                if v:
                    where.append(f"{col} = ?")
                    args.append(v)
            if (section or "").strip():
                where.append("contains(replace(section, ' ', ''), ?)")
                args.append(section.replace(" ", ""))
            if (region or "").strip():
                r = yb.region(region)
                if r not in yb.SHORT:
                    raise ToolError(f"'{region}' 시도를 찾지 못했습니다: {', '.join(yb.SHORT)}")
                where.append("list_contains(string_split(region, ' '), ?)")
                args.append(r)
            words = [("flat", w) for x in (keyword or "").split() if (w := ys.flat(x))] + ([("venue_flat", w)] if (w := ys.flat(venue)) else [])
            if (keyword or "").strip() and not any(c == "flat" for c, _ in words) or (venue or "").strip() and not any(c == "venue_flat" for c, _ in words):
                raise ToolError("찾을 낱말에 글자나 숫자를 넣어 주세요.")
            exact, ex_args = [], []
            for c, w in words:
                exact.append(f"contains({c}, ?)")
                ex_args.append(w)
                if similar and 4 <= len(w) <= 40:  # 잘못 읽힌 글자는 확인할 칸에만 있으므로, 그런 줄에서만 비슷한 것을 찾는다
                    where.append(f"(contains({c}, ?) OR flagged IS NOT NULL AND regexp_matches({c}, ?))")
                    args += [w, ys.near(w)]
                else:
                    where.append(f"contains({c}, ?)")
                    args.append(w)
            hit = " AND ".join(exact) or "true"
            base = " AND ".join(where)
            total, same = (await asyncio.to_thread(query, f"SELECT count(*), count(*) FILTER ({hit}) FROM scan WHERE {base}", ex_args + args))[0]
            used = [year] if year else list(meta)
            out: dict[str, Any] = {"years": used, "matched": total}
            if total != same:
                out["matched_exact"], out["matched_similar"] = same, total - same
            notes = []
            if count_by:
                n = _clamp(rows if rows != 20 else 100, 1, 200)
                got = await asyncio.to_thread(query, f"SELECT {BY[count_by]} k, count(*) v FROM scan WHERE {base} GROUP BY 1 ORDER BY " + ("k NULLS LAST" if count_by == "month" else "v DESC, k NULLS LAST"), args)
                out["rows"] = [{count_by: k if k is not None else "원본에 없음", "lines": v} for k, v in got[:n]]
                if count_by == "region":
                    notes.append("'부산 대구 울산 경북 경남'처럼 여러 시도가 함께 나오는 것은 책이 '경상도'로 묶어 실은 목록이라 시도별로 나눌 수 없습니다.")
                if len(got) > n:
                    notes.append(f"{len(got)}개 중 {n}개만 보였습니다.")
            else:
                size, pg = _clamp(rows, 1, 100), max(1, int(page))
                got = await asyncio.to_thread(query, f"SELECT year, field, section, page, cells, flagged, raw_date, ({hit}) h FROM scan WHERE {base} ORDER BY h DESC, year DESC, page, rowid LIMIT {size} OFFSET {(pg - 1) * size}", ex_args + args)
                items = []
                for y, f, s, p, c, fl, raw, h in got:
                    it: dict[str, Any] = {"year": y, "field": f, "section": s, "page": p, "record": {k: v[:600] + ("…" if len(v) > 600 else "") for k, v in json.loads(c).items()}}
                    if fl:
                        it["check"] = fl.split(";")
                    if raw:
                        it["date_first_read"] = raw
                    if not h:
                        it["match"] = "비슷함"
                    items.append(it)
                out |= {"page": pg, "items": items}
                if not items:
                    notes.append("맞는 기록이 없습니다. 글자가 잘못 읽혔을 수 있으니 낱말을 짧게 나누거나 다른 낱말로 찾아 보세요. 편람에 없다고 해서 열리지 않았다는 뜻은 아닙니다.")
                elif total > pg * size:
                    notes.append(f"{total:,}줄 중 {len(items)}줄을 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["cautions"] = [OCR_NOTE, ROW_NOTE]
            out["accuracy"] = {str(y): meta[y] for y in used if meta[y]}
            out["source"] = source(used)
            return out

        return await _guard(run)
