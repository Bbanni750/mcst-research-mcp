"""culture_facilities(전국문화기반시설총람), sports_fund(국민체육진흥기금), airport_passengers(공항 시간대별 탑승객)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import opendata as od
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .extbase import to_number
from .region_tools import day, source

NEWEST = 2025  # 확인한 가장 새 총람(2026-12-26). 더 새 해가 있으면 먼저 쓴다
MAIN = {  # 묶어 볼 때 기본으로 더하는 항목
    "문학관": ("fyerVstNope", "operNope", "clctnDataNocs"), "박물관": ("fyerVwngNope", "empCnt", "clctnDataNocs"), "미술관": ("fyerVwngNope", "empCnt", "clctnDataNocs"),
    "문예회관": ("tlusCnt", "empCnt", "pbprNmdy", "totlOpct"), "국립도서관": ("ctmrCnt", "empCnnmCnt", "clctnBkDataCnt"), "공공도서관": ("ctmrCnt", "empCnnmCnt", "clctnBkDataCnt", "bgtAmt"),
    "생활문화센터": ("fyerCtmrCnt", "operNope", "tlbdAmt"), "지방문화원": ("fyerPrtnCnt", "operNope", "tlbdAmt"), "문화의집": ("fyerCtmrCnt", "operNope", "tlbdAmt"), "지역문화재단": ("empCnt", "tlbdAmt", "totlBizNocs"),
}
OWNER = {"문학관": "ntpbSprtnNm", "박물관": "fndnMnbdNm", "미술관": "fndnMnbdNm", "문예회관": "clcnErctMnbdNm", "국립도서관": "lbrryFndnMnbdNm", "공공도서관": "lbrryFndnMnbdNm"}
FACILITY_NOTES = ["총람은 발간연도보다 한 해 앞선 연말 기준입니다. 결과의 base_year(기준연도)를 밝힙니다.", "시설이 스스로 적어 낸 값이라 0이나 빈칸은 '없음'이 아니라 '적지 않음'일 수 있습니다. 예산·금액의 단위는 응답에 없으므로 총람 원문에서 확인합니다."]
FUNDS = {
    "실적": ("체육기금 실적", "B551014/SRVC_OD_API_FUN_INSTT_BSNS_RSLT_API/todz_api_fun_instt_api_i", {"program": "pgm_nm", "unit": "unit_busi_nm", "project": "dbs_nm", "item": "biz_grp_nm", "subsidy": "biz_nm", "org": "org_nm", "expense": "exti_id_nm"},
             {"support": "sprt_amt", "budget": "tgyl_year_bsns_amt"}),
    "예산": ("체육기금 지원", "B551014/SRVC_OD_API_FUN_OBJ_ORG_API/todz_api_fun_budg_cd_api_i", {"program": "progrm_nm", "unit": "ubz_nm", "project": "dtbz_nm", "item": "dtlbz_nm", "expense": "exti_id_nm"}, {"budget": "tgyl_year_bsns_amt"}),
}
FUND_LABELS = {"program": "프로그램", "unit": "단위사업", "project": "세부사업", "item": "내역사업", "subsidy": "보조사업", "org": "기관", "expense": "세목", "support": "지원액(원)", "budget": "당해연도 사업예산(원)"}
AIRPORTS = {"GMP": "김포", "PUS": "김해", "CJU": "제주", "TAE": "대구", "KWJ": "광주", "MWX": "무안", "CJJ": "청주", "RSU": "여수", "USN": "울산", "YNY": "양양", "KUV": "군산", "WJU": "원주", "HIN": "사천", "KPO": "포항경주"}
AIRPORT_PAGES = 60


def _number(v: Any) -> float | int | None:
    n = to_number(v)
    return n if isinstance(n, (int, float)) else None


def _tidy(n: float) -> float | int:
    return int(n) if float(n).is_integer() else round(n, 1)


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def culture_facilities(kind: str, year: int | None = None, region: str | None = None, district: str | None = None, name: str | None = None, by: str | None = None, start_year: int | None = None,
                                 measures: list[str] | None = None, limit: int = 30) -> dict[str, Any]:
        """전국문화기반시설총람의 시설 목록과 합계를 본다(박물관·미술관·도서관·문예회관 등, 2017년 발간분부터).

        - kind: 박물관 | 미술관 | 공공도서관 | 국립도서관 | 문예회관 | 지방문화원 | 문화의집 | 생활문화센터 | 문학관 | 지역문화재단
        - year: 발간연도(비우면 가장 새 것). 값은 그 전해 기준이다
        - region: 시도(예 '전북'), district: 시군구(예 '전주'), name: 시설 이름 일부
        - by: 비우면 시설 목록. region(시도별) | district(시군구별) | owner(설립주체별) | year(연도별, start_year부터 year까지)로 묶으면 시설 수와 합계
        - measures: 더하거나 줄 세울 항목 이름이나 코드(예 ['연간관람인원수']). 비우면 이용자·직원 등 주요 항목
        - limit: 목록에서 보일 시설 수(기본 30, 최대 200)
        기준연도(base_year)와 cautions를 함께 밝힌다. 인허가 건수(permit_stats)나 도서관통계조사와 세는 범위가 다르다.
        """

        async def run() -> dict[str, Any]:
            nonlocal year
            kinds = od.facility_kinds()
            k = next((n for n in kinds if n == "".join(kind.split())), None) or {"도서관": "공공도서관", "문화원": "지방문화원", "문화재단": "지역문화재단"}.get(kind.strip())
            if k is None:
                raise ToolError(f"kind는 {', '.join(kinds)} 중 하나입니다.")
            spec = kinds[k]
            groups = {None, "region", "district", "owner", "year"}
            if by not in groups:
                raise ToolError("by는 region, district, owner, year 중 하나이거나 비웁니다.")
            if by == "owner" and k not in OWNER:
                raise ToolError(f"{k} 자료에는 설립주체가 없습니다.")
            if district and not region:
                raise ToolError("district를 쓰려면 region에 시도를 함께 적어 주세요.")
            texts = {f for f in spec["fields"] if f.endswith(("Nm", "Cn", "Addr", "Cd", "Yr")) or f == "addr"}
            chosen = []
            for w in measures or []:
                key = "".join(str(w).split())
                f = next((f for f, n in spec["fields"].items() if f not in texts and key in (f, "".join(n.split()))), None) or next((f for f, n in spec["fields"].items() if f not in texts and key in "".join(n.split())), None)
                if f is None:
                    raise ToolError(f"'{w}' 항목이 없습니다. {k}의 숫자 항목: " + ", ".join(n for f, n in spec["fields"].items() if f not in texts))
                chosen.append(f)
            chosen = chosen or list(MAIN[k])
            client = get_ext_client("opendata")

            async def fetch(y: int) -> list[dict[str, Any]]:
                key = f"facility:{k}:{y}"
                got = client.remembered(key)
                if got is None:
                    r = await client.rows("문화기반시설총람", f"B553457/rgnCltrFcltExmnv1/{spec['op']}", {"pblshYr": str(y)}, size=3000, max_pages=3)
                    if r["truncated"]:
                        raise ToolError("총람을 끝까지 받지 못했습니다. 다시 시도해 주세요.")
                    got = client.remember(key, r["items"])
                return got

            if year is None:
                year = NEWEST
                for y in range(date.today().year, NEWEST, -1):
                    if await fetch(y):
                        year = y
                        break
            if by == "year":
                first = start_year or max(2017, year - 4)
                if not 2017 <= first <= year or year - first > 12:
                    raise ToolError("start_year는 2017년부터 year까지로 적어 주세요.")
                years = list(range(first, year + 1))
            else:
                years = [year]
            table = od.region_table()
            wide = set(od.sido_codes(region)) if region else None
            exact = set(od.find_districts(region or "", district)) if district else None
            if exact:  # '수원시'를 고르면 그 구에 적힌 시설도 함께
                names = {table["districts"][c]["name"] for c in exact}
                exact |= {c for c, d in table["districts"].items() if c[:2] in (wide or set()) and any(d["name"].startswith(n + " ") for n in names)}
            rows = []
            for y in years:
                for r in await fetch(y):
                    c = str(r.get("sggCd") or "")
                    if (exact is not None and c not in exact) or (wide is not None and c[:2] not in wide) or (name and "".join(name.split()) not in "".join(str(r.get(spec["name"]) or "").split())):
                        continue
                    rows.append((y, c, r))
            labels = {f: spec["fields"][f] for f in chosen}
            sido = lambda c: table["sido"].get(c[:2], "표시 없음")  # noqa: E731
            place = lambda c: table["districts"].get(c, {}).get("name", "표시 없음")  # noqa: E731
            out: dict[str, Any] = {"kind": k, "published": years[0] if len(years) == 1 else f"{years[0]}~{years[-1]}", "base_year": sorted({str(r.get("crtrYr")) for *_, r in rows}), "region": region, "district": district, "matched": len(rows)}
            if by:
                acc: dict[Any, dict[str, Any]] = {}
                for y, c, r in rows:
                    g = {"region": sido(c), "district": f"{sido(c)} {place(c)}", "year": y, "owner": str(r.get(OWNER.get(k, "")) or "표시 없음")}[by]
                    a = acc.setdefault(g, {"count": 0, "sum": defaultdict(float), "filled": defaultdict(int)})
                    a["count"] += 1
                    for f in chosen:
                        v = _number(r.get(f))
                        if v:
                            a["sum"][f] += v
                            a["filled"][f] += 1
                items = [{by: g, "facilities": a["count"], "sums": {labels[f]: _tidy(a["sum"][f]) for f in chosen}, "facilities_with_value": {labels[f]: a["filled"][f] for f in chosen}} for g, a in acc.items()]
                out["groups"] = sorted(items, key=lambda x: x["year"]) if by == "year" else sorted(items, key=lambda x: -x["facilities"])
            else:
                n = _clamp(limit, 1, 200)
                rows.sort(key=lambda z: -(_number(z[2].get(chosen[0])) or 0))
                out["sorted_by"] = labels[chosen[0]]
                out["facilities"] = [{"name": r.get(spec["name"]), "region": f"{sido(c)} {place(c)}", **{spec["fields"][f]: (_number(r[f]) if f not in texts else r[f]) for f in spec["fields"] if f not in (spec["name"], "sggCd", "crtrYr", "pblshYr") and r.get(f) not in (None, "")}} for _, c, r in rows[:n]]
                if len(rows) > n:
                    out["note"] = f"{len(rows)}곳 중 {labels[chosen[0]]}이 많은 {n}곳만 보였습니다."
            if not rows:
                out["note"] = "맞는 시설이 없습니다. 지역이나 이름, 발간연도를 확인해 주세요."
            out["cautions"] = FACILITY_NOTES
            out["source"] = {**source("문화기반시설총람", f"{k}, {out['published']}년 발간"), "license_note": "공공누리 제1유형: 출처를 밝히면 쓸 수 있습니다."}
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def sports_fund(kind: str = "실적", year: int | None = None, start_year: int | None = None, org: str | None = None, keyword: str | None = None, by: str = "project", limit: int = 30) -> dict[str, Any]:
        """국민체육진흥기금이 어디에 얼마나 쓰였는지 본다(국민체육진흥공단).

        - kind: 실적(기관별 지원액과 예산) | 예산(사업별 예산)
        - year: 사업연도(비우면 지난해). start_year를 함께 적으면 그 해부터 year까지(최대 10년)
        - org: 지원받은 기관 이름 일부(예 '대한체육회', '충청북도'). 실적에서만
        - keyword: 사업 이름 일부(예 '스포츠강좌이용권', '생활체육')
        - by: project(세부사업별) | program(프로그램별) | item(내역사업별) | org(기관별) | year(연도별) | list(한 줄씩)
        - limit: 보일 줄 수(기본 30, 최대 200)
        기금만 센 값이라 체육 예산 전체가 아니다. 문화체육관광부 예산은 fiscal_*로 본다. 금액은 원 단위.
        """

        async def run() -> dict[str, Any]:
            if kind not in FUNDS:
                raise ToolError("kind는 실적 또는 예산입니다.")
            dataset, path, names, money = FUNDS[kind]
            if by not in ("project", "program", "item", "org", "year", "list"):
                raise ToolError("by는 project, program, item, org, year, list 중 하나입니다.")
            if "org" not in names and (org or by == "org"):
                raise ToolError("예산 자료에는 기관이 없습니다. kind='실적'으로 보세요.")
            z = year or date.today().year - 1
            a = start_year or (max(z - 4, 2017) if by == "year" else z)
            if a > z or z - a > 9:
                raise ToolError("기간은 start_year부터 year까지 최대 10년입니다.")
            client, rows, years = get_ext_client("opendata"), [], []
            for y in range(a, z + 1):
                key = f"fund:{kind}:{y}"
                got = client.remembered(key)
                if got is None:
                    r = await client.rows(dataset, path, {"biz_yr": str(y)}, size=1000, max_pages=10)
                    if r["truncated"]:
                        raise ToolError("자료를 끝까지 받지 못했습니다. 다시 시도해 주세요.")
                    got = client.remember(key, r["items"])
                years += [y] if got else []
                rows += [{"year": y, **{n: str(r.get(f) or "").strip() for n, f in names.items()}, **{n: _number(r.get(f)) or 0 for n, f in money.items()}} for r in got if str(r.get("biz_yr")) == str(y)]
            flat = lambda s: "".join(str(s).split())  # noqa: E731
            rows = [r for r in rows if (not org or flat(org) in flat(r["org"])) and (not keyword or any(flat(keyword) in flat(r[n]) for n in names if n not in ("org", "expense")))]
            main, n = next(iter(money)), _clamp(limit, 1, 200)
            out: dict[str, Any] = {"kind": kind, "years": years, "org": org, "keyword": keyword, "by": by, "matched_rows": len(rows), "totals": {m: sum(r[m] for r in rows) for m in money}, "labels": {k: v for k, v in FUND_LABELS.items() if k in names or k in money}}
            if by == "list":
                table = sorted(rows, key=lambda r: -r[main])
            else:
                acc: dict[Any, dict[str, Any]] = {}
                for r in rows:
                    g = acc.setdefault(r[by], {by: r[by], "rows": 0, **dict.fromkeys(money, 0)})
                    g["rows"] += 1
                    for m in money:
                        g[m] += r[m]
                table = sorted(acc.values(), key=lambda g: g["year"] if by == "year" else -g[main])
            out["count"], out["table"] = len(table), table[:n]
            notes = []
            if miss := [str(y) for y in range(a, z + 1) if y not in years]:
                notes.append(f"자료가 없는 해: {', '.join(miss)}.")
            if len(table) > n:
                notes.append(f"{len(table)}줄 중 금액이 큰 {n}줄만 보였습니다. totals는 전체 합계입니다.")
            if not rows:
                notes.append("맞는 사업이 없습니다. keyword나 org를 줄여 보세요.")
            if notes:
                out["note"] = " ".join(notes)
            out["cautions"] = ["국민체육진흥기금의 지원만 센 값이며 체육 분야 예산 전체가 아닙니다."] + ([f"{date.today().year}년은 아직 끝나지 않아 금액이 바뀔 수 있습니다."] if z >= date.today().year else []) + (["2017년 실적은 지원액이 거의 비어 있습니다. 2017년은 budget(사업예산)으로 보세요."] if kind == "실적" and a <= 2017 else [])
            out["source"] = source(dataset, f"{kind}, {a}~{z}년" if a != z else f"{kind}, {z}년")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def airport_passengers(airport: str, start: str | None = None, end: str | None = None, flight: str | None = None, direction: str | None = None, by: str = "day") -> dict[str, Any]:
        """공항의 시간대별 탑승 승객 수(한국공항공사)를 날짜·시간·요일 등으로 더해 본다. 인천공항은 없다.

        - airport: 공항 이름이나 코드(김포·김해·제주·대구·광주·무안·청주·여수·울산·양양·군산·원주·사천·포항경주)
        - start, end: 기간(예 '2026-11', '2026-11-03'). 비우면 어제까지 7일. 큰 공항은 한 번에 석 달쯤까지
        - flight: 국내 | 국제, direction: 출발 | 도착
        - by: day(날짜별) | hour(시간대별) | weekday(요일별) | month(달별) | type(국내·국제와 출발·도착별)
        공항을 거쳐 간 사람 수이므로 관광객 수가 아니다. 출발과 도착을 더하면 왕복한 사람이 두 번 들어간다.
        """

        async def run() -> dict[str, Any]:
            v = airport.strip().upper().replace("공항", "").replace("국제", "")
            code = v if v in AIRPORTS else {"부산": "PUS", "포항": "KPO"}.get(v) or next((c for c, n in AIRPORTS.items() if n == v), None)
            if code is None:
                raise ToolError(f"'{airport}' 공항을 찾지 못했습니다. 쓸 수 있는 공항: {', '.join(AIRPORTS.values())}. 인천공항은 다른 기관이 운영해 이 자료에 없습니다.")
            if by not in ("day", "hour", "weekday", "month", "type"):
                raise ToolError("by는 day, hour, weekday, month, type 중 하나입니다.")
            q = {"schAirport": code}
            for value, names, key in ((flight, {"국내": "D", "국제": "I"}, "schTof"), (direction, {"출발": "D", "도착": "A"}, "schAOD")):
                if value:
                    hit = next((c for n, c in names.items() if value.strip().startswith(n)), None)
                    if hit is None:
                        raise ToolError(f"'{value}' 대신 {' 또는 '.join(names)}로 적어 주세요.")
                    q[key] = hit
            today = date.today()
            a, z = day(start, "start", False), day(end, "end", True) or (day(start, "start", True) if start else today - timedelta(days=1))
            assert z
            a = a or z - timedelta(days=6)
            if a > z:
                raise ToolError("start가 end보다 늦습니다.")
            client = get_ext_client("opendata")
            q |= {"schStDate": f"{a:%Y%m%d}", "schEdDate": f"{z:%Y%m%d}"}
            key = f"airport:{sorted(q.items())}"
            rows = client.remembered(key)
            if rows is None:
                path = "B551178/daily-expect-passenger/info"
                first = await client.rows("공항 탑승객", path, q, size=1, max_pages=1)
                if first["total"] > AIRPORT_PAGES * 100:
                    raise ToolError(f"자료가 {first['total']:,}줄이라 한 번에 받을 수 없습니다(최대 {AIRPORT_PAGES * 100:,}줄). 기간을 줄이거나 flight, direction으로 좁혀 주세요.")
                got = await client.rows("공항 탑승객", path, q, size=100, max_pages=AIRPORT_PAGES)
                if got["truncated"]:
                    raise ToolError("자료를 끝까지 받지 못했습니다. 다시 시도해 주세요.")
                rows = client.remember(key, got["items"])
            acc: dict[str, float] = defaultdict(float)
            days = set()
            for r in rows:
                d = f"{r['SDT'][:4]}-{r['SDT'][4:6]}-{r['SDT'][6:]}"
                days.add(d)
                g = {"day": d, "month": d[:7], "hour": f"{int(r['HH']):02d}시", "weekday": "월화수목금토일"[date.fromisoformat(d).weekday()], "type": f"{'국내선' if r['TOF'] == 'D' else '국제선'} {'출발' if r['AOD'] == 'D' else '도착'}"}[by]
                acc[g] += _number(r["PCT"]) or 0
            order = (lambda x: "월화수목금토일".index(x[0])) if by == "weekday" else (lambda x: x[0])
            total, notes = sum(acc.values()), []
            out: dict[str, Any] = {"airport": AIRPORTS[code], "from": str(a), "to": str(z), "flight": flight or "국내선과 국제선", "direction": direction or "출발과 도착", "by": by, "days_with_data": len(days), "total": _tidy(total),
                                   "daily_average": round(total / len(days)) if days else None, "rows": [{by: g, "passengers": _tidy(n)} for g, n in sorted(acc.items(), key=order)],
                                   "cautions": ["공항 이용객이며 관광객이 아닙니다. 출발과 도착을 더하면 왕복한 사람이 두 번 들어갑니다.", "제공 기관의 서비스 이름이 '예상 승객'이고 아직 지나지 않은 시간의 값도 들어 있습니다. 확정된 공항 통계와 다를 수 있습니다."]}
            if not days:
                notes.append("이 기간의 자료가 없습니다.")
            elif len(days) < (z - a).days + 1:
                notes.append(f"{(z - a).days + 1}일 가운데 {len(days)}일의 자료만 있습니다.")
            if z >= today:
                notes.append("오늘이 들어 있어 아직 지나지 않은 시간은 예상 값입니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = source("공항 탑승객", f"{AIRPORTS[code]}공항, {a}~{z}")
            return out

        return await _guard(run)
