"""정책자료·기업 재무·교통카드 도구 테스트 — 가짜 키와 지어낸 값만 쓴다."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import company, ext_tools, policydocs, server, transit

KEY = "GOKRTESTKEY0123456789"
CLASSES = {"policydocs": policydocs.PolicyDocsClient, "company": company.CompanyClient, "transit": transit.TransitClient}


def ok(rows, total=None, root="response", code="00"):
    return httpx2.Response(200, json={root: {"header": {"resultCode": code, "resultMsg": "OK"}, "body": {"items": {"item": rows}, "totalCount": len(rows) if total is None else total}}})


def paged(rows, p, **kw):
    n, i = int(p["numOfRows"]), int(p["pageNo"])
    return ok(rows[(i - 1) * n: i * n], len(rows), **kw)


async def call(name, tool, args, handler):
    async def no_wait(_):
        return None

    ext_tools.set_ext_client(name, CLASSES[name](KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client(name, None)


# ---- 정책자료 ----

def doc(key, title, year, words=(), intro=None):
    return {"plcy_info_key": key, "data_nm": title, "pblcn_yr": year, "kywd_ary": list(words) or None, "data_intro_cn": intro, "ispl_ary": ["가짜연구원"], "brm_cd_ary": [{"cd": "0090", "cd_nm": "관광", "up_cd": "0008", "up_cd_nm": "문화체육관광"}], "frst_reg_dt": "2026-01-01"}


DOCS = [doc(1, "가짜 관광 정책", "2020"), doc(2, "가짜 관광 통계", "2025", intro="정책 이야기"), doc(3, "가짜 축제", "2024", ["관광", "정책"]), doc(4, "가짜 관광 지도", None)]


def docs(request):
    p = request.url.params
    rows = [r for r in DOCS if p.get("cond[data_nm::LIKE]", "") in r["data_nm"]]
    if w := p.get("cond[kywd_ary::OBJECT_EQ]"):
        rows = [r for r in DOCS if w in (r["kywd_ary"] or [])]
    return paged(rows, p, code="0")


@pytest.mark.anyio
async def test_policy_docs_merges_title_and_tags_newest_first():
    r = (await call("policydocs", "policy_docs", {"keyword": "관광 정책"}, docs)).structured_content
    assert [i["title"] for i in r["items"]] == ["가짜 관광 통계", "가짜 축제", "가짜 관광 정책"] and r["matched"] == 3
    r = (await call("policydocs", "policy_docs", {"field": "관광", "rows": 2, "page": 2}, docs)).structured_content
    assert r["matched"] == 4 and list(r["by_year"])[-1] == "연도 표시 없음" and "세종도서관" in r["source"]["citation"]


@pytest.mark.anyio
async def test_policy_docs_conditions():
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return docs(request)

    await call("policydocs", "policy_docs", {"field": "문화체육관광", "country": "일본", "start_year": 2020}, handler)
    assert seen["cond[brm_cd_ary::OBJECT_EQ]"] == "0008" and seen["cond[ntn_cd::EQ]"] == "JP" and seen["cond[pblcn_yr::GTE]"] == "2020"
    for bad in ({}, {"field": "없는분야"}, {"country": "없는나라"}, {"field": "관광", "start_year": 2025, "end_year": 2020}):
        assert (await call("policydocs", "policy_docs", bad, docs)).is_error


# ---- 기업 ----

def corp(crno, name, market="", last="20260101", short=""):
    return {"crno": crno, "corpNm": name, "corpRegMrktDcdNm": market, "enpPbanCmpyNm": short, "lastOpegDt": last, "fstOpegDt": last, "enpRprFnm": "홍길동", "enpTlno": "02-000-0000", "enpEmpeCnt": "0"}


A, B, C = "1101110000001", "1101110000002", "1101110000003"
CORPS = [corp(A, "(주)옛이름", "유가", "20210101"), corp(A, "(주)가나다", "유가", "20260101"), corp(B, "주식회사 가나다"), corp(C, "가나다라 주식회사"), corp("0000000000000", "가나다 해외")]


def fin(crno, year, kind, sales, basis="1231", cur="KRW"):
    return {"crno": crno, "bizYear": year, "basDt": year + basis, "fnclDcdNm": f"{kind}요약재무제표", "enpSaleAmt": str(sales), "enpBzopPft": "1000000000", "enpTastAmt": "30000000000", "enpTdbtAmt": "10000000000", "enpTcptAmt": "20000000000", "curCd": cur}


FINS = [fin(A, "2024", "연결", 10**10), fin(A, "2024", "별도", 5 * 10**9), fin(A, "2025", "연결", 0), fin(C, "2024", "별도", 10**9, "0630")]


def corps(request):
    p = request.url.params
    if "FinaStat" in request.url.path:
        return paged([r for r in FINS if r["crno"] == p["crno"]], p)
    return paged([r for r in CORPS if p.get("corpNm", "") in r["corpNm"] and p.get("crno", r["crno"]) == r["crno"]], p)


def test_names():
    assert company.core("(주) 하이브") == company.core("주식회사 하이브") == "하이브"
    assert company.spoken("SM엔터테인먼트") == "에스엠엔터테인먼트" and company.as_crno("110111-0000001") == A


@pytest.mark.anyio
async def test_company_search_hides_people_and_prefers_listed():
    r = await call("company", "company_search", {"name": "가나다"}, corps)
    d = r.structured_content
    assert d["matched"] == 3 and d["same_name"] == 2 and d["companies"][0]["crno"] == A
    assert "홍길동" not in str(d) and "02-000" not in str(d)


@pytest.mark.anyio
async def test_company_finance():
    d = (await call("company", "company_finance", {"companies": ["가나다", "옛이름", "가나다라", "없는곳"], "start_year": 2024, "end_year": 2025}, corps)).structured_content
    a, blank, c = d["rows"]
    assert (a["company"], a["sales"], a["operating_margin_pct"], a["debt_ratio_pct"]) == ("(주)가나다", 100.0, 10.0, 50.0)
    assert blank["sales"] is None and blank["operating_margin_pct"] is None and c["statement"] == "별도"
    text = " ".join(d["cautions"])
    assert "섞여" in text and "12월 말이 아닌" in text and "원자료가 비었거나" in text
    assert d["unresolved"][0]["asked"] == "없는곳" and "한 번만" in d["note"]


@pytest.mark.anyio
async def test_company_same_name_is_not_guessed():
    twins = [corp(B, "주식회사 가나다"), corp(C, "가나다(주)")]
    d = (await call("company", "company_finance", {"companies": ["가나다"]}, lambda q: paged(twins, q.url.params))).structured_content
    assert "rows" not in d and len(d["unresolved"][0]["candidates"]) == 2


# ---- 교통카드 ----

def ride(sgg, emd, n, user="일반인", mode="B"):
    return {"sgg_cd": sgg, "emd_nm": emd, "users_type_nm": user, "trfc_mns_se_cd": mode, "utztn_nope": n}


RIDES = [ride("51000", None, 9, mode="T")] * 1500 + [ride("51110", "가동", 1)] * 2300 + [ride("51130", "나동", 1)] * 1700 + [ride("51150", "다동", 2)] * 2100 + [ride("51150", "라동", 3, "청소년", "T")] * 400 + [ride("51170", "마동", 7)] * 5000


@pytest.mark.anyio
async def test_passengers_reads_only_needed_pages():
    calls = []

    def handler(request):
        calls.append(request.url.params["pageNo"])
        return paged(RIDES, request.url.params, root="Response", code="200")

    d = (await call("transit", "transit_passengers", {"region": "강원", "district": "강릉", "period": "2026-10"}, handler)).structured_content
    assert d["total"] == 2100 * 2 + 400 * 3 and d["by_mode"] == {"버스": 4200, "도시철도": 1200} and len(calls) < 10
    d = (await call("transit", "transit_passengers", {"region": "강원특별자치도", "district": "강릉시", "period": "2026-10", "neighborhood": "라동"}, handler)).structured_content
    assert d["total"] == 1200 and "관람객" in d["cautions"][0]


@pytest.mark.anyio
async def test_passengers_stops_when_order_changes():
    r = await call("transit", "transit_passengers", {"region": "강원", "district": "춘천시", "period": "2026-10"}, lambda q: paged([ride("51130", "나", 1), ride("51110", "가", 1)] * 10, q.url.params, root="Response", code="200"))
    assert r.is_error and "순서" in r.content[0].text


def test_region_codes():
    assert transit.sido_code("광주", "202606") == "29" and transit.sido_code("광주", "202607") == "12" and transit.sido_code("전남", "20260630") == "46"
    assert transit.sido("경상남도") == "경남" and transit.sido("전라남도") == "전남" and transit.sido("전남광주통합특별시") == "전남광주"
    with pytest.raises(ValueError):
        transit.sido_code("전남광주", "202601")
    assert transit.find_district("29", "동구") == {"29110": "동구"} and transit.find_district("11", "중구") == {"11140": "중구"}
    assert len(transit.find_district("41", "수원")) > 3


def trip(to_sido, to, n, same=False):
    return {"dptre_ctpv_nm": "서울특별시", "dptre_sgg_cd": "11110", "dptre_sgg_nm": "종로구", "arvl_ctpv_nm": to_sido, "arvl_sgg_nm": to, "arvl_sgg_cd": "11110" if same else "1", "od_trfvlm": n}


@pytest.mark.anyio
async def test_routes():
    rows = [trip("서울특별시", "종로구", 50, True), trip("서울특별시", "중구", 30), trip("강원특별자치도", "춘천시", 10)]

    def handler(request):
        if "Seoul" not in request.url.path or request.url.params["opr_ym"] == transit_first():
            return httpx2.Response(200, json={"Error": {"code": "50", "message": "NO_DATA_FOUND"}})
        return paged(rows, request.url.params, root="Response", code="200")

    def transit_first():
        from mcst_stat_mcp.transit_tools import recent_months
        return recent_months(1)[0]

    d = (await call("transit", "transit_routes", {"origin": "서울 종로구"}, handler)).structured_content
    assert d["total_trips"] == 40 and d["same_district_trips"] == 50 and d["rows"][0]["share_pct"] == 75.0
    d = (await call("transit", "transit_routes", {"destination": "춘천", "period": "2026-10"}, handler)).structured_content
    assert d["matched"] == 1 and "부산" in d["note"]
    for bad in ({}, {"origin": "강원"}, {"origin": "서울", "period": "2023"}, {"origin": "서울", "period": "20261001"}):
        assert (await call("transit", "transit_routes", bad, handler)).is_error


# ---- 공통 ----

@pytest.mark.anyio
async def test_rate_limit_is_retried_and_key_is_hidden():
    n = {"calls": 0}

    def handler(request):
        n["calls"] += 1
        if n["calls"] < 4:
            return httpx2.Response(429, json={"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR", "returnReasonCode": "23"}}})
        return docs(request)

    assert not (await call("policydocs", "policy_docs", {"keyword": "축제"}, handler)).is_error
    denied = httpx2.Response(403, json={"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnReasonCode": "30"}}})
    for name, tool, args in (("policydocs", "policy_docs", {"keyword": "가"}), ("company", "company_search", {"name": "가나"}), ("transit", "transit_routes", {"origin": "서울"})):
        r = await call(name, tool, args, lambda q: denied)
        assert r.is_error and "활용신청" in r.content[0].text and KEY not in r.content[0].text
