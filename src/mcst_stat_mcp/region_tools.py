"""지역 관광 도구: tour_region_visitors(방문자 수), tour_region_index(수요 지표), tour_spot_crowding(집중률 예측), tour_related_spots(연관 관광지)."""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import opendata as od
from .ext_tools import EXT_NOTICE, READ_ONLY, _clamp, _guard, get_ext_client
from .extbase import to_number
from .tour_tools import _shift, default_month, parse_month

KTO = od.KTO
WHO = {"1": "현지인", "2": "외지인", "3": "외국인"}
VISITOR_NOTE = ("이동통신 자료로 추정한 방문자 수입니다(내국인 KT, 외국인 SK텔레콤). 일상생활권을 벗어나 머문 사람을 센 것이라 관광객 수와 같지 않습니다. "
                "날마다 센 값이므로 한 사람이 사흘 머물면 3명으로 셉니다. 그래서 하루 평균으로 견주는 것이 알맞습니다.")
ADD_NOTE = "시도와 시군구는 세는 기준이 달라 시군구를 더해도 시도 값이 되지 않습니다."
INDEX_NOTE = ("수요 지표는 관광공사가 여러 자료를 환산해 만든 지수입니다. 이름이 '방문자수'나 '소비액'이어도 실제 사람 수나 금액이 아니며, 응답에 단위가 없습니다. "
              "같은 지표를 지역이나 달끼리 견줄 때만 쓰고, 서로 다른 지표의 크기를 견주지 않습니다.")
# 지표: (자료 이름, 경로, 코드 인자 앞말, 전체 코드, {세부 코드: 이름})
INDEXES: dict[str, tuple[str, str, str, str, dict[str, str]]] = {
    "체류 강도": ("관광 수요 강도", "AreaTarDemDsService/areaTarSjrnDsList", "tarSjrnDsIx", "21", {"2101": "타권역 방문자 비중", "2102": "숙박 비중", "2103": "1박 방문자수", "2104": "2박 방문자수", "2105": "3박 방문자수"}),
    "소비 강도": ("관광 수요 강도", "AreaTarDemDsService/areaTarExpDsList", "tarExpDsIx", "22", {"2201": "외지인 소비액", "2202": "전체 대비 외지인 소비액 비중", "2203": "방문량 대비 방문 소비액"}),
    "서비스 수요": ("관광 자원 수요", "AreaTarResDemService/areaTarSvcDemList", "tarSvcDemIx", "11", {
        "1101": "레포츠 SNS 언급량", "1102": "휴식 힐링 SNS 언급량", "1103": "미식 SNS 언급량", "1104": "체험 SNS 언급량", "1105": "쇼핑업 소비액", "1106": "식음료 소비액", "1107": "숙박업 소비액", "1108": "여가 서비스업 소비액",
        "1109": "운송업 소비액", "1110": "내비게이션 숙박 검색량", "1111": "내비게이션 음식 검색량", "1112": "내비게이션 쇼핑 검색량"}),
    "문화자원 수요": ("관광 자원 수요", "AreaTarResDemService/areaCulResDemList", "culResDemIx", "12", {
        "1201": "내비게이션 문화 관광 검색량", "1202": "내비게이션 레저 스포츠 검색량", "1203": "내비게이션 역사 관광 검색량", "1204": "내비게이션 체험 관광 검색량", "1205": "내비게이션 자연 관광 검색량"}),
    "관광객 다양성": ("관광 다양성", "AreaTarDivService/areaTouDivList", "touDivIx", "31", {f"310{n}": f"{n}0대 방문객수" for n in range(1, 8)}),
    "소비 다양성": ("관광 다양성", "AreaTarDivService/areaExpDivList", "expDivIx", "32", {f"320{n}": f"{n}0대 소비액" for n in range(1, 8)}),
    "국제 다양성": ("관광 다양성", "AreaTarDivService/areaIntlDivList", "intlDivIx", "33", {"3301": "외국인 소비액", "3302": "외국인 방문자수", "3303": "외국인 방문객 국적 다양성"}),
}
MERGED_NOTE = "2026년 7월부터 광주와 전남이 전남광주통합특별시로 합쳐져, 그 뒤의 시도 값은 region='전남광주'로 봅니다."


def source(dataset: str, detail: str) -> dict[str, Any]:
    num, title = od.DATASETS[dataset]
    return {"provider": title.split("_")[0], "dataset": dataset, "link": od.page_url(dataset), "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "citation": f"출처: {title.split('_')[0]}, {dataset}({detail}), 공공데이터포털 {od.page_url(dataset)}", "license_note": "공공데이터포털 표시: 이용허락범위 제한 없음. 출처를 밝힙니다.", "notice": EXT_NOTICE}


def day(value: str | None, name: str, end: bool) -> date | None:
    """'2026-10-03', '2026-10', '2026' → 날짜. 달이나 해만 쓰면 그 처음이나 끝"""
    if value is None or not str(value).strip():
        return None
    s = re.sub(r"\D", "", str(value))
    try:
        if len(s) == 4:
            return date(int(s), 12, 31) if end else date(int(s), 1, 1)
        if len(s) == 6:
            y, m = int(s[:4]), int(s[4:])
            return date(y, m, calendar.monthrange(y, m)[1] if end else 1)
        return datetime.strptime(s, "%Y%m%d").date()
    except ValueError:
        raise ToolError(f"{name}는 '2026-10-03' 또는 '2026-10'처럼 적어 주세요.") from None


def spread(rows: list[dict[str, Any]], keys: list[str]) -> list[dict[str, Any]]:
    """keys로 묶어 현지인·외지인·외국인의 하루 평균과 합. 하루 평균은 그 묶음에 자료가 있는 날수로 나눈다."""
    acc: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in rows:
        a = acc.setdefault(tuple(r[k] for k in keys), {"days": defaultdict(set), "sum": defaultdict(float)})
        a["days"][r["who"]].add(r["date"])
        a["sum"][r["who"]] += r["n"]
    out = []
    for k, a in acc.items():
        out.append({**dict(zip(keys, k, strict=True)), "days": max(len(d) for d in a["days"].values()),
                    "daily_average": {w: round(a["sum"][w] / len(a["days"][w])) for w in WHO.values() if a["days"][w]}, "sum_of_days": {w: round(a["sum"][w]) for w in WHO.values() if a["days"][w]}})
    return out


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def tour_region_visitors(region: str | None = None, district: str | None = None, start: str | None = None, end: str | None = None, by: str = "total") -> dict[str, Any]:
        """시도·시군구의 방문자 수(한국관광공사, 이동통신 추정)를 현지인·외지인·외국인으로 나눠 본다. 2018년 1월부터 날짜별 자료.

        - region: 시도(예 '강원'). 비우면 모든 시도를 견준다. 2026년 7월부터는 '전남광주'
        - district: 시군구(예 '강릉'). region과 함께 적는다
        - start, end: 기간(예 '2026-10', '2026-10-03'). 비우면 두 달 전 한 달. 시군구는 최대 186일, 시도는 최대 5년
        - by: total(기간 전체) | month | day | weekday(요일) | district(그 시도의 시군구를 견줌)
        지역을 견줄 때는 daily_average(하루 평균)를 쓴다. 관광객 수라고 쓰지 않고 '방문자 수(이동통신 추정)'라고 밝힌다. 방한 외래관광객 수는 tour_visitor_counts를 쓴다.
        """

        async def run() -> dict[str, Any]:
            kinds = ("total", "month", "day", "weekday", "district")
            if by not in kinds:
                raise ToolError(f"by는 {', '.join(kinds)} 중 하나입니다.")
            if (district or by == "district") and not region:
                raise ToolError("시군구를 보려면 region에 시도를 적어 주세요(예 region='강원', district='강릉').")
            if district and by == "district":
                raise ToolError("by='district'는 그 시도의 시군구를 모두 견줍니다. district를 비워 주세요.")
            y, m = default_month()
            a, z = day(start, "start", False), day(end, "end", True)
            a = a or (z.replace(day=1) if z else date(y, m, 1))
            z = z or (day(start, "start", True) if start else day(f"{y}{m:02d}", "end", True))
            assert a and z
            if a > z:
                raise ToolError("start가 end보다 늦습니다.")
            if a < date(2018, 1, 1):
                raise ToolError("이 자료는 2018년 1월 1일부터 있습니다.")
            local = bool(district) or by == "district"
            if (z - a).days + 1 > (186 if local else 1830):
                raise ToolError("시군구 자료는 한 번에 186일까지입니다. 기간을 나눠 주세요." if local else "시도 자료는 한 번에 5년까지입니다. 기간을 나눠 주세요.")
            codes: dict[str, str] | None = None
            if district:
                codes = od.find_districts(region or "", district)
            elif by == "district":
                codes = od.districts(region or "")
            elif region:
                codes = {c: "" for c in od.sido_codes(region)[:1]}
            client = get_ext_client("opendata")
            path = KTO + ("DataLabService/locgoRegnVisitrDDList" if local else "DataLabService/metcoRegnVisitrDDList")
            key = f"visitors:{path}:{a}:{z}:{','.join(sorted(codes)) if codes else '*'}"
            rows = client.remembered(key)
            if rows is None:
                got = await client.rows("지역별 방문자 수", path, {"startYmd": f"{a:%Y%m%d}", "endYmd": f"{z:%Y%m%d}"}, size=10000, max_pages=20)
                if got["truncated"]:
                    raise ToolError("자료가 너무 많아 끝까지 받지 못했습니다. 기간을 줄여 주세요.")
                rows = [{"region": r.get("signguNm") or r.get("areaNm"), "date": f"{r['baseYmd'][:4]}-{r['baseYmd'][4:6]}-{r['baseYmd'][6:]}", "weekday": r["daywkDivNm"], "who": WHO[str(r["touDivCd"])], "n": float(r["touNum"])}
                        for r in got["items"] if codes is None or str(r.get("signguCode") or r.get("areaCode")) in codes]
                client.remember(key, rows)
            for r in rows:
                r["month"] = r["date"][:7]
            keys = {"total": ["region"], "district": ["region"], "month": ["region", "month"], "day": ["region", "date"], "weekday": ["region", "weekday"]}[by]
            table = spread(rows, keys)
            if by in ("total", "district"):
                table.sort(key=lambda r: -r["daily_average"].get("외지인", 0))
            elif by == "weekday":
                table.sort(key=lambda r: (r["region"], "월화수목금토일".index(r["weekday"][0])))
            else:
                table.sort(key=lambda r: (r["region"], r[keys[-1]]))
            have = sorted({r["date"] for r in rows})
            out: dict[str, Any] = {"region": region or "모든 시도", "district": district, "from": have[0] if have else str(a), "to": have[-1] if have else str(z), "by": by, "count": len(table), "rows": table[:400], "cautions": [VISITOR_NOTE] + ([ADD_NOTE] if local else [])}
            notes = []
            if not have:
                notes.append("이 기간의 자료가 없습니다. 한 달쯤 늦게 올라옵니다." + (" " + MERGED_NOTE if region and od.sido_codes(region)[0] in ("29", "46") else ""))
            elif len(have) < (z - a).days + 1:
                notes.append(f"{(z - a).days + 1}일 가운데 {len(have)}일의 자료만 있습니다({have[0]}~{have[-1]}).")
            if len(table) > 400:
                notes.append(f"{len(table)}줄 중 400줄만 보였습니다. 지역이나 기간을 좁혀 주세요.")
            if len({r["region"] for r in rows}) > 1 and district:
                notes.append("기간 안에 행정구역이 바뀌어 이름이 다른 줄이 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = source("지역별 방문자 수", f"{out['from']}~{out['to']}")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def tour_region_index(region: str, kind: str = "체류 강도", district: str | None = None, start_month: str | None = None, end_month: str | None = None, detail: str | None = None) -> dict[str, Any]:
        """시도·시군구의 관광 수요 지표(한국관광공사 데이터랩)를 달마다 본다. 2020년부터.

        - region: 시도(예 '제주'), district: 시군구(예 '서귀포'). district를 비우면 시도와 그 안의 시군구를 모두 준다
        - kind: 체류 강도 | 소비 강도 | 서비스 수요 | 문화자원 수요 | 관광객 다양성 | 소비 다양성 | 국제 다양성
        - start_month, end_month: 기간(예 '2026-01'). 비우면 두 달 전 한 달. 최대 24개월
        - detail: 비우면 종합 지수, '전체'면 세부 지표 모두, 또는 세부 지표 이름 일부(예 '숙박', '20대', '외국인')
        모두 환산한 지수이므로 사람 수나 금액으로 쓰지 않는다. 실제 방문자 수는 tour_region_visitors로 본다.
        """

        async def run() -> dict[str, Any]:
            k = next((n for n in INDEXES if n.replace(" ", "") == "".join(kind.split())), None)
            if k is None:
                raise ToolError(f"kind는 {', '.join(INDEXES)} 중 하나입니다.")
            dataset, path, head, total, parts = INDEXES[k]
            want = "".join((detail or "").split())
            picked = {total: f"{k} 종합 지수"} if not want else parts if want == "전체" else {c: n for c, n in parts.items() if want in n.replace(" ", "")}
            if not picked:
                raise ToolError(f"'{detail}' 세부 지표가 없습니다. {k}의 세부 지표: {', '.join(parts.values())}")
            s, e = parse_month(start_month, "start_month"), parse_month(end_month, "end_month")
            e = e or (s if s else default_month())
            s = s or e
            months = []
            while s <= e and len(months) <= 24:
                months.append(f"{s[0]}{s[1]:02d}")
                s = _shift(s, 1)
            if not months or len(months) > 24 or len(months) * len(picked) > 60:
                raise ToolError("기간은 한 달부터 24개월까지이고, 달 수와 세부 지표 수를 곱해 60을 넘지 않아야 합니다.")
            areas = od.sido_codes(region)
            codes = set(od.find_districts(region, district) if district else od.districts(region)) | (set() if district else {"0"})
            client, rows, none = get_ext_client("opendata"), [], []
            for m in months:
                n = len(rows)
                for area in ["12"] if areas[0] in ("12", "29", "46") and m >= "202607" else [a for a in areas if a != "12"]:
                    for c, label in picked.items():
                        key = f"index:{c}:{m}:{area}"
                        items = client.remembered(key)
                        if items is None:
                            items = client.remember(key, (await client.rows(dataset, KTO + path, {"baseYm": m, "areaCd": area, f"{head}Cd": c}, size=1000, max_pages=2))["items"])
                        for r in items:
                            whole = str(r["signguCd"]) == "0"
                            if str(r["signguCd"]) in codes and not (whole and area != areas[0]):
                                rows.append({"month": f"{m[:4]}-{m[4:]}", "region": r["areaNm"], "district": None if whole else r["signguNm"], "indicator": label, "value": to_number(r[f"{head}Val"])})
                if len(rows) == n:
                    none.append(f"{m[:4]}-{m[4:]}")
            out: dict[str, Any] = {"region": region, "district": district, "kind": k, "count": len(rows), "rows": rows[:600], "details_available": list(parts.values()), "cautions": [INDEX_NOTE]}
            notes = []
            if none:
                notes.append(f"자료가 없는 달: {', '.join(none)}. 한 달쯤 늦게 올라옵니다.")
            if areas[0] in ("29", "46") and months[-1] >= "202607":
                notes.append(MERGED_NOTE)
            if len(rows) > 600:
                notes.append(f"{len(rows)}줄 중 600줄만 보였습니다. district나 기간을 좁혀 주세요.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = source(dataset, f"{k}, {months[0]}~{months[-1]}")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def tour_spot_crowding(region: str, district: str, spot: str | None = None, limit: int = 20) -> dict[str, Any]:
        """시군구의 관광지마다 앞으로 30일 동안 얼마나 붐빌지 예측한 값(한국관광공사)을 본다.

        - region: 시도(예 '서울'), district: 시군구(예 '종로구')
        - spot: 관광지 이름 일부(예 '경복궁'). 적으면 날짜별 값을, 비우면 관광지마다 가장 붐비는 날을 준다
        - limit: 관광지 수(기본 20, 최대 100)
        집중률은 그 관광지의 가장 붐비는 때를 100으로 본 값이라, 서로 다른 관광지의 방문자 수를 견줄 수 없다. 예측값임을 밝힌다.
        """

        async def run() -> dict[str, Any]:
            client, items = get_ext_client("opendata"), []
            for c in [c for c in od.find_districts(region, district) if "until" not in od.region_table()["districts"][c]]:
                got = await client.rows("관광지 집중률 예측", KTO + "TatsCnctrRateService/tatsCnctrRatedList", {"areaCd": c[:2], "signguCd": c}, size=10000, max_pages=3)
                items += got["items"]
            by: dict[str, list[tuple[str, float]]] = defaultdict(list)
            for r in items:
                if not spot or "".join(spot.split()) in "".join(r["tAtsNm"].split()):
                    by[r["tAtsNm"]].append((f"{r['baseYmd'][:4]}-{r['baseYmd'][4:6]}-{r['baseYmd'][6:]}", float(r["cnctrRate"])))
            n = _clamp(limit, 1, 100)
            spots = []
            for name, v in list(by.items())[:n]:
                v.sort()
                top = max(v, key=lambda x: x[1])
                spots.append({"spot": name, "busiest": {"date": top[0], "rate": top[1]}, "average": round(sum(x for _, x in v) / len(v), 1), **({"days": [{"date": d, "rate": x} for d, x in v]} if spot and len(by) <= 5 else {})})
            days = sorted({d for v in by.values() for d, _ in v})
            out: dict[str, Any] = {"region": region, "district": district, "from": days[0] if days else None, "to": days[-1] if days else None, "matched": len(by), "spots": spots,
                                   "cautions": ["2018년부터의 이동통신 방문 기록으로 만든 예측값입니다. 집중률은 관광지마다 가장 붐비는 때를 100으로 본 것이라 관광지끼리 방문자 수를 견줄 수 없습니다."]}
            if not by:
                out["note"] = "맞는 관광지가 없습니다. spot을 비우면 이 시군구에 있는 관광지를 볼 수 있습니다."
            elif len(by) > n:
                out["note"] = f"{len(by)}곳 중 {n}곳만 보였습니다."
            out["source"] = source("관광지 집중률 예측", f"{region} {district}, 조회일부터 30일")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def tour_related_spots(region: str, district: str, spot: str | None = None, month: str | None = None, category: str | None = None, limit: int = 10) -> dict[str, Any]:
        """시군구의 관광지와 함께 찾는 연관 관광지·음식점·숙박(한국관광공사, 내비게이션 기준)을 순위로 본다.

        - region: 시도(예 '강원'), district: 시군구(예 '강릉')
        - spot: 관광지 이름 일부(예 '경포'). 비우면 이 시군구의 관광지 이름 목록
        - month: 기준 달(예 '2026-10'). 비우면 두 달 전
        - category: 관광지 | 음식 | 숙박 등 대분류 이름 일부로 거르기
        - limit: 관광지마다 보일 순위 수(기본 10, 최대 50)
        차로 이동한 기록만 센다. 순위만 있고 이동한 사람 수는 없다.
        """

        async def run() -> dict[str, Any]:
            ym = parse_month(month, "month") or default_month()
            m, client, items = f"{ym[0]}{ym[1]:02d}", get_ext_client("opendata"), []
            for c in od.find_districts(region, district):
                items += (await client.rows("연관 관광지", KTO + "TarRlteTarService1/areaBasedList1", {"baseYm": m, "areaCd": c[:2], "signguCd": c}, size=10000, max_pages=3))["items"]
            names = list(dict.fromkeys(r["tAtsNm"] for r in items))
            out: dict[str, Any] = {"region": region, "district": district, "month": f"{m[:4]}-{m[4:]}"}
            hit = [n for n in names if spot and "".join(spot.split()) in "".join(n.split())]
            if hit:
                n = _clamp(limit, 1, 50)
                out["spots"] = [{"spot": name, "related": [{"rank": to_number(r["rlteRank"]), "name": r["rlteTatsNm"], "region": f"{r['rlteRegnNm']} {r['rlteSignguNm']}", "category": f"{r['rlteCtgryLclsNm']} > {r['rlteCtgrySclsNm']}"}
                                                          for r in sorted((r for r in items if r["tAtsNm"] == name and (not category or category in str(r["rlteCtgryLclsNm"]))), key=lambda r: int(r["rlteRank"]))[:n]]} for name in hit[:10]]
            else:
                out["spot_names"] = names[:200]
                out["note"] = "이 달의 자료가 없습니다. 2025년 자료부터 확인했고 한 달쯤 늦게 올라옵니다." if not names else f"'{spot}'에 맞는 관광지가 없습니다. spot_names에서 골라 주세요." if spot else "spot에 이름을 적으면 연관 관광지를 봅니다."
            out["cautions"] = ["티맵 내비게이션으로 차로 이동한 기록만 센 것입니다. 걷거나 대중교통을 쓴 이동은 들어 있지 않습니다."]
            out["source"] = source("연관 관광지", f"{region} {district}, {m}")
            return out

        return await _guard(run)
