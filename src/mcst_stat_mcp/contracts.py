"""모든 도구가 함께 지키는 입력 약속과 시간 제한. CitedServer.tool()이 도구를 등록할 때 apply()를 거친다.

- 모르는 입력 이름은 오류로 돌려준다. 그냥 두면 이름을 잘못 쓴 조건이 조용히 무시되어 전국 값이 지역 값처럼 나간다.
- 고를 수 있는 값(CHOICES)과 숫자 범위(RANGES)를 입력 규격(JSON Schema)에 적는다.
  범위를 벗어난 숫자는 여기서 막는다. 값의 다른 표기('도서관'→'공공도서관' 등)는 도구마다 받아 주므로 CHOICES는 도구가 직접 검사한다.
- 도구 하나가 쓰는 시간을 통틀어 제한한다. HTTP 제한 시간은 '다음 조각이 올 때까지'라서 조금씩 보내는 서버에는 듣지 않는다.
"""

from __future__ import annotations

import difflib
from typing import Any

import anyio
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools.base import Tool

_G2B = ("물품", "용역", "공사", "외자")
_PERMIT = ("영업", "휴업", "폐업", "취소", "제외", "전체")
_YEARBOOK = ("공연", "전시", "단행본", "상", "행사", "학술행사", "번역도서")
_DIRECTION = ("inbound", "outbound")
_STAT = ("auto", "distribution", "mean", "sum")

# 도구 설명에 'a | b | c'로 적은 값과 같아야 한다(tests/test_contracts.py가 견준다).
CHOICES: dict[str, dict[str, tuple[str, ...]]] = {
    "query_local_dataset": {"stat": _STAT},
    "query_remote_dataset": {"stat": _STAT},
    "kobis_box_office": {"period": ("daily", "weekly", "weekend", "weekdays"), "movie_type": ("all", "commercial", "diversity"), "nation": ("all", "korean", "foreign")},
    "kopis_search_performances": {"state": ("공연예정", "공연중", "공연완료", "01", "02", "03")},
    "kopis_stats": {"basis": ("performance", "booking"), "by": ("year", "month", "day", "weekday", "area", "genre", "performance", "venue", "price", "time")},
    "tour_visitor_counts": {"direction": _DIRECTION},
    "tour_visitor_details": {"direction": _DIRECTION, "group_by": ("sex", "age", "purpose", "port")},
    "emp_job_seeking": {"group_by": ("none", "month", "sex", "age", "occupation", "industry")},
    "emp_insured": {"group_by": ("none", "month", "sex", "age")},
    "emp_unemployment_benefit": {"group_by": ("none", "month", "sex", "age")},
    "content_service_trade": {"flow": ("수출", "수입", "수지"), "cycle": ("연", "반기", "분기")},
    "econ_get_data": {"cycle": ("연", "반기", "분기", "월", "일", "A", "S", "Q", "M", "SM", "D")},
    "permit_types": {"field": ("문화", "생활", "식품", "건강", "동물", "자원환경", "기타")},
    "permit_stats": {"by": ("status", "region", "licensed_year", "closed_year"), "status": _PERMIT},
    "permit_search": {"status": _PERMIT},
    "subsidy_budget": {"by": ("year", "ministry", "field", "section", "expense")},
    "subsidy_data": {"dataset": ("보조사업현황", "공모사업", "중앙부처별보조사업자현황", "분야부문별보조사업자현황", "내역사업현황", "보조사업자정보공시목록", "중요재산정보공시목록")},
    "bid_search": {"kind": _G2B},
    "bid_result": {"kind": _G2B[:3]},
    "contract_search": {"kind": _G2B},
    "policy_docs": {"field": ("문화체육관광", "문화예술", "관광", "체육", "국가유산", "문화체육관광일반")},
    "company_finance": {"statement": ("auto", "consolidated", "separate")},
    "tour_region_visitors": {"by": ("total", "month", "day", "weekday", "district")},
    "tour_region_index": {"kind": ("체류 강도", "소비 강도", "서비스 수요", "문화자원 수요", "관광객 다양성", "소비 다양성", "국제 다양성")},
    "weather_history": {"by": ("month", "day", "year")},
    "population_by_age": {"by": ("region", "district", "dong")},
    "library_search": {"kind": ("작은도서관", "공공도서관", "전문·특수도서관", "대학도서관", "초등학교", "중학교", "고등학교", "국립도서관"), "by": ("kind", "region", "opened")},
    "culture_facilities": {"kind": ("박물관", "미술관", "공공도서관", "국립도서관", "문예회관", "지방문화원", "문화의집", "생활문화센터", "문학관", "지역문화재단"), "by": ("region", "district", "owner", "year")},
    "sports_fund": {"kind": ("실적", "예산"), "by": ("project", "program", "item", "org", "year", "list")},
    "airport_passengers": {"flight": ("국내", "국제"), "direction": ("출발", "도착"), "by": ("day", "hour", "weekday", "month", "type")},
    "game_ratings": {"by": ("list", "rating", "genre", "platform", "company", "month", "rated_by")},
    "yearbook_stats": {"kind": _YEARBOOK, "by": ("year", "genre", "subgenre", "region", "district", "month", "category", "operator", "venue", "host"), "measure": ("count", "runs")},
    "yearbook_search": {"kind": _YEARBOOK},
    "yearbook_scan_search": {"field": ("문학", "시각예술", "국악", "양악", "연극", "무용"), "count_by": ("field", "section", "month", "region")},
}

# {도구: {입력: (가장 작은 값, 가장 큰 값)}}. 도구 안의 _clamp와 같은 값이다.
RANGES: dict[str, dict[str, tuple[int, int | None]]] = {
    "search_stat_tables": {"limit": (1, 100)},
    "describe_local_dataset": {"limit": (1, 300)},
    "describe_remote_dataset": {"limit": (1, 300)},
    "kobis_box_office": {"limit": (1, 10)},
    "kobis_search_movies": {"limit": (1, 100)},
    "kobis_search_people": {"limit": (1, 100)},
    "kobis_search_companies": {"limit": (1, 100)},
    "kopis_search_performances": {"rows": (1, 100)},
    "kopis_search_festivals": {"rows": (1, 100)},
    "kopis_search_venues": {"rows": (1, 100)},
    "kopis_stats": {"rows": (1, 100)},
    "tour_visitor_counts": {"top": (1, 100)},
    "tour_avg_stay": {"top": (1, 200)},
    "fiscal_search": {"limit": (1, 50)},
    "fiscal_get_data": {"rows": (1, 1000)},
    "bill_search": {"rows": (1, 100)},
    "assembly_search": {"limit": (1, 100)},
    "assembly_get_data": {"rows": (1, 1000)},
    "minutes_search": {"rows": (1, 50)},
    "minutes_hearing_audit": {"rows": (1, 100)},
    "council_minutes_search": {"rows": (1, 100)},
    "council_minutes_read": {"rows": (1, 30), "context": (0, 3)},
    "council_bill_search": {"rows": (1, 100)},
    "trade_by_country": {"item_limit": (1, 100)},
    "content_goods_trade": {"top": (1, 50)},
    "econ_search": {"limit": (1, 100)},
    "econ_describe": {"limit": (1, 300)},
    "econ_get_data": {"rows": (1, 1000)},
    "permit_search": {"rows": (1, 100)},
    "policy_news": {"rows": (1, 50)},
    "local_finance_search": {"limit": (1, 50)},
    "local_finance_get_data": {"rows": (1, 1000)},
    "subsidy_budget": {"limit": (1, 200)},
    "subsidy_projects": {"rows": (1, 200)},
    "subsidy_data": {"rows": (1, 200)},
    "bid_search": {"rows": (1, 100)},
    "bid_result": {"rows": (1, 50)},
    "contract_search": {"rows": (1, 100)},
    "policy_docs": {"rows": (1, 100)},
    "company_search": {"limit": (1, 50)},
    "transit_routes": {"rows": (1, 200)},
    "transit_passengers": {"rows": (1, 200)},
    "tour_spot_crowding": {"limit": (1, 100)},
    "tour_related_spots": {"limit": (1, 50)},
    "pension_workplaces": {"limit": (1, 20)},
    "library_search": {"limit": (1, 200), "opened_from": (1880, 2100), "opened_to": (1880, 2100)},
    "culture_facilities": {"limit": (1, 200)},
    "sports_fund": {"limit": (1, 200)},
    "game_ratings": {"limit": (1, 200)},
    "yearbook_stats": {"limit": (1, 200)},
    "yearbook_search": {"rows": (1, 100)},
    "yearbook_scan_search": {"rows": (1, 200), "month": (1, 12)},
    "find_datasets": {"limit": (1, 50)},
}

DEFAULT_SECONDS = 25.0
_MANY = 90.0  # 달·날짜·쪽마다 나눠 부르거나 기관 서버가 원래 느린 도구
SECONDS: dict[str, float | None] = {
    "load_local_files": None,  # 파일을 적재하는 도구라 도중에 끊지 않는다
    "query_local_dataset": _MANY, "query_remote_dataset": _MANY,
    "contract_search": 150.0,  # 하루치에 10~20초, 최대 5일
    **dict.fromkeys((
        "search_stat_tables", "subsidy_budget", "subsidy_projects", "subsidy_data", "bid_search", "bid_result", "policy_news", "policy_docs",
        "assembly_get_data", "local_finance_get_data", "council_minutes_search", "council_minutes_read", "council_bill_search",
        "emp_job_seeking", "emp_insured", "emp_unemployment_benefit", "tour_visitor_counts", "tour_visitor_details", "tour_avg_stay", "tour_balance",
        "tour_region_visitors", "tour_region_index", "trade_by_country", "content_goods_trade", "content_service_trade", "permit_stats", "permit_search",
        "company_finance", "transit_routes", "transit_passengers", "weather_history", "population_by_age", "pension_workplaces", "sports_fund",
        "airport_passengers", "game_ratings", "kopis_stats", "library_search", "get_api_key_guide",
    ), _MANY),
}


class CheckedTool(Tool):
    """입력 이름과 숫자 범위를 먼저 보고, 정한 시간 안에 끝나지 않으면 멈추는 도구."""

    async def run(self, arguments: dict[str, Any], context: Any, convert_result: bool = False) -> Any:
        if problem := check_arguments(self.name, self.parameters, arguments or {}):
            raise ToolError(problem)
        seconds = SECONDS.get(self.name, DEFAULT_SECONDS)
        if seconds is None:
            return await super().run(arguments, context, convert_result=convert_result)
        with anyio.move_on_after(seconds):
            return await super().run(arguments, context, convert_result=convert_result)
        raise ToolError(
            f"{self.name}: {seconds:g}초 안에 끝나지 않아 멈췄습니다. 기관 서버가 느리거나 멈춘 것일 수 있고, 자료가 없다는 뜻은 아닙니다. "
            "잠시 뒤 다시 부르거나 기간·지역을 좁혀 주세요."
        )


def check_arguments(tool: str, schema: dict[str, Any], arguments: dict[str, Any]) -> str | None:
    """잘못된 입력이면 고칠 방법을 담은 글을, 괜찮으면 None을 돌려준다."""
    known = list(schema.get("properties", {}))
    unknown = [k for k in arguments if k not in known]
    if unknown:
        said = []
        for k in unknown:
            near = difflib.get_close_matches(k, known, n=1)
            said.append(f"'{k}'" + (f"(혹시 {near[0]}?)" if near else ""))
        return f"{tool}에 없는 입력입니다: {', '.join(said)}. 조건이 빠진 채 조회하지 않도록 멈췄습니다. 쓸 수 있는 입력: {', '.join(known) or '없음'}"
    for name, (low, high) in ranges(tool, known).items():
        try:
            value = int(arguments[name])
        except (KeyError, TypeError, ValueError):
            continue  # 없거나 비었거나 숫자가 아닌 값은 형식 검사에 맡긴다
        if value < low or (high is not None and value > high):
            return f"{tool}의 {name}은(는) " + (f"{low}~{high} 사이" if high is not None else f"{low} 이상") + f"여야 합니다(받은 값 {value})."
    return None


def ranges(tool: str, known: list[str]) -> dict[str, tuple[int, int | None]]:
    page: dict[str, tuple[int, int | None]] = {"page": (1, None)} if "page" in known else {}
    return {**page, **RANGES.get(tool, {})}


def _branch(prop: dict[str, Any], kind: str) -> dict[str, Any]:
    """비울 수 있는 입력은 anyOf 안의 해당 형식 칸에 규칙을 적는다."""
    return next(b for b in [prop, *prop.get("anyOf", [])] if b.get("type") == kind)


def apply(tool: Tool) -> CheckedTool:
    props = tool.parameters["properties"]
    for name, values in CHOICES.get(tool.name, {}).items():
        _branch(props[name], "string")["enum"] = list(values)
    for name, (low, high) in ranges(tool.name, list(props)).items():
        spot = _branch(props[name], "integer")
        spot["minimum"] = low
        if high is not None:
            spot["maximum"] = high
    tool.parameters["additionalProperties"] = False
    return CheckedTool(**{f: getattr(tool, f) for f in Tool.model_fields})
