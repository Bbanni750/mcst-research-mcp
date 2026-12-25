"""교통카드 도구: transit_routes, transit_passengers. server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY(활용신청 두 건 필요)."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import transit
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

CARD = "버스와 도시철도의 교통카드 기록입니다. 자가용, 관광버스, 택시, 현금 이용은 들어 있지 않고, 이동 목적을 알 수 없으므로 관광객이나 관람객 수로 해석하면 안 됩니다."
FAR = "서울에서 부산이나 강릉처럼 먼 곳으로 간 이동이 거의 잡히지 않아, 고속열차·고속버스 이동은 빠진 것으로 보입니다. 지역 사이의 관광 이동 전체로 쓰면 안 됩니다."
ONLY = "출발지는 서울·인천·경기·부산·대구·광주·대전·울산·제주만 있습니다. 광주는 전남과 합쳐진 2026년 7월부터 자료가 없습니다."
STATION = ("이 자료의 합계는 전체 대중교통 이용량이 아닙니다. 서울 종로구 2026년 10월은 이용 인원이 312만인데 같은 기관의 이동 자료(transit_routes)에서는 출발이 1,436만 통행이었고, 까닭은 확인하지 못했습니다. "
           "크기 자체를 인용하거나 다른 시도와 견주지 말고, 같은 곳의 기간별 변화나 동네별 비중을 볼 때만 쓰세요. 두 자료의 값을 섞지 않습니다.")
EVENT = "읍면동은 법정동 기준이며, 그 동네의 모든 이용을 센 값입니다. 시설 방문객이 아닙니다. 행사 효과를 보려면 다른 날이나 다른 동네와 견주어야 합니다."
MERGE = "2026년 7월부터 광주와 전남이 전남광주통합특별시로 합쳐졌습니다. 시군구 이름은 그대로이지만 그 전 기간과는 자료의 묶음이 다릅니다."
HALF = "올해 자료는 나온 달까지만 더한 값입니다."


def transit_source(dataset: str, link: str, period: str) -> dict[str, Any]:
    return {
        "provider": "국토교통부(공공데이터포털)", "dataset": dataset, "period": period, "link": link, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 국토교통부, {dataset}, 공공데이터포털 {link}", "license_note": "이용허락범위 제한 없음(공공데이터포털 표시).", "notice": "국토교통부와 무관한 비공식 도구입니다.",
    }


def parse_period(value: str, daily: bool) -> str:
    d = re.sub(r"[\s.\-/]", "", str(value))
    ok = {4: "%Y", 6: "%Y%m", **({8: "%Y%m%d"} if daily else {})}
    try:
        when = datetime.strptime(d, ok[len(d)]).date()
    except (KeyError, ValueError):
        raise ToolError("period는 '2025'(한 해), '2026-10'(한 달)" + (", '2026-10-17'(하루)" if daily else "") + " 가운데 하나로 적어 주세요.") from None
    if when.year < transit.FIRST_YEAR:
        raise ToolError(f"자료는 {transit.FIRST_YEAR}년부터 있습니다.")
    if when > date.today():
        raise ToolError("아직 오지 않은 기간입니다.")
    return d


def shown(p: str) -> str:
    return "-".join(x for x in (p[:4], p[4:6], p[6:]) if x)


def recent_months(n: int) -> list[str]:
    t = date.today()
    out = []
    for i in range(1, n + 1):
        y, m = divmod(t.year * 12 + t.month - 1 - i, 12)
        out.append(f"{y}{m + 1:02d}")
    return out


NO_DATA = "자료가 없습니다. 달별 자료는 두 달쯤 늦게 나옵니다."


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def transit_routes(
        origin: str | None = None, destination: str | None = None, period: str | None = None, include_same_district: bool = False, rows: int = 30, page: int = 1,
    ) -> dict[str, Any]:
        """교통카드로 본 시군구 사이의 이동을 많은 순서로 보여 준다(국토교통부 최빈교통이용경로, 2024년부터).

        - origin: 출발지. 시도(예 '서울') 또는 시도와 시군구(예 '서울 종로구'). 서울·인천·경기·부산·대구·광주·대전·울산·제주만 있다
        - destination: 도착지 이름(예 '춘천', '경기 가평군', '강원'). origin을 비우고 이것만 넣으면 아홉 시도에서 온 이동을 모두 찾는다
        - period: '2025'(한 해) 또는 '2026-10'(한 달). 비우면 자료가 있는 가장 최근 달
        - include_same_district: true면 같은 시군구 안의 이동도 넣는다(기본은 뺀다)
        - rows: 한 쪽 줄 수(기본 30, 최대 200), page: 쪽 번호
        고속열차·자가용·관광버스가 빠지고 이동 목적을 알 수 없다. cautions를 반드시 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            if not (origin or "").strip() and not (destination or "").strip():
                raise ToolError("origin이나 destination 가운데 하나는 넣어 주세요.")
            client = get_ext_client("transit")
            froms, inner = list(transit.ORIGINS), ""
            if (origin or "").strip():
                head, _, inner = origin.strip().partition(" ")
                name = transit.sido(head)
                if name not in transit.ORIGINS:
                    raise ToolError(f"'{name}' 출발 자료는 없습니다. {ONLY} 도착지로는 찾을 수 있으니 destination에 넣어 보세요.")
                froms = [name]
            tries = [parse_period(period, False)] if period else recent_months(5)
            used, got = tries[0], []
            for used in tries:
                got = await client.routes(froms[0], used)
                if got:
                    break
            empty = [] if got else [froms[0]]
            for f in froms[1:]:
                more = await client.routes(f, used)
                got = got + more
                if not more:
                    empty.append(f)
            goal = [w for w in (destination or "").split()]
            short = {v: k for k, v in transit.LONG.items()}

            def arrives(r: dict[str, Any]) -> bool:
                text = f"{r['to_sido']} {r['to']}"
                return all(w in text or short.get(w, w) in text for w in goal)

            place = "".join(inner.split())
            hit = [r for r in got if place in "".join(str(r["from"]).split()) and arrives(r)]
            within = sum(r["trips"] for r in hit if r["same"])
            if not include_same_district:
                hit = [r for r in hit if not r["same"]]
            hit.sort(key=lambda r: -r["trips"])
            size, pg = _clamp(rows, 1, 200), max(1, int(page))
            part, trips = hit[(pg - 1) * size: pg * size], sum(r["trips"] for r in hit)
            by: dict[str, int] = defaultdict(int)
            for r in hit:
                by[r["to_sido"] if (origin or "").strip() else r["from_sido"]] += r["trips"]
            out: dict[str, Any] = {
                "origin": origin, "destination": destination, "period": shown(used), "unit": "통행", "matched": len(hit), "total_trips": trips, "page": pg,
                "rows": [{"from": f"{r['from_sido']} {r['from']}", "to": f"{r['to_sido']} {r['to']}", "trips": r["trips"], "share_pct": round(r["trips"] / trips * 100, 1) if trips else None} for r in part],
                "by_destination_sido" if (origin or "").strip() else "by_origin_sido": dict(sorted(by.items(), key=lambda x: -x[1])),
                "cautions": [CARD, FAR, ONLY],
            }
            if within and not include_same_district:
                out["same_district_trips"] = within
            notes = []
            if not got:
                notes.append(NO_DATA)
            elif empty:
                notes.append(f"{shown(used)}에 자료가 없는 출발지: {', '.join(empty)}.")
            if got and not hit:
                notes.append("조건에 맞는 이동이 목록에 없습니다. 이름을 확인해 보세요. 목록에 없다고 이동이 없었다는 뜻은 아닙니다.")
            if used == str(date.today().year):
                out["cautions"].append(HALF)
            if len(hit) > pg * size:
                notes.append(f"{len(hit):,}개 중 {len(part)}개입니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = transit_source("최빈교통이용경로데이터", transit.ROUTE_URL, shown(used))
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def transit_passengers(region: str, district: str, period: str, neighborhood: str | None = None, rows: int = 30) -> dict[str, Any]:
        """한 시군구의 버스·도시철도 이용 인원을 읍면동별, 이용자별, 교통수단별로 더한다(국토교통부 교통카드, 2024년부터).

        - region: 시도(예 '강원', '서울'), district: 시군구(예 '강릉시', '종로구')
        - period: '2026-10-17'(하루), '2026-10'(한 달), '2025'(한 해). 축제나 공연 날은 하루로 보고 다른 날과 견준다
        - neighborhood: 법정동·읍·면 이름(예 '혜화동'). 넣으면 그 동네만 더한다
        - rows: 읍면동 줄 수(기본 30, 최대 200)
        원자료가 커서 10~60초 걸릴 수 있다. 이용량 전체가 아니므로 같은 곳의 기간별 변화나 동네별 비중을 볼 때만 쓴다. 그 동네를 오간 모든 사람의 이용이며 관광객·관람객 수가 아니다. cautions를 반드시 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            p = parse_period(period, True)
            name = transit.sido(region)
            code = transit.sido_code(name, p)
            wanted = transit.find_district(code, district)
            got = await get_ext_client("transit").passengers(code, p, wanted)
            goal = "".join((neighborhood or "").split())
            cells = [c for c in got["cells"] if goal in "".join(c[1].split())]
            place, users, modes, parts = (defaultdict(int) for _ in range(4))
            for sgg, emd, user, mode, v in cells:
                place[(sgg, emd)] += v
                users[user] += v
                modes[mode] += v
                parts[wanted[sgg]] += v
            total, size = sum(place.values()), _clamp(rows, 1, 200)
            order = sorted(place.items(), key=lambda x: -x[1])
            many = len(parts) > 1
            out: dict[str, Any] = {
                "region": name, "district": list(parts) or list(wanted.values()), "neighborhood": neighborhood, "period": shown(p), "unit": "명(이용 횟수를 센 값)", "total": total,
                "by_neighborhood": [{**({"district": wanted[s]} if many else {}), "name": e, "passengers": v, "share_pct": round(v / total * 100, 1) if total else None} for (s, e), v in order[:size]],
                "by_user": dict(sorted(users.items(), key=lambda x: -x[1])), "by_mode": dict(sorted(modes.items(), key=lambda x: -x[1])), "cautions": [CARD, STATION, EVENT],
            }
            if many:
                out["by_district"] = dict(sorted(parts.items(), key=lambda x: -x[1]))
            if code in ("12", "29", "46"):
                out["cautions"].append(MERGE)
            if len(p) == 4 and p == str(date.today().year):
                out["cautions"].append(HALF)
            notes = []
            if got["truncated"]:
                out["cautions"].insert(0, f"자료가 너무 많아 {got['rows_read']:,}줄까지만 더했습니다. 합계가 실제보다 작으니 이 값을 쓰지 말고 구 하나나 더 짧은 기간으로 다시 조회하세요.")
            if not got["total_rows"]:
                notes.append(NO_DATA)
            elif not cells:
                notes.append("그 시군구나 동네의 줄이 없습니다. 법정동 이름인지 확인해 보세요." + (" 인천은 2026년 7월부터 중구·동구·서구가 제물포구·영종구·서해구·검단구로 바뀌었습니다." if code == "28" else ""))
            if len(order) > size:
                notes.append(f"읍면동 {len(order)}곳 중 많은 순서로 {size}곳입니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = transit_source("대중교통 이용인원수", transit.COUNT_URL, shown(p))
            return out

        return await _guard(run)
