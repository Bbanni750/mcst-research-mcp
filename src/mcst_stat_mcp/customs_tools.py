"""관세청 수출입실적 도구: trade_by_country. server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import customs
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .tour_tools import month_range, ym_param, ym_text

GOODS_ONLY = (
    "세관을 지난 '물품'만 센 통계입니다. 음원·영상·게임·웹툰의 저작권료나 온라인 서비스 수출은 들어 있지 않으므로 "
    "'콘텐츠산업 수출액'으로 쓰면 안 됩니다(콘텐츠산업 수출은 문화셈터의 콘텐츠산업조사를 확인)."
)
BASIS_NOTE = "수출은 FOB, 수입은 CIF 기준 미국 달러, 중량은 순중량 kg입니다. 신고 정정이 반영되어 지난 값이 나중에 바뀔 수 있습니다."


def customs_source(months: list[str]) -> dict[str, Any]:
    return {
        "provider": "관세청(공공데이터포털)",
        "dataset": "품목별 국가별 수출입실적",
        "months": f"{months[0]}~{months[-1]}" if len(months) > 1 else months[0],
        "link": customs.SITE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 관세청 품목별 국가별 수출입실적(공공데이터포털, {customs.SITE_URL})",
        "license_note": "이용허락범위(공공데이터포털 표시): 제한 없음.",
        "data_note": BASIS_NOTE,
        "notice": "관세청과 무관한 비공식 도구입니다. 합계는 이 도구가 API 응답을 더한 값입니다.",
    }


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def trade_by_country(
        hs_code: str,
        country: str,
        start_month: str | None = None,
        end_month: str | None = None,
        item_limit: int = 20,
    ) -> dict[str, Any]:
        """품목(HS코드)과 국가를 정해 월별 수출입 금액·중량을 관세청 통계에서 가져온다(인증키 DATA_GO_KR_API_KEY, 활용신청 따로 필요).

        - hs_code: HS코드 2·4·6·10자리(예 49=인쇄서적·신문, 4901=서적, 92=악기, 97=예술품·골동품, 9701=회화, 9504=게임용구)
        - country: 국가 이름이나 두 글자 코드(예 '미국', 'US'). 한 번에 한 나라
        - start_month, end_month: 년월(예 '2026-01'). 한 번에 최대 12개월. 비우면 두 달 전 한 달
        - item_limit: items에 보일 세부 품목 수(기본 20, 최대 100)
        months는 월별 합, total은 기간 합, items는 세부 품목별 기간 합(수출+수입이 큰 순서)이다.
        물품 통계라 음원·영상·게임 저작권 수출은 없다. '콘텐츠 수출액'이라고 하지 말고 cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            hs = re.sub(r"[\s.\-]", "", str(hs_code or ""))
            if not re.fullmatch(r"\d{2}|\d{4}|\d{6}|\d{10}", hs):
                raise ToolError("hs_code는 숫자 2·4·6·10자리여야 합니다(예: 49, 9701).")
            code = customs.resolve_country(country)
            yms = month_range(start_month, end_month, 12)
            items = await get_ext_client("customs").fetch(
                {"strtYymm": ym_param(yms[0]), "endYymm": ym_param(yms[-1]), "cntyCd": code, "hsSgn": hs})
            rows, dropped = customs.split_rows(items)
            notes: list[str] = []
            if dropped:
                notes.append("이중으로 더해지지 않게 원본의 합계 줄(또는 상위 품목 줄)은 뺐습니다.")
            wanted = [ym_text(m) for m in yms]
            by_month = [{"month": m, **customs.total(got)} for m in wanted if (got := [r for r in rows if r["month"] == m])]
            missing = [m for m in wanted if m not in {b["month"] for b in by_month}]
            if missing:
                notes.append(f"값이 없는 달: {', '.join(missing)}. 거래가 없었거나 아직 집계되지 않은 달이며 0으로 단정하지 않습니다.")
            if not rows:
                notes.append("자료가 한 줄도 없습니다. 쓰이지 않는 HS코드를 넣어도 이렇게 나오므로, 더 짧은 코드(4·6자리)로 품목이 있는지 먼저 확인하세요.")
            groups: dict[str, list[dict[str, Any]]] = {}
            for r in rows:
                groups.setdefault(r["hs_code"], []).append(r)
            detail = [{"hs_code": c, "name": g[0]["name"], **customs.total(g)} for c, g in groups.items()]
            detail.sort(key=lambda d: (d["export_usd"] or 0) + (d["import_usd"] or 0), reverse=True)
            limit = _clamp(item_limit, 1, 100)
            if len(detail) > limit:
                notes.append(f"세부 품목 {len(detail)}개 중 금액이 큰 {limit}개만 보였습니다(합계에는 모두 들어 있음).")
            out: dict[str, Any] = {
                "conditions": {"hs_code": hs, "country": customs.COUNTRIES.get(code, code), "country_code": code,
                               "months": wanted},
                "total": customs.total(rows) if rows else None,
                "months": by_month,
                "items": detail[:limit],
                "cautions": [GOODS_ONLY, BASIS_NOTE],
            }
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = customs_source(wanted)
            return out

        return await _guard(run)
