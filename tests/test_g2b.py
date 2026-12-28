"""나라장터 도구 테스트 — 가짜 키와 지어낸 값만 쓴다."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, g2b, server

KEY = "G2BTESTKEY0123456789"


def bid(no, name, org, ord="000", status="일반공고", close="2099-01-05", **kw):
    return {"bidNtceNo": no, "bidNtceOrd": ord, "bidNtceNm": name, "bidNtceSttusNm": status, "bidNtceDate": "2026-12-21", "bsnsDivNm": "용역", "ntceInsttNm": org, "dmndInsttNm": org, "bidClseDate": close, "bidClseTm": "10:00",
            "opengDate": close, "opengTm": "11:00", "asignBdgtAmt": "", "presmptPrce": "1000", "ntceInsttOfclNm": "홍가짜", "ntceInsttOfclTel": "02-0000-0000", "bidNtceUrl": "https://www.g2b.go.kr/x", **kw}


def deal(no, name, org, amount, method="수의계약", ord="00", **kw):
    return {"cntrctNo": no, "cntrctOrd": ord, "cntrctNm": name, "bsnsDivNm": "용역", "cntrctCnclsMthdNm": method, "cntrctCnclsDate": "2026-12-21", "cntrctAmt": str(amount), "ttalCntrctAmt": str(amount), "cntrctInsttNm": org, "dmndInsttNm": org,
            "rprsntCorpNm": "가짜회사", "rprsntCorpCeoNm": "김가짜", "rprsntCorpBizrno": "000-00-00000", **kw}


BIDS = [bid("A1", "가짜 축제 대행 용역", "재단법인 가짜문화재단"), bid("A1", "가짜 축제 대행 용역(정정)", "재단법인 가짜문화재단", ord="001", status="정정공고", close="2099-01-04"), bid("A2", "교통안전시설물 공사", "가짜시"),
        bid("A3", "축제 홍보", "문화체육관광부 가짜박물관", status="취소공고"), bid("A4", "지난 축제", "가짜시", close="2020-01-01")]
DEALS = [deal("C1", "공연장 청소", "가짜문화재단", 500), deal("C1", "공연장 청소", "가짜문화재단", 700, ord="01"), deal("C2", "도로 공사", "가짜시", 9000, "일반경쟁"), deal("C3", "체육관 보수", "가짜교육청 가짜학교", 100)]


def result(no, n, won=None, code="개찰완료"):
    return [{"bidNtceNo": no, "bidNtceOrd": "000", "bidNtceNm": "가짜 용역", "bsnsDivNm": "용역", "dmndInsttNm": "가짜시", "opengRsltDivNm": code, "opengRank": str(i + 1), "bidprcCorpNm": f"업체{i + 1}", "bidprcCorpCeoNm": "박가짜", "bidprcAmt": str(100 + i),
             "bidprcRt": "88.1", "sucsfYn": "Y" if won == i else "N", "dqlfctnRsn": "정상", "fnlSucsfAmt": "100" if won == i else "", "fnlSucsfCorpNm": f"업체{i + 1}" if won == i else ""} for i in range(n)]


def reply(rows, p):
    n, i = int(p["numOfRows"]), int(p["pageNo"])
    return httpx2.Response(200, json={"response": {"header": {"resultCode": "00"}, "body": {"items": rows[(i - 1) * n: i * n], "totalCount": len(rows)}}})


async def call(tool, args, handler):
    async def no_wait(_):
        return None

    ext_tools.set_ext_client("g2b", g2b.G2bClient(KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client("g2b", None)


def bids(request):
    p = request.url.params
    assert p["bidNtceBgnDt"][:8] == p["bidNtceEndDt"][:8] and int(p["numOfRows"]) <= 999  # 하루씩, 999줄까지
    return reply(BIDS if p["bidNtceBgnDt"].startswith("20261221") else [], p)


@pytest.mark.anyio
async def test_bid_search():
    days = {"start_date": "2026-12-20", "end_date": "2026-12-21"}
    r = (await call("bid_search", {"keyword": "축제", **days}, bids)).structured_content
    assert [b["no"] for b in r["bids"]] == ["A1-001", "A4-000"] and r["still_open"] == 1 and r["cancelled_hidden"] == 1  # 정정은 마지막 것만, 취소는 숨김, 마감된 것은 뒤로
    assert "budget" not in r["bids"][0] and "조달청" in r["attribution"]["reference"]
    assert not any(s in str(r) for s in ("홍가짜", "02-0000", KEY))
    r = (await call("bid_search", {"culture_only": True, "include_cancelled": True, **days}, bids)).structured_content
    assert {b["no"] for b in r["bids"]} == {"A1-001", "A3-000"} and any("공식 목록" in c for c in r["cautions"])
    none = lambda q: reply([bid("N1", "협상 용역", "가짜시", closeless=1) | {"bidClseDate": "", "bidClseTm": ""}] if q.url.params["bidNtceBgnDt"].startswith("20261221") else [], q.url.params)  # noqa: E731
    r = (await call("bid_search", {"open_only": True, **days}, none)).structured_content
    assert r["bids"][0]["closed"] is False and "closes" not in r["bids"][0] and any("마감 일시" in c for c in r["cautions"])
    r = (await call("bid_search", {"open_only": True, **days}, bids)).structured_content
    assert {b["no"] for b in r["bids"]} == {"A1-001", "A2-000"}
    for bad in ({"start_date": "2026-12-01", "end_date": "2026-12-21"}, {"kind": "기타", **days}, {"start_date": "2026-12-22", "end_date": "2026-12-21"}):
        assert (await call("bid_search", bad, bids)).is_error


@pytest.mark.anyio
async def test_contract_search():
    def deals(request):
        p = request.url.params
        assert p["cntrctCnclsBgnDate"] == p["cntrctCnclsEndDate"]
        return reply(DEALS, p)

    day = {"start_date": "2026-12-21", "end_date": "2026-12-21"}
    r = (await call("contract_search", day, deals)).structured_content
    assert r["matched"] == 3 and r["total"] == 9800 and r["contracts"][0]["no"] == "C2-00" and r["by_method"]["수의계약"] == {"count": 2, "amount": 800}  # 변경 계약은 한 번만 셈
    assert not any(s in str(r) for s in ("김가짜", "000-00"))
    assert any("차수" in c for c in r["cautions"]) and r["contracts"][1]["changed"] is True
    r = (await call("contract_search", {"new_only": True, **day}, deals)).structured_content
    assert {c["no"] for c in r["contracts"]} == {"C2-00", "C3-00"}
    r = (await call("contract_search", {"culture_only": True, "private_only": True, **day}, deals)).structured_content
    assert [c["amount"] for c in r["contracts"]] == [700]
    assert (await call("contract_search", {"start_date": "2026-12-10", "end_date": "2026-12-21"}, deals)).is_error


@pytest.mark.anyio
async def test_bid_result():
    rows, pages = result("X", 1500) + result("B1", 3, won=0) + result("Y", 3000) + result("B2", 2), []

    def opened(request):
        p = request.url.params
        assert p["bsnsDivCd"] == "5" and p["opengBgnDt"] == "202612221100"
        pages.append(int(p["pageNo"]))
        return reply(rows, p)

    q = {"kind": "용역", "open_date": "2026-12-22", "open_time": "11:00"}
    r = (await call("bid_result", {"notice_no": "B1-000", **q}, opened)).structured_content
    assert r["winner"] == {"company": "업체1", "amount": 100, "rate_pct": 88.1} and r["bidders"] == 3 and r["complete"] and "박가짜" not in str(r)
    r = (await call("bid_result", {"notice_no": "B2", **q}, opened)).structured_content
    assert r["bidders"] == 2 and "winner" not in {k for k, v in r.items() if v} and "낙찰자" in r["note"]
    r = (await call("bid_result", {"notice_no": "없음", **q}, opened)).structured_content
    assert r["complete"] and "찾지 못했" in r["note"]
    assert (await call("bid_result", {"notice_no": "B1", **q, "kind": "외자"}, opened)).is_error


@pytest.mark.anyio
async def test_result_stops_and_says_so():
    rows = result("X", 999 * 9)
    c = g2b.G2bClient(KEY, transport=httpx2.MockTransport(lambda q: reply(rows, q.url.params)))
    got = await c.result("Z", "용역", "202612221100", max_pages=3)
    assert got["complete"] is False and got["pages"] == 9 and got["rows"] == []
    await c.aclose()


@pytest.mark.anyio
async def test_span_time_limit_and_errors():
    clock = iter(range(0, 100000, 30))
    c = g2b.G2bClient(KEY, transport=httpx2.MockTransport(lambda q: reply([], q.url.params)), monotonic=lambda: next(clock), min_interval=0)
    from datetime import date

    got = await c.span(g2b.BID, date(2026, 12, 18), date(2026, 12, 21))
    assert got["left"] and "2026-12-21" not in got["left"]  # 늦은 날부터 읽고, 못 읽은 날을 알린다
    await c.aclose()
    err = httpx2.Response(200, json={"nkoneps.com.response.ResponseError": {"header": {"resultCode": "07", "resultMsg": "입력범위값 초과 에러"}}})
    r = await call("bid_search", {}, lambda q: err)
    assert r.is_error and "입력범위값" in r.content[0].text and KEY not in r.content[0].text


def test_culture_group():
    G = g2b.culture_group
    assert G("문화체육관광부 국립중앙박물관 청주박물관") == ("부처·소속기관", "문화") and G("국가유산청 궁능유적본부") == ("부처·소속기관", "국가유산")
    assert G("서울올림픽기념국민체육진흥공단 경륜경정총괄본부") == ("산하·관련기관", "체육") and G("한국관광공사") == ("산하·관련기관", "관광") and G("한국문화관광연구원") == ("산하·관련기관", "문화")
    assert G("예술의전당") == ("산하·관련기관", "문화") and G("재단법인 화성시문화관광재단") == ("지역기관", "문화") and G("경기관광공사") == ("지역기관", "관광") and G("가짜시체육회") == ("지역기관", "체육")
    assert G("대한체육회 가짜도체육회") == ("지역기관", "체육") and G("한국에너지정보문화재단") is None
    for no in ("경기도교육청 가짜체육고등학교", "충청남도 천안시 도서관본부", "서울특별시", "가짜영상대학교산학협력단", "", None):
        assert G(no) is None
