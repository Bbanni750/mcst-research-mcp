"""MCP 서버 본체.

도구(tool)는 이 파일에 등록하고, 실제 일(API 호출, 데이터 가공)은 다른 모듈에 맡긴다.
주의: stdio 서버이므로 print()를 쓰면 안 된다. 로그는 logging(stderr)으로만 남긴다.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import (
    assembly_open_tools, assembly_tools, background_tools, citations, company_tools, content_tools, council_tools, customs_tools, dataset_tools, econ_tools, emp_tools, ext_tools, facility_tools, fiscal_tools, g2b_tools, game, library_tools, lofin_tools, minutes_tools, permit_tools, policydocs_tools, policynews_tools, region_tools, subsidy_tools, tour_tools, transit_tools, yearbook_scan_tools, yearbook_tools,
)
from .citations import CitedServer, SourceLog
from .client import McstApiError, McstClient
from .config import ConfigError, key_source, key_status, load_local_settings, load_settings
from .local.store import LocalDataError, LocalStore
from .search import MAX_CALLS, collect_tables, match_tables, normalize_text, split_keywords
from .source import CONTACT, NOTICE, SITE_URL, UNIT_NOTE, build_source, table_link
from .table import MAX_CELLS, SAMPLE_SIZE, ParsedTable, TableFilterError, filter_table, parse_table
from .tree import KIND_CLASS, KIND_TABLE, InvalidIdError, TreeIndex, kind_of, normalize_id, sort_rows

logger = logging.getLogger("mcst_stat_mcp")


@asynccontextmanager
async def _lifespan(_server: MCPServer) -> AsyncIterator[dict[str, Any]]:
    """서버가 끝날 때(연결이 끊길 때) 열어 둔 HTTP 연결을 닫아 프로세스가 깔끔하게 종료되게 한다."""
    try:
        yield {}
    finally:
        client = _state.client
        if isinstance(client, McstClient):  # 테스트용 가짜 클라이언트는 건드리지 않는다
            _state.client = None
            try:
                await client.aclose()
            except Exception as e:  # 종료 중 오류로 프로세스가 멈추지 않게
                logger.warning("HTTP 클라이언트 종료 중 오류: %s", type(e).__name__)
        await ext_tools.close_ext_clients()
        logger.info("mcst-stat MCP 서버 종료")


mcp = CitedServer(
    "mcst-stat",
    title="문화체육관광 연구자용 MCP",
    description=(
        "문화셈터(stat.mcst.go.kr) 통계표 Open API 조회, MDSS 원천데이터 로컬 집계, "
        "KOPIS(공연예술통합전산망)·KOBIS(영화관입장권통합전산망)·출입국관광통계(한국문화관광연구원)·열린재정(재정정보공개시스템)·EIS 고용행정통계·열린국회정보(의안·회의록)·관세청 수출입실적 Open API 조회를 하는 비공식 MCP 서버"
    ),
    instructions=(
        citations.INSTRUCTIONS +
        "[자료 찾기] 어느 기관에 자료가 있는지 모르거나 여러 기관의 자료가 필요하면 find_datasets로 먼저 찾고, 결과의 tool과 args로 이어서 조회한다. "
        "문화체육관광부 문화셈터의 승인통계 통계표를 찾아보고 수치를 조회한다. "
        "처음에는 list_stat_categories로 분야·통계 목록을 보고, browse_stat_tree로 분류를 내려가며 통계표를 찾는다. "
        "수치를 답할 때는 도구가 돌려준 출처(통계명, 통계표 ID, 기준연도, 링크)를 함께 밝힌다. "
        "인증키 오류가 나면 get_api_key_guide로 발급·입력 방법을 안내한다. "
        "공표 통계표에 없는 교차분석은 사용자가 내려받은 MDSS 원천데이터로 한다: load_local_files(적재) → "
        "list_local_datasets → describe_local_dataset(변수 확인) → query_local_dataset(가중 집계). "
        "원천데이터 집계 결과는 공표값이 아니라 로컬 집계임을 밝힌다. "
        "결과에 cautions(이 데이터의 주의사항)가 있으면 수치와 함께 반드시 사용자에게 알린다. "
        "공연(예매 순위·티켓판매·공연/공연장 정보)은 kopis_* 도구, 영화(박스오피스·영화 정보)는 kobis_* 도구로 조회한다. "
        "KOPIS 수치를 답할 때는 source.citation과 source.required_note(발권 분량 기준 집계 안내)를 함께 밝힌다. "
        "KOBIS 결과는 이용약관에 따라 다른 기관 수치와 섞지 말고 따로 보여 주며 출처를 밝힌다. "
        "방한 외래관광객·국민 해외관광객 수, 평균 체재일, 관광수지(월별 출입국 집계)는 tour_* 도구로 조회한다. "
        "이 값은 출입국 기록 집계라 문화셈터의 외래관광객조사·국민여행조사(표본조사)와 다르니 어느 자료인지 구분해 밝힌다. "
        "시도·시군구의 방문자 수는 tour_region_visitors(이동통신 추정, 하루 평균으로 비교), 관광 수요 지표는 tour_region_index(지수), 관광지가 붐빌 날은 tour_spot_crowding(예측), 함께 찾는 관광지는 tour_related_spots로 조회한다. "
        "문화시설의 수·이용자·직원은 culture_facilities(총람), 도서관을 이름·종류로 찾는 것은 library_search(작은도서관·학교·대학 포함), 국민체육진흥기금은 sports_fund, 공항 이용객은 airport_passengers, 게임 등급분류는 game_ratings로 조회한다. "
        "공휴일과 달마다 쉬는 날 수는 holidays, 지난 날씨는 weather_history, 시도·시군구·읍면동의 성별·나이별 주민등록 인구는 population_by_age, 회사의 국민연금 가입자 수는 pension_workplaces로 조회한다. "
        "방문자·관객의 변화를 공휴일이나 날씨 때문이라고 단정하지 않는다. "
        "예산·결산·세입·세출·국가채무 등 국가·지방 재정 수치는 열린재정 fiscal_* 도구로 조회한다: "
        "fiscal_search(데이터셋 찾기) → fiscal_describe(요청인자 확인) → fiscal_get_data(수치). "
        "열린재정 수치를 답할 때는 source.citation과 이용조건(source.license_note)을 밝힌다. "
        "시·군·구의 구인·구직·취업, 고용보험 피보험자·취득·상실, 실업급여 신청·지급(월별)은 EIS 고용행정통계 emp_* 도구로 조회한다"
        "(인증키 불필요, 줄을 더한 합계만 돌려줌, 한 번에 시·군·구 1곳). 답할 때 source.citation을 밝힌다. "
        "국회 의안(법률안·예산안 등)의 발의·심사·처리 현황은 bill_search(찾기) → bill_detail(심사 경과)로 조회하고 source.citation을 밝힌다. "
        "국회 위원회 회의록은 minutes_search(안건·위원회·날짜), 공청회·국정감사 회의록은 minutes_hearing_audit으로 찾는다. "
        "지방의회(시·도, 시·군·구) 회의록은 council_minutes_search로 찾아 council_minutes_read로 발언을 읽고, 조례안 등 지방의회 의안은 council_bill_search로 찾는다. "
        "국회의 회의록 도구는 목록과 PDF 링크만 주므로 발언 내용을 추측해 답하지 않는다. "
        "품목(HS코드)별·국가별 수출입 금액은 관세청 trade_by_country로 조회한다. 물품만 센 통계라 콘텐츠산업 수출액으로 쓰지 않는다. "
        "음반·응원도구·포토카드·영상물·책·잡지·게임용품처럼 콘텐츠 분야 상품의 품목번호는 content_trade_codes(코드북), 분류별 수출입은 content_goods_trade로 조회한다. "
        "게임·음악·방송·저작권 같은 콘텐츠 분야 서비스 무역은 content_service_trade(한국은행 지식서비스 무역통계)로 조회한다. 상품과 서비스 금액을 더하지 않고, 콘텐츠산업별 값은 수출만 쓴다. "
        "물가·소비자동향·서비스업 생산·국민계정·환율 같은 경제 배경 자료는 한국은행 econ_search → econ_describe → econ_get_data로 조회한다. "
        "의안·회의록이 아닌 국회 자료(의원, 표결, 제안이유, 국회 소속기관 보고서)는 assembly_search → assembly_describe → assembly_get_data로 조회한다. "
        "공연장·박물관·관광숙박·여행업·게임·영화·출판·체육시설 등 업종별 인허가 건수와 개별 시설은 행정안전부 인허가 자료로 조회한다: "
        "permit_types(업종 찾기) → permit_stats(상태·시도·연도별 건수), permit_search(시설 찾기). 인허가 건수는 사업체 수와 다르다는 cautions를 함께 알린다. "
        "시도·시군구의 예산·결산·재정지표(축제경비, 문화및관광 분야 예산, 재정자립도 등)는 지방재정365로 조회한다: "
        "local_finance_search → local_finance_describe → local_finance_get_data. 국가 재정은 fiscal_*를 쓴다. "
        "국고보조금 예산은 subsidy_budget(합계)·subsidy_projects(사업별), 수행기관·공모사업은 subsidy_data로 조회한다. 보조금 예산은 부처 전체 예산이 아니다. "
        "나라장터의 입찰공고는 bid_search, 한 공고의 낙찰 결과는 bid_result, 맺은 계약은 contract_search로 조회한다. 문화·체육·관광 기관만 보려면 culture_only=True를 쓴다. 기관의 전체 지출로 해석하지 않는다. "
        "공연·전시·문학 단행본의 연도별·장르별·지역별 건수와 개별 기록은 문예연감 yearbook_stats, yearbook_search로 조회한다. "
        "2005년 등 옛 문예연감(스캔본)의 공연·전시·책 기록은 yearbook_scan_search로 찾고, 글자 인식 자료라 틀린 글자가 있을 수 있음을 반드시 알린다. "
        "2014년까지와 2015년부터는 조사 방식이 달라 이어서 비교하지 않으며, cautions를 함께 알린다. "
        "정부 정책 소식은 policy_news(정책브리핑)로 찾고 부처·날짜·링크를 밝힌다. "
        "국내외 정책보고서는 policy_docs(국립세종도서관)로 찾는다. 목록만 있으므로 보고서 내용을 추측하지 않고 원문 링크를 준다. "
        "기업의 매출·이익·부채는 company_search(회사 찾기) → company_finance(연도별 비교)로 조회한다. 산업 전체 규모나 투자 조언에 쓰지 않는다. "
        "시군구 사이의 대중교통 이동은 transit_routes, 읍면동별 이용 인원은 transit_passengers로 조회한다. 교통카드 기록이라 관광객·관람객 수로 해석하지 않는다. "
        "KOPIS·KOBIS·공공데이터포털·열린재정·열린국회정보·한국은행·지방의정포털 키가 없다는 오류가 나면 get_api_key_guide의 other_apis로 안내한다. "
        "문화체육관광부·예술경영지원센터·영화진흥위원회·한국문화관광연구원·기획재정부·한국재정정보원·고용노동부·한국고용정보원·국회사무처·관세청·행정안전부·한국문화예술위원회·국립세종도서관·금융위원회·국토교통부·한국은행·한국관광공사·한국문화정보원·국민체육진흥공단·한국공항공사·게임물관리위원회·조달청·기상청·한국천문연구원·국민연금공단과 무관한 비공식 도구이다."
    ),
    lifespan=_lifespan,
    source_log=SourceLog(),
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True, idempotentHint=True)
LOCAL_READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False, idempotentHint=True)
LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False, idempotentHint=True)


# ---- 공유 상태: API 클라이언트(처음 쓸 때 생성)와 지나온 경로 기억, 로컬 저장소 ----

class _State:
    client: McstClient | None = None
    tree: TreeIndex = TreeIndex()
    local: LocalStore | None = None


_state = _State()


def get_local_store() -> LocalStore:
    if _state.local is None:
        try:
            _state.local = LocalStore(load_local_settings())
        except ConfigError as e:
            raise ToolError(str(e)) from None
    return _state.local


def set_local_store(store: LocalStore | None) -> None:
    """테스트에서 임시 폴더를 쓰는 저장소를 끼울 때 쓴다."""
    _state.local = store


def get_client() -> McstClient:
    if _state.client is None:
        try:
            settings = load_settings()
        except ConfigError as e:
            raise ToolError(str(e)) from None
        _state.client = McstClient(settings)
    return _state.client


def set_client(client: McstClient | Any | None, tree: TreeIndex | None = None) -> None:
    """테스트에서 가짜 클라이언트를 끼우거나 상태를 초기화할 때 쓴다."""
    _state.client = client
    _state.tree = tree or TreeIndex()


T = TypeVar("T")


async def _guard(fn: Callable[[], Awaitable[T]]) -> T:
    """내부 오류를 AI가 읽을 수 있는 ToolError(한국어 메시지)로 바꾼다."""
    try:
        return await fn()
    except ToolError:
        raise
    except McstApiError as e:
        raise ToolError(str(e)) from None
    except (InvalidIdError, TableFilterError, LocalDataError) as e:
        raise ToolError(str(e)) from None
    except ConfigError as e:
        raise ToolError(str(e)) from None


# ---- 분야·통계 목록 불러오기 (도구 ①, ③에서 함께 씀) ----

async def _load_categories() -> list[dict[str, Any]]:
    client = get_client()
    tree = _state.tree
    categories: list[dict[str, Any]] = []
    for cat in sort_rows(await client.get_categories()):
        cat_id, cat_name = cat.get("statsClsfNo"), cat.get("statsClsfNm")
        if not cat_id:
            continue
        tree.add(cat_id, cat_name, None, "분야")
        entry: dict[str, Any] = {"name": cat_name, "id": cat_id}
        try:
            children = sort_rows(await client.get_classifications(cat_id))
        except McstApiError as e:
            entry["stats"] = []
            entry["note"] = f"하위 목록을 가져오지 못했습니다: {e.message}"
            categories.append(entry)
            continue
        stats = []
        for row in children:
            sid = row.get("statsClsfNo")
            if not sid:
                continue
            tree.add(sid, row.get("statsClsfNm"), cat_id, kind_of(row))
            stats.append({"name": row.get("statsClsfNm"), "id": sid})
        entry["stats"] = stats
        if not stats:
            entry["note"] = "하위 통계 없음"
        categories.append(entry)
    return categories


async def _resolve_scope(raw: str) -> str:
    """ID('STBL-1014264', '1014264') 또는 통계·분야 이름('국민여가활동조사')을 ID로 바꾼다."""
    try:
        return normalize_id(raw)
    except InvalidIdError:
        pass
    want = normalize_text(raw)
    if not want:
        raise ToolError("stat_id가 비어 있습니다.")
    candidates: list[tuple[str, str]] = []
    for cat in await _load_categories():
        candidates.append((cat["name"], cat["id"]))
        candidates.extend((s["name"], s["id"]) for s in cat["stats"])
    exact = [c for c in candidates if normalize_text(c[0]) == want]
    if len(exact) == 1:
        return exact[0][1]
    partial = [c for c in candidates if want in normalize_text(c[0])]
    if len(partial) == 1:
        return partial[0][1]
    if partial:
        names = ", ".join(f"{n}({i})" for n, i in partial[:10])
        raise ToolError(f"'{raw}'에 해당하는 통계가 여러 개입니다: {names}. 하나의 ID를 stat_id로 주세요.")
    raise ToolError(
        f"'{raw}'라는 이름의 통계를 찾지 못했습니다. list_stat_categories로 통계 이름과 ID를 확인해 주세요."
    )


# ---- 도구 ① ----

@mcp.tool(annotations=READ_ONLY)
async def list_stat_categories() -> dict[str, Any]:
    """문화셈터의 분야(문화·예술·콘텐츠·관광·체육 등)와 분야별 통계 목록을 한 번에 보여 준다.

    어떤 통계가 있는지 모를 때 가장 먼저 부른다. 각 통계의 id를 browse_stat_tree에 넣으면
    그 아래 분류와 통계표를 볼 수 있다. 입력값은 없다.
    """

    async def run() -> dict[str, Any]:
        categories = await _load_categories()
        return {
            "categories": categories,
            "next_step": "통계의 id를 browse_stat_tree(node_id)에 넣어 아래 분류·통계표를 확인하세요.",
            "link": SITE_URL,
            "notice": NOTICE,
        }

    return await _guard(run)


# ---- 도구 ② ----

@mcp.tool(annotations=READ_ONLY)
async def browse_stat_tree(node_id: str) -> dict[str, Any]:
    """분야·통계·분류 ID를 받아 바로 아래 항목 목록을 보여 준다. 각 항목이 '분류'인지 '통계표'인지 표시한다.

    - node_id: 'STBL-1014264' 또는 숫자만 '1014264' (list_stat_categories나 이전 browse_stat_tree 결과의 id)
    - 종류가 '분류'인 항목은 다시 browse_stat_tree로 내려간다.
    - 종류가 '통계표'인 항목의 id로 표 구조와 수치를 조회한다.
    한 분류 아래 통계표가 수백 개일 수 있으므로, 원하는 표를 이름으로 골라 쓴다.
    """

    async def run() -> dict[str, Any]:
        nid = normalize_id(node_id)
        client = get_client()
        tree = _state.tree
        rows = sort_rows(await client.get_classifications(nid))

        items = []
        counts = {KIND_CLASS: 0, KIND_TABLE: 0}
        for row in rows:
            cid = row.get("statsClsfNo")
            if not cid:
                continue
            kind = kind_of(row)
            tree.add(cid, row.get("statsClsfNm"), nid, kind)
            counts[kind] += 1
            items.append({"name": row.get("statsClsfNm"), "id": cid, "kind": kind})

        node = tree.get(nid)
        result: dict[str, Any] = {
            "node_id": nid,
            "node_name": node.name if node else None,
            "path": tree.path_text(nid),
            "item_count": len(items),
            "counts": counts,
            "items": items,
            "link": SITE_URL,
        }
        if not items:
            result["message"] = (
                "아래 항목이 없습니다. 통계표 ID이거나 하위 항목이 없는 분류입니다. "
                "통계표라면 이 ID를 get_table_structure에 넣어 표 구조를 보고 get_table_data로 수치를 조회하세요."
            )
        elif counts[KIND_TABLE] and not counts[KIND_CLASS]:
            result["next_step"] = "모두 통계표입니다. 원하는 표의 id를 get_table_structure에 넣어 표 구조를 보고 get_table_data로 수치를 조회하세요."
        elif counts[KIND_CLASS] and not counts[KIND_TABLE]:
            result["next_step"] = "모두 분류입니다. 원하는 분류의 id로 browse_stat_tree를 다시 부르세요."
        else:
            result["next_step"] = "분류는 browse_stat_tree로 더 내려가고, 통계표는 id를 get_table_structure에 넣어 표 구조부터 보세요."
        return result

    return await _guard(run)


# ---- 도구 ③ ----

@mcp.tool(annotations=READ_ONLY)
async def search_stat_tables(
    keyword: str,
    stat_id: str | None = None,
    limit: int = 20,
    include_old: bool = False,
) -> dict[str, Any]:
    """통계표를 이름(키워드)으로 찾는다. 한 통계 아래 통계표가 수백 개라서, 표를 찾을 때는 이 도구가 가장 빠르다.

    - keyword: 예 '평일 여가시간', '문화예술관람'. 띄어쓰기로 나눈 단어가 모두 들어간 표를 찾는다(공백·기호 무시).
      표 이름에는 큰 묶음만 있고 세부 항목(예: '영화관람')은 표 안의 열인 경우가 많다
      (예: 영화관람률 → '문화예술관람' 표). 결과가 없으면 상위 개념 단어로 다시 찾는다.
    - stat_id: 검색 범위. 통계 ID(예 'STBL-1014264'), 그 아래 분류 ID, 또는 통계 이름(예 '국민여가활동조사').
      범위가 좁을수록 빠르다. 비우면 전체를 검색하지 않고, 이미 살펴본 범위의 결과와 통계 목록을 돌려준다.
    - limit: 최대 결과 수(기본 20, 최대 100)
    - include_old: '2010년 이전 통계표'처럼 옛 자료 분류도 찾을지(기본 false)
    결과의 id로 표 구조와 수치를 조회한다.
    """

    async def run() -> dict[str, Any]:
        if not split_keywords(keyword):
            raise ToolError("keyword가 비어 있습니다. 찾을 단어를 넣어 주세요(예: '여가시간').")
        n = max(1, min(int(limit), 100))
        tree = _state.tree

        if not stat_id or not stat_id.strip():
            known = [(t.id, t.name, t.parent_id or "") for t in tree.tables()]
            hits = match_tables(known, keyword)
            categories = await _load_categories()
            return {
                "keyword": keyword,
                "scope": None,
                "message": (
                    "검색 범위(stat_id)가 없어 전체 통계를 검색하지 않았습니다. "
                    "아래 stats 중 하나의 id나 이름을 stat_id로 주세요. "
                    "already_seen_results는 이번 세션에서 이미 살펴본 범위에서만 찾은 결과입니다."
                ),
                "already_seen_results": [_result_item(t) for t in hits[:n]],
                "stats": [
                    {"category": c["name"], "name": s["name"], "id": s["id"]}
                    for c in categories for s in c["stats"]
                ],
            }

        scope = await _resolve_scope(stat_id)
        client = get_client()
        collected = await collect_tables(client, tree, scope, include_old=include_old)
        hits = match_tables(collected.tables, keyword)
        node = tree.get(scope)
        result: dict[str, Any] = {
            "keyword": keyword,
            "scope": {"id": scope, "name": node.name if node else None, "path": tree.path_text(scope)},
            "searched": {
                "classification_calls": collected.calls,
                "tables": len(collected.tables),
                "complete": collected.complete,
                "skipped_old": len(collected.skipped_old),
            },
            "result_count": len(hits),
            "truncated": len(hits) > n,
            "results": [_result_item(t) for t in hits[:n]],
            "link": SITE_URL,
        }
        notes = []
        if not collected.complete:
            notes.append(
                f"범위가 커서 분류 목록 호출 {MAX_CALLS}번까지만 살펴봤습니다. "
                "browse_stat_tree로 하위 분류 ID를 찾아 stat_id로 주면 범위를 좁힐 수 있습니다."
            )
        if not collected.tables:
            notes.append("이 범위 아래에 통계표가 없습니다. stat_id가 통계표 자체이거나 빈 분류일 수 있습니다.")
        elif not hits:
            tip = (
                "다른 단어나 더 짧은 단어로 찾아보세요. 통계표 이름에는 큰 묶음(예: '문화예술관람활동')만 있고 "
                "세부 항목(예: '영화관람')은 표 안의 항목(열)인 경우가 많으니, 상위 개념 단어로도 찾아보세요."
            )
            if collected.skipped_old and not include_old:
                tip += " 옛 자료까지 찾으려면 include_old=true를 쓰세요."
            notes.append("일치하는 통계표가 없습니다. " + tip)
        if len(hits) > n:
            notes.append(f"결과 {len(hits)}개 중 {n}개만 보여 줍니다. 단어를 더하거나 limit을 늘리세요.")
        if hits:
            notes.append("원하는 표의 id를 get_table_structure에 넣어 표 구조를 보고 get_table_data로 수치를 조회하세요.")
        result["next_step"] = " ".join(notes)
        return result

    return await _guard(run)


# ---- 통계표 불러오기 (도구 ④, ⑤에서 함께 씀) ----

async def _load_table(table_id: str) -> tuple[ParsedTable, dict[str, Any]]:
    """표를 받아 해석하고, 경로·통계명·링크 정보를 함께 돌려준다."""
    nid = normalize_id(table_id)
    rows = await get_client().get_table_data([nid])
    raw = next((r for r in rows if r.get("statsMngNo") == nid), rows[0] if rows else None)
    if not raw:
        raise ToolError(f"통계표 {nid}의 자료가 비어 있습니다.")
    t = parse_table(raw)
    t.table_id = t.table_id or nid
    nodes = _state.tree.path(nid)
    category = nodes[0] if nodes and nodes[0].kind == "분야" else None
    stat = nodes[1] if category and len(nodes) > 1 else None
    ctx = {
        "path": _state.tree.path_text(nid),
        "stat_name": stat.name if stat else None,
        "link": table_link(category.id if category else None, stat.id if stat else None, nid),
    }
    return t, ctx


# ---- 도구 ④ ----

@mcp.tool(annotations=READ_ONLY)
async def get_table_structure(table_id: str) -> dict[str, Any]:
    """통계표의 '메뉴판'을 보여 준다: 있는 연도, 구분(예: 연령별)과 구분별 상세구분(예: 20대), 항목(열) 목록.

    get_table_data로 수치를 받기 전에 부른다. 세부 항목(예: '영화관람')은 표 이름이 아니라
    여기 items에 나온다. get_table_data에는 여기 나온 값을 그대로 넣는다.
    - table_id: 통계표 ID(예 'STBL-1028353' 또는 '1028353')
    """

    async def run() -> dict[str, Any]:
        t, ctx = await _load_table(table_id)
        latest = t.latest_year
        items = t.items()
        return {
            "table": {"name": t.name, "id": t.table_id, "path": ctx["path"]},
            "header_names": t.header_names,
            "years": t.years,
            "latest_year": latest,
            "groups": [{"name": g, "subgroups": t.subgroups(g)} for g in t.groups()],
            "items": [i for i in items if i != SAMPLE_SIZE],
            "has_sample_size": SAMPLE_SIZE in items,
            "items_missing_in_latest_year": t.items_missing_in(latest) if latest else [],
            "unit_note": UNIT_NOTE,
            "link": ctx["link"],
            "next_step": (
                "get_table_data(table_id, years, group, subgroups, items)로 수치를 받으세요. "
                "group은 groups의 name, subgroups는 그 구분의 subgroups, items는 items 값 중에서 고릅니다."
            ),
        }

    return await _guard(run)


# ---- 도구 ⑤ ----

@mcp.tool(annotations=READ_ONLY)
async def get_table_data(
    table_id: str,
    years: list[str] | str | None = None,
    group: str = "전체",
    subgroups: list[str] | None = None,
    items: list[str] | None = None,
    include_sample_size: bool = False,
) -> dict[str, Any]:
    """통계표에서 원하는 부분의 수치를 출처와 함께 돌려준다. 답할 때 source(통계명·통계표 ID·기준연도·링크·출처 문구)를 반드시 함께 밝힌다.

    - table_id: 통계표 ID
    - years: ['2024','2025'] 또는 'all'. 비우면 최신 연도
    - group: 구분(예 '전체', '연령별', '17개 시도별'). 기본 '전체'
    - subgroups: 상세구분 일부(예 ['20대'], ['제주']). 비우면 그 구분의 전부
    - items: 항목 일부(예 ['영화관람']). 비우면 전부
    - include_sample_size: '표본수' 포함 여부(기본 false)
    값은 get_table_structure에 나온 이름을 쓴다(공백·대소문자 차이는 맞춰 줌).
    값이 null이면 그 칸은 자료 없음이다. 단위는 응답에 없으므로 표 이름으로 판단한다.
    공공누리 유형은 자료마다 다르므로 단정하지 말고, 이용 조건을 물으면 source.license_note를 전한다.
    """

    async def run() -> dict[str, Any]:
        t, ctx = await _load_table(table_id)
        f = filter_table(
            t, years=years, group=group, subgroups=subgroups, items=items,
            include_sample_size=include_sample_size,
        )
        notes = []
        if f.truncated:
            notes.append(f"결과가 {MAX_CELLS}칸을 넘어 앞부분만 담았습니다. 연도·구분·항목을 좁혀 다시 요청하세요.")
        if f.missing:
            notes.append("값이 null인 칸은 문화셈터에 자료가 없는 칸입니다(해당 연도 조사 항목 아님 등).")
        if not f.rows:
            notes.append("조건에 맞는 자료가 없습니다. get_table_structure로 연도·구분·항목을 확인하세요.")
        return {
            "table": {"name": t.name, "id": t.table_id, "path": ctx["path"]},
            "filters": {
                "years": f.years, "group": f.group, "subgroups": f.subgroups,
                "items": f.items, "include_sample_size": include_sample_size,
            },
            "rows": f.rows,
            "cell_count": f.cells,
            "truncated": f.truncated,
            "missing": f.missing[:50],
            "unit_note": UNIT_NOTE,
            "notes": notes,
            "source": build_source(
                stat_name=ctx["stat_name"], table_name=t.name, table_id=t.table_id,
                years=f.years, link=ctx["link"],
            ),
        }

    return await _guard(run)


# ---- 도구 ⑥ 인증키 안내 ----

KEY_GUIDE_STEPS = [
    "문화셈터(https://stat.mcst.go.kr) 상단 '분야별 상세 통계'에서 승인통계조사 하나를 고르고 통계표 하나를 엽니다.",
    "통계표 화면의 [Open API] 버튼을 누르고, 신청 창에 소속과 사용 목적을 입력합니다.",
    "화면에 자동으로 만들어진 Open API URL을 복사합니다(URL 안의 ctfcnVl= 뒤 값이 인증키입니다).",
    "복사한 URL을 통째로(또는 ctfcnVl 값만) 아래 'where_to_put' 위치에 붙여넣고 Claude를 다시 시작합니다.",
]
_WHERE = {
    "mcpb": ".mcpb 확장으로 설치했다면: Claude 데스크톱 설정의 확장(Extensions) 목록 → 문화체육관광 연구자용 MCP → '문화셈터 Open API 키' 칸",
    "env": "설정 파일로 직접 연결했다면: claude_desktop_config.json의 mcpServers.mcst-stat.env.MCST_API_KEY",
    "dotenv": "개발용 체크아웃이라면: 프로젝트 폴더의 .env 파일(MCST_API_KEY=...)",
    "cloudrun": (
        "Cloud Run 개인 원격 서버라면: 운영자 PC의 프로젝트 폴더 .env(또는 Claude 설정 파일)에서 MCST_API_KEY를 고친 뒤 "
        "scripts/deploy_cloudrun.py를 다시 실행"
    ),
}
_LOCAL_KINDS = ("mcpb", "env", "dotenv")  # 각자 PC에 설치하는 방식(Cloud Run은 운영자 본인만 씀)
KEY_WHERE_TO_PUT = [_WHERE[k] for k in _LOCAL_KINDS]
_SOURCE_TEXT = {
    "mcpb": "Claude 데스크톱 확장(.mcpb) 설정 화면의 '문화셈터 Open API 키' 칸",
    "env": "Claude 설정 파일(claude_desktop_config.json)의 env.MCST_API_KEY 등 환경변수",
    "dotenv": ".env 파일",
    "cloudrun": "Cloud Run 개인 원격 서버의 환경변수(배포 스크립트가 운영자 PC의 키를 넣어 둠)",
}


def _key_source_info() -> dict[str, Any]:
    """키를 실제로 어디서 읽었는지와, 바꾸려면 어디를 고치면 되는지(키 값 없이)."""
    src = key_source()
    if src.kind == "none":
        return {"kind": "none", "description": "인증키를 찾지 못했습니다.", "change_here": None}
    desc = _SOURCE_TEXT[src.kind]
    change = _WHERE[src.kind].split(": ", 1)[1]
    if src.kind == "dotenv" and src.path:
        desc = f".env 파일({src.path})"
        change = f"{src.path} 파일의 MCST_API_KEY=... 줄"
    return {"kind": src.kind, "description": desc, "change_here": change}


@mcp.tool(annotations=READ_ONLY)
async def get_api_key_guide(check: bool = True) -> dict[str, Any]:
    """문화셈터 Open API 인증키의 설정 상태를 확인하고, 발급·입력 방법을 단계별로 안내한다.

    인증키 오류(키 없음, 코드 20·21)가 나거나 사용자가 키 발급 방법을 물을 때 부른다.
    - check: true면 키가 설정되어 있을 때 문화셈터에 가벼운 시험 호출을 해서 키가 통하는지 확인한다.
    키 값 자체는 어떤 경우에도 돌려주지 않는다.
    KOPIS(공연)·KOBIS(영화)·공공데이터포털(출입국관광통계, 관세청)·열린재정(재정)·열린국회정보(의안·회의록) 키의 상태와 발급 방법은 결과의 other_apis에 있다(check=true면 시험 호출도 한다).
    결과의 key_source는 이 사용자가 키를 실제로 넣어 둔 곳이다. 키를 바꾸는 방법을 안내할 때는
    key_source.change_here를 안내하고, 다른 설치 방식(where_to_put의 나머지)은 사용자가 물을 때만 말한다.
    """

    async def run() -> dict[str, Any]:
        status, message = key_status()
        source = _key_source_info()
        if source["kind"] != "none":
            message = f"{message} 키는 {source['description']}에서 읽었습니다. 키를 바꾸려면 {source['change_here']}을(를) 고치세요."
            # 실제 출처를 맨 앞에 두고, 나머지 설치 방식은 참고로 뒤에 둔다.
            where = [f"(지금 쓰는 곳) {_WHERE[source['kind']]}"] + [
                _WHERE[k] for k in _LOCAL_KINDS if k != source["kind"]
            ]
        else:
            where = KEY_WHERE_TO_PUT
        result: dict[str, Any] = {
            "key_status": status,
            "key_source": source,
            "message": message,
            "accepted_formats": [
                "키 값만 (예: AD00BC12…)",
                "문화셈터에서 복사한 Open API URL 전체 (서버가 ctfcnVl 값을 골라 씀)",
            ],
            "steps": KEY_GUIDE_STEPS,
            "where_to_put": where,
            "faq_link": f"{SITE_URL}/portal/intro/faq",
            "note": "원천데이터(MDSS 파일) 로컬 집계 도구는 인증키 없이도 쓸 수 있습니다.",
            "contact": CONTACT,
            "disclaimer": citations.DISCLAIMER,
        }
        if check and status == "set":
            try:
                await get_client().verify_key()
                result["verified"] = True
                result["message"] = message + " 문화셈터 시험 호출 결과 정상입니다."
            except McstApiError as e:
                result["verified"] = False
                result["message"] = message + f" 다만 시험 호출이 실패했습니다: {e.message}"
            except ToolError as e:
                result["verified"] = False
                result["message"] = message + f" 다만 시험 호출이 실패했습니다: {e}"
        result["other_apis"] = await ext_tools.key_overview(check)
        return result

    return await _guard(run)


# ---- 도구 ⑦~⑩ 로컬 원천데이터(MDSS 파일) ----

@mcp.tool(annotations=LOCAL_WRITE)
async def load_local_files(subfolder: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """데이터 폴더에 넣어 둔 MDSS 원천데이터(항목정의서 xlsx/xls + 데이터파일 txt)를 찾아 로컬 DB에 적재한다.

    문화셈터 MDSS 화면에서 내려받은 파일을 데이터 폴더(MCST_DATA_DIR)에 넣은 뒤 부른다.
    이름 앞부분이 같은 항목정의서와 데이터파일을 한 쌍으로 묶고, 이미 적재했고 바뀌지 않은 쌍은 건너뛴다.
    - subfolder: 데이터 폴더 안의 하위 폴더만 적재할 때 그 이름(선택)
    - dry_run: true면 적재하지 않고 무엇을 적재할지만 보여 준다
    결과의 datasets[].status: loaded(적재), unchanged(변경 없음), will_load(적재 예정), incomplete(짝 없음), failed(실패)
    """

    async def run() -> dict[str, Any]:
        store = get_local_store()
        return await asyncio.to_thread(store.load, subfolder, dry_run)

    return await _guard(run)


@mcp.tool(annotations=LOCAL_READ_ONLY)
async def list_local_datasets(survey: str | None = None) -> dict[str, Any]:
    """로컬 DB에 적재된 MDSS 원천데이터 데이터셋 목록(조사·구분·연도·행 수·가중치 변수)을 보여 준다.

    - survey: 조사 이름 일부로 거르기(예: '여가', '공연예술조사'). 비우면 전부
    결과의 dataset_id를 describe_local_dataset, query_local_dataset에 넣는다.
    caution_count는 주의사항 수다(survey로 거르면 cautions에 내용이 나온다).
    """

    async def run() -> dict[str, Any]:
        store = get_local_store()
        return await asyncio.to_thread(store.list_datasets, survey)

    return await _guard(run)


@mcp.tool(annotations=LOCAL_READ_ONLY)
async def describe_local_dataset(dataset_id: str, keyword: str | None = None, limit: int = 60) -> dict[str, Any]:
    """원천데이터 데이터셋의 변수 목록(변수명·항목명·형태)과 코드표(코드 → 코드명)를 보여 준다. 항목정의서 내용이다.

    - dataset_id: list_local_datasets의 dataset_id (일부만 써도 하나로 좁혀지면 됨)
    - keyword: 변수명·항목명에 들어간 단어로 거르기(예: '성별', '관람', '만족')
    - limit: 최대 변수 수(기본 60, 최대 300)
    결과에 cautions(이 데이터의 주의사항)가 있으면 수치와 함께 반드시 사용자에게 알린다.
    코드가 30개 이하인 변수는 codes에 코드표가 함께 나온다. is_weight=true인 변수가 가중치다.
    """

    async def run() -> dict[str, Any]:
        store = get_local_store()
        return await asyncio.to_thread(store.describe, dataset_id, keyword, limit)

    return await _guard(run)


@mcp.tool(annotations=LOCAL_READ_ONLY)
async def query_local_dataset(
    dataset_id: str,
    target: str,
    stat: str = "auto",
    group_by: list[str] | None = None,
    filters: dict[str, list[str] | str] | None = None,
    exclude_codes: list[str] | None = None,
    weighted: bool = True,
) -> dict[str, Any]:
    """원천데이터를 가중 집계해 분포(비율)나 평균을 돌려준다. 개별 응답은 돌려주지 않는다.

    - dataset_id: list_local_datasets의 dataset_id
    - target: 집계할 변수(변수명 또는 항목명)
    - stat: auto(코드형이면 distribution, 숫자형이면 mean) | distribution(코드별 비율) | mean(평균) | sum(합계)
    - group_by: 나눠 볼 변수 최대 2개(예: ['성별', '연령대'])
    - filters: 응답자 거르기. {변수: [코드 또는 코드명]} (예: {'지역': ['서울']}, {'SQ1': ['1','2']})
    - exclude_codes: target에서 뺄 코드나 코드명(예: ['모름', '무응답'])
    - weighted: 가중치 적용 여부(기본 true, 가중치 변수가 있을 때)
    결과에 cautions(이 데이터의 주의사항)가 있으면 수치와 함께 반드시 사용자에게 알린다.
    결과의 percent는 가중 비율(%), n은 비가중 응답자 수다. 답할 때 source(조사·연도·파일·로컬 집계 안내)를 함께 밝힌다.
    """

    async def run() -> dict[str, Any]:
        store = get_local_store()
        return await asyncio.to_thread(
            store.query, dataset_id, target, stat, group_by, filters, exclude_codes, weighted
        )

    return await _guard(run)


ext_tools.register(mcp)
tour_tools.register(mcp)
fiscal_tools.register(mcp)
emp_tools.register(mcp)
assembly_tools.register(mcp)
assembly_open_tools.register(mcp)
minutes_tools.register(mcp)
council_tools.register(mcp)
customs_tools.register(mcp)
content_tools.register(mcp)
econ_tools.register(mcp)
permit_tools.register(mcp)
policynews_tools.register(mcp)
lofin_tools.register(mcp)
subsidy_tools.register(mcp)
g2b_tools.register(mcp)
policydocs_tools.register(mcp)
company_tools.register(mcp)
transit_tools.register(mcp)
region_tools.register(mcp)
background_tools.register(mcp)
facility_tools.register(mcp)
library_tools.register(mcp)
game.register(mcp)
yearbook_tools.register(mcp, LOCAL_READ_ONLY)
yearbook_scan_tools.register(mcp, LOCAL_READ_ONLY)
dataset_tools.register(mcp, LOCAL_READ_ONLY, lambda: get_local_store())
citations.register(mcp, LOCAL_READ_ONLY)


def _result_item(t: tuple[str, str, str]) -> dict[str, Any]:
    tid, name, parent = t
    return {"name": name, "id": tid, "path": _state.tree.path_text(parent) if parent else None}


def run() -> None:
    # Windows 기본 인코딩(cp949)으로 로그가 나가면 Claude 앱 로그에서 한글이 깨진다.
    # PYTHONUTF8 설정이 없어도 로그(stderr)는 UTF-8로 쓴다. stdout은 MCP SDK가 직접 다룬다.
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logger.info("mcst-stat MCP 서버 시작 (stdio)")
    mcp.run(transport="stdio")
