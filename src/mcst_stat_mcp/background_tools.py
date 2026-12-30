"""배경 자료 도구: holidays(공휴일), weather_history(날씨), population_by_age(주민등록 인구), pension_workplaces(국민연금 사업장).

실제 호출로 확인한 것(2026-12-28):
- 공휴일(천문연구원): 2004~2028년이 있고 그 밖의 해는 오류 없이 0건. 대체공휴일·선거일도 들어 있다
- 날씨(기상청 ASOS 일자료): 전날까지. 오늘을 넣으면 코드 99. 한 쪽 999줄. sumRn은 비가 안 오면 빈칸, 0.1mm 미만이면 0.0
- 인구(행정안전부): 2022-10부터, 한 번에 석 달까지지만 느려서 한 달씩 부른다. lv 1 시도, 2 시군구, 3 읍면동. 나이는 10살 단위.
  시도 코드는 해에 따라 바뀐다(강원 42→51, 전북 45→52, 광주 29·전남 46→12). 그래서 그 달의 시도 목록을 먼저 받아 이름으로 코드를 찾는다
- 국민연금: 최근 12개월만 있고 달마다 줄(seq)이 따로다. 이름이 필수라 업종 전체는 볼 수 없다. 한 쪽 100줄까지(넘으면 빈 응답).
  이름만 넣으면 7~10초, 사업자번호 앞 6자리를 함께 넣으면 0.2초. 공사 현장마다 사업장이 따로 있어 이름 찾기에 섞여 나온다
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import opendata as od
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .extbase import to_number
from .region_tools import day, source
from .tour_tools import _shift, parse_month

HOLIDAY, WEATHER, PEOPLE, PENSION = "공휴일", "날씨", "주민등록 인구", "국민연금 사업장"
P_HOLIDAY = "B090041/openapi/service/SpcdeInfoService/getRestDeInfo"
P_WEATHER = "1360000/AsosDalyInfoService/getWthrDataList"
P_PEOPLE = "1741000/admmSexdAgePpltn/selectAdmmSexdAgePpltn"
P_PENSION = "B552015/NpsBplcInfoInqireServiceV2/"
YEARS = (2004, 2028)
PEOPLE_FROM = (2022, 10)
AGES = [f"{a}대" if a else "10세 미만" for a in range(0, 100, 10)] + ["100세 이상"]
MAIN_STATION = {"서울": "서울", "부산": "부산", "대구": "대구", "인천": "인천", "광주": "광주", "대전": "대전", "울산": "울산", "세종": "세종", "경기": "수원", "강원": "춘천", "충북": "청주", "충남": "홍성",
                "전북": "전주", "전남": "목포", "경북": "안동", "경남": "창원", "제주": "제주"}
SITE = re.compile(r"일용|상용|현장|/|공사 ?중|(건립|설치|보수|신축|리모델링|개선|조성|교체|정비|증축|인테리어|복구)\s*공사")  # '한국관광공사'는 남긴다
WEEK = "월화수목금토일"


# ---- 공휴일 ----

def days_off(items: list[dict[str, Any]]) -> dict[date, list[str]]:
    out: dict[date, list[str]] = defaultdict(list)
    for r in items:
        s = str(r["locdate"])
        if r.get("isHoliday") == "Y":
            out[date(int(s[:4]), int(s[4:6]), int(s[6:]))].append(str(r["dateName"]))
    return dict(out)


def month_counts(year: int, off: dict[date, list[str]]) -> list[dict[str, Any]]:
    """달마다 쉬는 날 수. 주말과 겹친 공휴일은 한 번만 센다."""
    rows = []
    for m in range(1, 13):
        a = date(year, m, 1)
        ds = [a + timedelta(i) for i in range((date(year + m // 12, m % 12 + 1, 1) - a).days)]
        end = [d for d in ds if d.weekday() >= 5]
        extra = [d for d in ds if d in off and d.weekday() < 5]
        rows.append({"month": f"{year}-{m:02d}", "days": len(ds), "days_off": len(end) + len(extra), "weekend_days": len(end), "weekday_holidays": len(extra),
                     "names": list(dict.fromkeys(n for d in ds for n in off.get(d, [])))})
    return rows


def long_breaks(year: int, off: dict[date, list[str]]) -> list[dict[str, Any]]:
    """사흘 이상 이어 쉬는 때. 해가 바뀌며 이어지는 연휴는 그 해 안의 날만 센다."""
    out, run, d = [], [], date(year, 1, 1)
    while d.year == year or run:
        if d.year == year and (d.weekday() >= 5 or d in off):
            run.append(d)
        else:
            if len(run) >= 3:
                out.append({"from": str(run[0]), "to": str(run[-1]), "days": len(run), "names": list(dict.fromkeys(n for x in run for n in off.get(x, [])))})
            run = []
        d += timedelta(1)
    return out


# ---- 날씨 ----

def station(region: str) -> tuple[int, str, str | None]:
    """지역이나 관측소 이름 → (번호, 관측소 이름, 안내)"""
    table = {v: int(k) for k, v in od.load("weather_stations.json").items()}
    v = od.short(region)
    flat = {re.sub(r"[시군]$", "", n) if len(n) > 2 else n: n for n in table}
    if v in table:
        return table[v], v, None
    sido = next((s for s in MAIN_STATION if v == s or od.short(region).startswith(s) and re.search(r"[시도]$", v)), None)
    if sido:
        n = MAIN_STATION[sido]
        return table[n], n, None if n == sido else f"{sido}은 넓은 지역이라 {n} 관측소의 값으로 대신했습니다. 도 안의 다른 관측소 이름을 적으면 그곳을 봅니다."
    bare = re.sub(r"[시군]$", "", v) if len(v) > 2 else v
    if bare in flat:
        return table[flat[bare]], flat[bare], None
    raise ToolError(f"'{region}'에 맞는 관측소가 없습니다. 가까운 관측소를 골라 주세요: {', '.join(table)}")


def weather_day(r: dict[str, Any]) -> dict[str, Any]:
    num = lambda k: to_number(r.get(k))  # noqa: E731
    return {"date": r["tm"], "mean": num("avgTa"), "high": num("maxTa"), "low": num("minTa"), "rain_mm": num("sumRn") or 0, "snow_cm": num("ddMes") or 0, "sunshine_hours": num("sumSsHr")}


def weather_sum(rows: list[dict[str, Any]], key: int) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[r["date"][:key]].append(r)
    out = []
    for g, L in sorted(groups.items()):
        have = lambda k: [r[k] for r in L if r[k] is not None]  # noqa: B023, E731
        mean, high, low = have("mean"), have("high"), have("low")
        out.append({"period": g, "days_with_data": len(L), "mean_temperature": round(sum(mean) / len(mean), 1) if mean else None, "highest": max(high, default=None), "lowest": min(low, default=None),
                    "rain_mm": round(sum(r["rain_mm"] for r in L), 1), "rainy_days": sum(r["rain_mm"] >= 0.1 for r in L), "snow_cover_days": sum(r["snow_cm"] > 0 for r in L),
                    "hot_days": sum(h >= 33 for h in high), "freezing_days": sum(x <= -12 for x in low)})
    return out


# ---- 인구 ----

def people_row(r: dict[str, Any]) -> dict[str, Any]:
    n = lambda k: int(r.get(k) or 0)  # noqa: E731
    age = {name: n(f"male{a * 10}AgeNmprCnt") + n(f"feml{a * 10}AgeNmprCnt") for a, name in enumerate(AGES)}
    total = n("totNmprCnt")
    old, young = sum(list(age.values())[6:]), age["20대"] + age["30대"]
    return {"code": str(r["admmCd"]), "sido": r["ctpvNm"], "region": " ".join(x for x in (r["ctpvNm"], r.get("sggNm"), r.get("dongNm")) if x), "district": r.get("sggNm") or "", "total": total,
            "male": n("maleNmprCnt"), "female": n("femlNmprCnt"), "ages": age, "age_60_plus": old, "age_60_plus_percent": round(old / total * 100, 1) if total else None,
            "age_20_39_percent": round(young / total * 100, 1) if total else None}


async def people(code: str, ym: str, level: int) -> list[dict[str, Any]]:
    client = get_ext_client("opendata")
    key = f"people:{code}:{ym}:{level}"
    rows = client.remembered(key)
    if rows is None:
        got = await client.rows(PEOPLE, P_PEOPLE, {"admmCd": code, "srchFrYm": ym, "srchToYm": ym, "lv": str(level), "regSeCd": "1"}, size=100, max_pages=5)
        rows = [people_row(r) for r in got["items"]]
        if rows:
            client.remember(key, rows)
    return rows


# ---- 국민연금 ----

def firm_key(name: str) -> str:
    return re.sub(r"주식회사|유한회사|재단법인|사단법인|\((주|재|사|유)\)|（(주|재|사|유)）|㈜|\s", "", name).lower()


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def holidays(year: int | None = None, compare_year: int | None = None) -> dict[str, Any]:
        """공휴일(한국천문연구원, 2004~2028년)과 달마다 쉬는 날 수, 사흘 이상 연휴를 본다. 대체공휴일·임시공휴일·선거일 포함.

        - year: 비우면 올해
        - compare_year: 견줄 해. 달마다 쉬는 날 수의 차이를 함께 준다
        방문자나 관객을 지난해 같은 달과 견줄 때 쓴다. 설·추석은 해마다 달이 바뀐다. 쉬는 날이 많아서 늘었다고 단정하지 않는다.
        """

        async def one(y: int) -> tuple[dict[date, list[str]], list[dict[str, Any]]]:
            if not YEARS[0] <= y <= YEARS[1]:
                raise ToolError(f"이 자료는 {YEARS[0]}~{YEARS[1]}년만 있습니다.")
            client = get_ext_client("opendata")
            items = client.remembered(f"holiday:{y}")
            if items is None:
                items = (await client.rows(HOLIDAY, P_HOLIDAY, {"solYear": str(y)}, size=100, max_pages=2))["items"]
                if not items:
                    raise ToolError(f"{y}년 자료가 없습니다.")
                client.remember(f"holiday:{y}", items)
            off = days_off(items)
            return off, month_counts(y, off)

        async def run() -> dict[str, Any]:
            y = year or date.today().year
            off, months = await one(y)
            out: dict[str, Any] = {"year": y, "holidays": [{"date": str(d), "weekday": WEEK[d.weekday()], "name": ", ".join(n)} for d, n in sorted(off.items())], "months": months, "long_breaks": long_breaks(y, off),
                                   "days_off_total": sum(m["days_off"] for m in months), "cautions": ["쉬는 날은 토·일요일과 공휴일을 더한 것이며, 겹친 날은 한 번만 셌습니다. 회사마다 다른 휴무는 들어 있지 않습니다."]}
            if y >= date.today().year:
                out["cautions"].append("앞으로 임시공휴일이 정해지면 바뀔 수 있습니다.")
            if compare_year:
                _, other = await one(compare_year)
                out["compare"] = [{"month": a["month"][5:], str(y): a["days_off"], str(compare_year): b["days_off"], "difference": a["days_off"] - b["days_off"]} for a, b in zip(months, other, strict=True)]
            return out | {"source": source(HOLIDAY, f"{y}년" + (f"·{compare_year}년" if compare_year else ""))}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def weather_history(region: str = "서울", start: str | None = None, end: str | None = None, by: str = "month") -> dict[str, Any]:
        """지난 날씨(기상청 종관기상관측 97곳)를 날·달·해마다 본다. 기온, 비, 눈 쌓인 날, 폭염·한파 날 수. 어제까지.

        - region: 시도(예 '강원')나 관측소 이름(예 '강릉', '제주', '경주시')
        - start, end: 기간(예 '2025-07', '2026-08-15'). 비우면 최근 12개월
        - by: month(달별) | day(날짜별, 최대 186일) | year(해별). 달·해는 최대 10년
        관측소 한 곳의 값이라 시도 전체의 평균이 아니다. 관광객·관객 변화와 견줄 때 날씨 때문이라고 단정하지 않는다.
        """

        async def run() -> dict[str, Any]:
            if by not in ("month", "day", "year"):
                raise ToolError("by는 month, day, year 중 하나입니다.")
            no, name, note = station(region)
            last = date.today() - timedelta(1)
            z = min(day(end, "end", True) or (day(start, "start", True) if start and by == "day" else last) or last, last)
            a = day(start, "start", False) or (z - timedelta(30) if by == "day" else date(*_shift((z.year, z.month), -11), 1))
            if a > z:
                raise ToolError("기간을 확인해 주세요. 어제까지의 자료만 있고, start가 end보다 늦으면 안 됩니다.")
            if (z - a).days + 1 > (186 if by == "day" else 3660):
                raise ToolError("날짜별은 186일, 달·해는 10년까지 한 번에 볼 수 있습니다. 기간을 나눠 주세요.")
            client = get_ext_client("opendata")
            key = f"weather:{no}:{a}:{z}"
            get = lambda s, e: client.rows(WEATHER, P_WEATHER, {"dataCd": "ASOS", "dateCd": "DAY", "startDt": f"{s:%Y%m%d}", "endDt": f"{e:%Y%m%d}", "stnIds": str(no)}, size=999, max_pages=5)  # noqa: E731
            if getattr(client, "storing", False):  # 저장소: 한 해씩 통째로 받아 두면 기간을 바꿔 물어도 다시 쓴다
                rows = []
                for y in range(a.year, z.year + 1):
                    got = await get(date(y, 1, 1), min(date(y, 12, 31), last))
                    rows += [d for d in map(weather_day, got["items"]) if str(a) <= d["date"] <= str(z)]
            else:
                rows = client.remembered(key)
                if rows is None:
                    rows = client.remember(key, [weather_day(r) for r in (await get(a, z))["items"]])
            if not rows:
                raise ToolError(f"{name} 관측소의 {a}~{z} 자료가 없습니다. 관측을 늦게 시작한 곳일 수 있습니다.")
            out: dict[str, Any] = {"station": name, "station_number": no, "from": str(a), "to": str(z), "by": by, "rows": rows if by == "day" else weather_sum(rows, 7 if by == "month" else 4),
                                   "cautions": ["관측소 한 곳의 값이며 시도 전체의 평균이 아닙니다.", "비 온 날은 하루 0.1mm 이상, 폭염은 최고 33도 이상, 한파는 최저 영하 12도 이하인 날입니다. 눈 쌓인 날은 관측하지 않는 곳에서 0으로 나옵니다."]}
            notes = [note] if note else []
            if len(rows) < (z - a).days + 1:
                notes.append(f"{(z - a).days + 1}일 가운데 {len(rows)}일의 자료만 있습니다.")
            if by != "day" and (a.day != 1 or (z + timedelta(1)).day != 1 or by == "year" and (a.month != 1 or z.month != 12)):
                notes.append("처음이나 마지막 기간은 일부 날짜만 들어 있을 수 있으니 days_with_data를 확인하세요.")
            if notes:
                out["note"] = " ".join(notes)
            return out | {"source": source(WEATHER, f"{name} 관측소, {a}~{z}") | {"license_note": "공공누리 제1유형(출처표시)."}}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def population_by_age(region: str | None = None, district: str | None = None, month: str | None = None, compare_month: str | None = None, by: str = "region") -> dict[str, Any]:
        """시도·시군구·읍면동의 주민등록 인구를 성별·10살 단위 나이로 본다(행정안전부, 2022년 10월부터 달마다).

        - region: 시도(예 '강원'). 비우면 모든 시도를 견준다
        - district: 시군구(예 '강릉'). region과 함께 적는다
        - month: 기준 달(예 '2026-11'). 비우면 가장 최근 달. compare_month를 적으면 인구 변화를 함께 준다
        - by: region | district(그 시도의 시군구를 모두) | dong(그 시군구의 읍면동을 모두)
        시설 수·예산·방문자를 인구에 견줄 때 쓴다. 나이가 10살 단위라 '65세 이상'은 낼 수 없고 60세 이상을 준다.
        """

        async def pick(ym: str) -> list[dict[str, Any]]:
            top = await people("1100000000", ym, 1)
            if not top or not region:
                return top
            v = od.short(region)
            hit = [r for r in top if od.short(r["sido"]).startswith(v) or v.startswith(re.sub(r"(특별자치|특별|광역)?[시도]$", "", od.short(r["sido"])))]
            hit = [r for r in hit if ("전남광주" in od.short(r["sido"])) == v.startswith("전남광주")] or hit
            if not hit and v[:2] in ("광주", "전남"):
                hit = [r for r in top if od.short(r["sido"]).startswith("전남광주")]
            if len(hit) != 1:
                raise ToolError(f"'{region}' 시도를 찾지 못했습니다. {ym[:4]}년 {int(ym[4:])}월에 있는 이름: {', '.join(r['sido'] for r in top)}")
            if not district and by == "region":
                return hit
            below = await people(hit[0]["code"], ym, 2)
            if not district:
                return below
            d = "".join(district.split())
            flat = {r["code"]: "".join(r["district"].split()) for r in below}
            got = [r for r in below if flat[r["code"]] in (d, d + "시", d + "군", d + "구")] or [r for r in below if d in flat[r["code"]]]
            if len(got) != 1:
                raise ToolError(f"'{district}' 시군구를 하나로 정하지 못했습니다. 쓸 수 있는 이름: {', '.join(r['district'] for r in (got or below))}")
            return await people(got[0]["code"], ym, 3) if by == "dong" else got

        async def run() -> dict[str, Any]:
            if by not in ("region", "district", "dong"):
                raise ToolError("by는 region, district, dong 중 하나입니다.")
            if (district or by != "region") and not region:
                raise ToolError("시군구를 보려면 region에 시도를 적어 주세요(예 region='강원', district='강릉').")
            if by == "dong" and not district:
                raise ToolError("읍면동을 보려면 district에 시군구를 적어 주세요.")
            t = date.today()
            y, m = parse_month(month, "month") if month else _shift((t.year, t.month), -1)
            if (y, m) < PEOPLE_FROM:
                raise ToolError("이 자료는 2022년 10월부터 있습니다.")
            rows = await pick(f"{y}{m:02d}")
            if not rows and not month:  # 달이 바뀐 직후에는 지난달 자료가 아직 없다
                y, m = _shift((y, m), -1)
                rows = await pick(f"{y}{m:02d}")
            if not rows:
                raise ToolError(f"{y}년 {m}월 자료가 없습니다.")
            out: dict[str, Any] = {"month": f"{y}-{m:02d}", "by": by, "rows": [{k: v for k, v in r.items() if k not in ("code", "sido", "district")} for r in rows]}
            cautions = ["매월 말일의 주민등록 인구입니다(거주불명자·재외국민 포함, 외국인 제외). 실제로 사는 사람 수와 다를 수 있습니다.", "나이는 10살 단위로만 있어 65세 이상은 낼 수 없습니다."]
            if any(re.search(r"시 .+구$", r["district"]) for r in rows):
                cautions.append("시와 그 안의 구가 함께 들어 있으니 모두 더하면 두 번 셉니다.")
            if region and od.short(region)[:2] in ("광주", "전남") and not od.short(region).startswith("전남광주") and od.short(rows[0]["sido"]).startswith("전남광주"):
                cautions.append("광주와 전남이 2026년 7월에 합쳐져 전남광주통합특별시의 값입니다.")
            if compare_month:
                cy, cm = parse_month(compare_month, "compare_month")
                if (cy, cm) < PEOPLE_FROM:
                    raise ToolError("이 자료는 2022년 10월부터 있습니다.")
                plain = lambda n: re.sub(r"특별자치|광역|특별", "", n).replace("전라북도", "전북도")  # noqa: E731  # 강원·전북은 특별자치도로 이름이 바뀌었다
                before = {plain(r["region"]): r for r in await pick(f"{cy}{cm:02d}")}
                for r in out["rows"]:
                    b = before.get(plain(r["region"]))
                    r["compare"] = {"month": f"{cy}-{cm:02d}", "total": b["total"], "change": r["total"] - b["total"], "change_percent": round((r["total"] / b["total"] - 1) * 100, 1)} if b and b["total"] else None
                if any(r["compare"] is None for r in out["rows"]):
                    cautions.append("행정구역이 바뀌어 견줄 수 없는 곳은 compare가 비어 있습니다.")
            where = " ".join(x for x in (region, district) if x) or "시도별"
            return out | {"cautions": cautions, "source": source(PEOPLE, f"{where}, {y}년 {m}월 말")}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def pension_workplaces(name: str, business_no: str | None = None, region: str | None = None, trend: bool = False, include_sites: bool = False, limit: int = 10) -> dict[str, Any]:
        """회사 이름으로 국민연금 가입자 수(최근 달)와 업종을 찾고, trend=True면 최근 12개월 흐름과 새 가입·상실을 본다(국민연금공단).

        - name: 회사 이름의 일부(예 '제이와이피엔터테인먼트'). 영문 약칭보다 등록된 한글 이름이 잘 찾힌다
        - business_no: 사업자등록번호 앞 6자리. 이름이 같은 회사가 많을 때 함께 적으면 정확하고 빠르다
        - region: 시도. trend: 회사 5곳까지 달마다. include_sites: 공사 현장처럼 '/'나 '일용'이 붙은 사업장도 볼지
        법인은 3명 이상, 개인사업장은 10명 이상만 있다. 업종 전체의 직원 수는 낼 수 없다. 가입자 수는 직원 수와 다를 수 있다.
        """

        async def run() -> dict[str, Any]:
            n = name.strip()
            if len(n) < 2:
                raise ToolError("회사 이름을 두 글자 이상 적어 주세요.")
            q = {"wkplNm": n}
            if business_no:
                b = re.sub(r"\D", "", business_no)
                if len(b) not in (6, 10):
                    raise ToolError("사업자등록번호는 앞 6자리나 10자리 전체로 적어 주세요.")
                q["bzowrRgstNo"] = b[:6]
            if region:
                code = od.sido_codes(region)
                q["ldongAddrMgplDgCd"] = code[-1]
            client = get_ext_client("opendata")
            key = f"pension:{sorted(q.items())}"
            got = client.remembered(key)
            if got is None:
                got = client.remember(key, await client.rows(PENSION, P_PENSION + "getBassInfoSearchV2", q, size=100, max_pages=5))
            rows = [r for r in got["items"] if include_sites or not SITE.search(str(r["wkplNm"]))]
            hidden = len({r["wkplNm"] for r in got["items"]} - {r["wkplNm"] for r in rows})
            groups: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
            for r in rows:
                groups[(firm_key(r["wkplNm"]), str(r["bzowrRgstNo"]))].setdefault(r["dataCrtYm"], r)
            newest = max((r["dataCrtYm"] for r in rows), default=None)
            order = sorted(groups, key=lambda k: (max(groups[k]) != newest, k[0] != firm_key(n), len(k[0])))
            top = order[: _clamp(limit, 1, 20)]

            async def detail(seq: Any, op: str) -> dict[str, Any]:
                hit = client.remembered(f"pension:{op}:{seq}")
                if hit is None:
                    d = (await client.rows(PENSION, P_PENSION + op, {"seq": str(seq)}, size=10, max_pages=1))["items"]
                    hit = client.remember(f"pension:{op}:{seq}", d[0] if d else {})
                return hit

            async def firm(k: tuple[str, str], with_trend: bool) -> dict[str, Any]:
                months = groups[k]
                r = months[max(months)]
                d = await detail(r["seq"], "getDetailInfoSearchV2")
                out = {"name": r["wkplNm"], "business_no": r["bzowrRgstNo"], "kind": {"1": "법인", "2": "개인"}.get(str(r["wkplStylDvcd"])), "industry": d.get("vldtVlKrnNm"), "address": " ".join(str(r.get("wkplRoadNmDtlAddr") or "").split()[:2]),
                       "month": f"{r['dataCrtYm'][:4]}-{r['dataCrtYm'][4:]}", "subscribers": to_number(d.get("jnngpCnt")), "status": {"1": "등록", "2": "탈퇴"}.get(str(r["wkplJnngStcd"]))}
                if with_trend:
                    line = []
                    for ym in sorted(months):
                        e, j = await asyncio.gather(detail(months[ym]["seq"], "getDetailInfoSearchV2"), detail(months[ym]["seq"], "getPdAcctoSttusInfoSearchV2"))
                        line.append({"month": f"{ym[:4]}-{ym[4:]}", "subscribers": to_number(e.get("jnngpCnt")), "joined": to_number(j.get("nwAcqzrCnt")), "left": to_number(j.get("lssJnngpCnt"))})
                    out["trend"] = line
                return out

            found = [await firm(k, trend and i < 5) for i, k in enumerate(top)]
            out: dict[str, Any] = {"query": n, "found": len(groups), "workplaces": found, "cautions": [
                "국민연금 가입자 수이며 전체 직원 수와 다를 수 있습니다(만 60세 이상, 가입 제외자, 다른 법인 소속은 빠짐). 본사와 지점을 따로 등록한 회사는 나뉘어 나옵니다.",
                "법인은 가입자 3명 이상, 개인사업장은 10명 이상만 있어 작은 업체와 프리랜서는 빠집니다. 찾은 회사를 더해 업종 전체로 쓰지 마세요.", "이름이 비슷한 다른 회사일 수 있으니 업종과 지역을 확인하세요."]}
            if trend:
                out["cautions"].append("새 가입(joined)과 상실(left)은 달마다 고지 대상을 견준 값이라 둘의 차이가 가입자 수의 변화와 꼭 맞지는 않습니다.")
            notes = []
            if not got["items"]:
                notes.append("찾은 사업장이 없습니다. 등록된 한글 이름으로 바꾸거나 이름을 짧게 해 보세요(예 'JYP' 대신 '제이와이피').")
            if hidden:
                notes.append(f"공사 현장으로 보이는 이름 {hidden}개는 뺐습니다(include_sites=True로 볼 수 있음).")
            if len(groups) > len(top):
                notes.append(f"{len(groups)}곳 가운데 {len(top)}곳만 보여 줍니다.")
            if got["truncated"]:
                notes.append(f"결과가 {got['total']:,}줄이라 앞의 500줄만 읽었습니다. 이름을 더 자세히 적거나 business_no, region으로 좁히세요.")
            if trend and len(top) > 5:
                notes.append("달마다의 흐름은 앞의 5곳만 붙였습니다.")
            if notes:
                out["note"] = " ".join(notes)
            return out | {"source": source(PENSION, f"'{n}', 최근 12개월")}

        return await _guard(run)
