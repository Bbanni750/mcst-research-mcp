"""콘텐츠 분야 무역 도구: content_trade_codes(코드북), content_goods_trade(상품), content_service_trade(서비스). server.py가 register(mcp)로 등록한다."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import content_codes as cc
from . import customs, ecos
from .customs_tools import BASIS_NOTE, customs_source
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .tour_tools import month_range, ym_param, ym_text

GOODS = "세관을 지난 물건만 센 값입니다. 게임·음원·영상의 저작권료나 온라인 서비스 수출은 들어 있지 않으므로 '콘텐츠산업 수출액'으로 쓰면 안 됩니다(서비스 수출은 content_service_trade)."
SCOPE = "콘텐츠 분야 상품의 범위는 한국문화관광연구원 보고서의 코드북을 따른 것으로, 국가 공식 분류가 아닙니다."
REPORT = ("보고서(콘텐츠산업 동향 인덱스)는 한국무역협회 K-stat을 가공한 값입니다. 여기는 관세청 자료라, 나라별 값은 거의 같지만 세계 합계의 수출은 보고서보다 작을 수 있습니다.")
EXPORT_ONLY = ("콘텐츠산업별 표는 콘텐츠 업종에 속한 국내 업체의 거래만 셉니다. 다른 업종이 들여온 콘텐츠가 빠져 있어 수입이나 수지로 쓰면 틀리므로 수출만 돌려줍니다. "
               "콘텐츠의 수입과 수지는 kind='유형'(멀티미디어 저작권, 멀티미디어 제작 서비스)이나 kind='저작권'으로 보세요.")
NOT_SURVEY = "외환이 오간 기록을 바탕으로 한 서비스 거래입니다. 굿즈 같은 상품 수출과 해외 자회사를 통한 매출은 빠져 있어, 문화체육관광부 콘텐츠산업조사의 수출액과 기준이 다릅니다. 두 값을 더하거나 이어서 비교하지 않습니다."
PRELIM = "최근 값은 잠정치이며, 확정하거나 소급해 고치면 예전에 본 값과 달라질 수 있습니다."
REGION_TOTAL = "지역별 표는 콘텐츠만이 아니라 지식서비스 전체(특허, 연구개발, 컨설팅 등 포함) 금액입니다. 나라별로 나눈 콘텐츠산업 수출은 한국은행이 공개한 표에 없습니다."
CYCLES = {"연": "A", "연간": "A", "a": "A", "반기": "S", "s": "S", "분기": "Q", "q": "Q"}


def book_source() -> dict[str, Any]:
    b = cc.book()
    return {"provider": "한국문화관광연구원", "dataset": b["title"], "citation": f"출처: {b['from']}", "license_note": b["license"],
            "notice": "보고서 부록을 옮긴 것입니다. 품목번호는 바뀔 수 있으니 관세청 자료에서 확인하세요."}


def service_period(value: str | None, cycle: str, last: bool) -> str:
    """'2025', '2026상반기', '2026S1', '2026Q2', '2026년 2분기' → ECOS 시점"""
    t = date.today()
    if value is None or not str(value).strip():
        y, sub = (t.year if last else t.year - 3), None
    else:
        s = re.sub(r"[\s년.\-]", "", str(value)).upper()
        m = re.fullmatch(r"(\d{4})(?:(상반기|하반기)|S([12])|Q([1-4])|([1-4])분기)?", s)
        if not m:
            raise ToolError("기간은 '2025', '2026 상반기', '2026 2분기' 가운데 한 꼴로 적어 주세요.")
        y = int(m[1])
        half = {"상반기": 1, "하반기": 2}.get(m[2] or "") or (int(m[3]) if m[3] else None)
        quarter = int(m[4] or m[5]) if m[4] or m[5] else None
        if (half and cycle != "S") or (quarter and cycle != "Q"):
            raise ToolError("기간의 꼴이 주기(cycle)와 맞지 않습니다. 반기는 '2026 상반기', 분기는 '2026 2분기', 연간은 '2025'로 적어 주세요.")
        sub = half or quarter
    if y < ecos.FIRST_YEAR:
        raise ToolError(f"자료는 {ecos.FIRST_YEAR}년부터 있습니다.")
    if cycle == "A":
        return str(y)
    return f"{y}{cycle}{sub or ({'S': 2, 'Q': 4}[cycle] if last else 1)}"


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def content_trade_codes(category: str | None = None, keyword: str | None = None, current_only: bool = False) -> dict[str, Any]:
        """콘텐츠 분야 상품의 관세청 품목번호(HS 10자리) 코드북을 보여 준다(인증키 필요 없음).

        음반물, 콘서트 응원도구, 포토카드, 영상물, 서적, 잡지 및 정기간행물, 게임용품 7개 분류. 한국문화관광연구원 보고서 부록을 옮긴 것이다.
        - category: 분류 이름(예 '음반물', '포토카드')
        - keyword: 품목 이름이나 품목번호 앞자리(예 '그림책', '4902')
        - current_only: true면 지금 쓰는 번호만(2012년과 2022년에 바뀐 옛 번호를 뺌)
        금액은 content_goods_trade로 조회한다.
        """

        async def run() -> dict[str, Any]:
            q = cc.norm(keyword or "")
            out = []
            for c in ([cc.find_category(category)] if category else cc.book()["categories"]):
                codes = [{"hs_code": k["hs"], "name": k["name"], "period": cc.period(k)} for k in c["codes"]
                         if not (current_only and k["to"]) and (not q or q in cc.norm(k["name"]) or k["hs"].startswith(q))]
                if codes:
                    out.append({"category": c["name"], "count": len(codes), "codes": codes, **({"caution": c["caution"]} if c["caution"] else {})})
            res: dict[str, Any] = {"count": sum(c["count"] for c in out), "categories": out, "cautions": [SCOPE, GOODS], "source": book_source()}
            if not out:
                res["note"] = "맞는 품목이 없습니다. 더 짧은 말이나 다른 분류로 찾아 보세요."
            return res

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def content_goods_trade(category: str | None = None, country: str | None = None, start_month: str | None = None, end_month: str | None = None, top: int = 10) -> dict[str, Any]:
        """콘텐츠 분야 상품(음반물, 응원도구, 포토카드, 영상물, 서적, 잡지, 게임용품)의 수출·수입·수지를 분류별로 더해 준다(관세청, 인증키 DATA_GO_KR_API_KEY).

        - category: 분류 이름. 비우면 7개 분류 모두
        - country: 국가 이름이나 두 글자 코드. 비우면 전 세계 합계와 많이 거래한 나라
        - start_month, end_month: 년월(예 '2026-01'). 한 번에 최대 12개월. 비우면 두 달 전 한 달
        - top: 나라를 비웠을 때 보일 나라 수(기본 10, 최대 50)
        금액은 미국 달러. 물건만 센 통계이므로 cautions를 함께 알린다. 어떤 품목을 더했는지는 content_trade_codes로 본다.
        """

        async def run() -> dict[str, Any]:
            cats = [cc.find_category(category)] if category else cc.book()["categories"]
            code = customs.resolve_country(country) if country and country.strip() else None
            yms = month_range(start_month, end_month, 12)
            wanted = [ym_text(m) for m in yms]
            where = {k["hs"]: c["name"] for c in cats for k in c["codes"]}
            by_cat: dict[str, list[float]] = {c["name"]: [0, 0] for c in cats}
            by_month: dict[str, list[float]] = defaultdict(lambda: [0, 0])
            nations: dict[str, list[float]] = defaultdict(lambda: [0, 0])
            client = get_ext_client("customs")
            for hs in cc.prefixes(cats, yms[0][0], yms[-1][0]):
                items = await client.fetch({"strtYymm": ym_param(yms[0]), "endYymm": ym_param(yms[-1]), "hsSgn": hs, **({"cntyCd": code} if code else {})})
                total, got = None, [0.0, 0.0]
                for r in items:
                    v = [float(r.get("expDlr") or 0), float(r.get("impDlr") or 0)]
                    h = str(r.get("hsCd") or "")
                    if h == "-":
                        total = v
                        continue
                    got = [got[0] + v[0], got[1] + v[1]]
                    if h not in where:
                        continue
                    y = re.sub(r"\D", "", str(r.get("year")))
                    for box in (by_cat[where[h]], by_month[f"{y[:4]}-{y[4:6]}"], nations[str(r.get("statCdCntnKor1") or "").strip()]):
                        box[0] += v[0]
                        box[1] += v[1]
                if total is not None and got != total:
                    raise ToolError("관세청 자료를 끝까지 받지 못했습니다(품목의 합이 총계와 다름). 기간을 줄여 다시 시도해 주세요.")
            val = lambda v: {"export_usd": int(v[0]), "import_usd": int(v[1]), "balance_usd": int(v[0] - v[1])}  # noqa: E731
            missing = [m for m in wanted if m not in by_month]
            whole = [sum(v[i] for v in by_cat.values()) for i in (0, 1)]
            res: dict[str, Any] = {
                "conditions": {"categories": [c["name"] for c in cats], "country": customs.COUNTRIES.get(code, code) if code else "전 세계", "months": wanted},
                "total": val(whole) if by_month else None,
                "categories": [{"category": k, **val(v)} for k, v in by_cat.items()] if by_month else [],
                "months": [{"month": m, **val(by_month[m])} for m in wanted if m in by_month],
            }
            if not code and nations:
                n = _clamp(top, 1, 50)
                for key, i in (("top_export_countries", 0), ("top_import_countries", 1)):
                    res[key] = [{"country": k, **val(v)} for k, v in sorted(nations.items(), key=lambda z: -z[1][i])[:n] if v[i]]
                res["country_count"] = len(nations)
            if missing:
                res["note"] = f"값이 없는 달: {', '.join(missing)}. 거래가 없었거나 아직 집계되지 않은 달이며 0으로 단정하지 않습니다."
            res["cautions"] = [GOODS, SCOPE, *[f"{c['name']}: {c['caution']}" for c in cats if c["caution"]], REPORT, BASIS_NOTE]
            res["source"] = {**customs_source(wanted), "classification": book_source()["citation"].removeprefix("출처: ")}
            return res

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def content_service_trade(kind: str = "콘텐츠산업", flow: str | None = None, items: list[str] | None = None, cycle: str = "반기", start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """콘텐츠 분야 서비스 무역(저작권료, 게임·음악·방송 서비스 등)을 한국은행 지식서비스 무역통계에서 가져온다(인증키 ECOS_API_KEY).

        - kind: '콘텐츠산업'(출판·만화·음악·영화·게임·애니메이션·방송영상·광고·캐릭터·지식정보·콘텐츠솔루션·공연 12개 산업의 수출) |
          '유형'(멀티미디어 저작권, 멀티미디어 제작 서비스, 공연 및 전시 관련 서비스 등) | '저작권'(음악·영상저작권, 어문·연극저작권 등) | '지역'(나라별 지식서비스 전체)
        - flow: 수출 | 수입 | 수지. 비우면 셋 모두. '콘텐츠산업'은 수출만 있다
        - items: 항목 이름 일부(예 ['게임', '음악']). 비우면 모든 항목
        - cycle: 연 | 반기 | 분기. 자료는 2010년부터, 해마다 3월과 9월에 새로 나온다
        - start, end: '2024', '2026 상반기', '2026 2분기'. 비우면 최근 4년
        단위는 백만 달러. 나라와 산업을 함께 나눈 값은 공개되어 있지 않으므로 짐작해 답하지 않는다. cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            k = next((n for n in ecos.TABLES if cc.norm(kind).startswith(n) or n.startswith(cc.norm(kind) or "?")), None)
            if not k:
                raise ToolError("kind는 " + ", ".join(ecos.TABLES) + " 가운데 하나입니다.")
            cy = CYCLES.get(cc.norm(cycle))
            if not cy:
                raise ToolError("cycle은 연, 반기, 분기 가운데 하나입니다.")
            if flow and flow.strip() not in ecos.FLOWS:
                raise ToolError("flow는 수출, 수입, 수지 가운데 하나입니다.")
            flows = [flow.strip()] if flow else list(ecos.FLOWS)
            if k == "콘텐츠산업":
                if flow and flow.strip() != "수출":
                    raise ToolError(EXPORT_ONLY)
                flows = ["수출"]
            a, z = service_period(start, cy, False), service_period(end, cy, True)
            if a > z:
                raise ToolError("end가 start보다 앞입니다.")
            table, title = ecos.TABLES[k]
            client = get_ext_client("ecos")
            series: dict[tuple[str, str], dict[str, Any]] = {}
            names: dict[str, None] = {}
            units, periods = set(), set()
            for f in flows:
                for r in await client.series(table, cy, a, z, ecos.FLOWS[f]):
                    if k == "콘텐츠산업" and r["code"] not in ecos.CONTENT:
                        continue
                    names[r["name"]] = None
                    if items and not any(cc.norm(i) in cc.norm(r["name"]) for i in items if cc.norm(i)):
                        continue
                    series.setdefault((r["name"], f), {})[r["period"]] = r["value"]
                    units.add(r["unit"])
                    periods.add(r["period"])
            if items and names and not series:
                raise ToolError("맞는 항목이 없습니다. 다음 가운데 고르세요: " + ", ".join(names))
            res: dict[str, Any] = {
                "conditions": {"kind": k, "flows": flows, "cycle": {"A": "연", "S": "반기", "Q": "분기"}[cy], "periods": sorted(periods)},
                "unit": ", ".join(sorted(units)) or None,
                "series": [{"item": n, "flow": f, "values": dict(sorted(v.items()))} for (n, f), v in series.items()],
                "cautions": [*({"콘텐츠산업": [EXPORT_ONLY], "지역": [REGION_TOTAL]}.get(k, [])), NOT_SURVEY, PRELIM],
            }
            if not series:
                res["note"] = "그 기간의 자료가 없습니다. 상반기 값은 9월, 하반기 값은 이듬해 3월에 나옵니다."
            res["source"] = {
                "provider": "한국은행 경제통계시스템(ECOS)", "dataset": f"지식서비스 무역통계, {title}", "table_id": table, "link": ecos.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "citation": f"출처: 한국은행 경제통계시스템(ECOS), {title}, {ecos.SITE_URL}", "license_note": "이용허락범위 제한 없음(공공데이터포털 표시). 출처를 밝힙니다.",
                "notice": "한국은행과 무관한 비공식 도구입니다.",
            }
            return res

        return await _guard(run)
