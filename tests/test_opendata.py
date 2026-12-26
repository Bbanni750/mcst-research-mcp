"""지역 관광·문화시설·체육기금·공항·게임 등급 도구 — 가짜 키와 지어낸 값만 쓴다."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, game, opendata, server

KEY = "OPENDATATESTKEY0123456789"


async def call(tool, args, handler=None, name="opendata"):
    async def no_wait(_):
        return None

    if handler:
        cls = {"opendata": opendata.OpenDataClient, "game": game.GameClient}[name]
        ext_tools.set_ext_client(name, cls(KEY if name == "opendata" else "", transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client(name, None)


def answer(items, total=None, part="items"):
    body = {"totalCount": len(items) if total is None else total, part: {"item": items} if part == "items" else items}
    return httpx2.Response(200, json={"response": {"header": {"resultCode": "0000", "resultMsg": "OK"}, "body": body}})


def visitor(code, name, date, who, n, local=True):
    return {("signguCode" if local else "areaCode"): code, ("signguNm" if local else "areaNm"): name, "daywkDivNm": "일요일" if date.endswith("01") else "월요일", "touDivCd": who, "touNum": str(n), "baseYmd": date}


def test_region_names():
    f = opendata.find_districts
    assert f("경기", "수원") == {"41110": "수원시"} and f("강원", "강릉") == {"51150": "강릉시"}
    assert set(f("전남", "목포")) == {"46110", "12110"} and set(f("광주", "동구")) == {"29110", "12210"} and f("경기도", "광주") == {"41610": "광주시"}
    assert opendata.sido_codes("전북특별자치도") == ["52"] and opendata.sido_codes("경상남도") == ["48"]
    for bad in (("경기", "없는곳"), ("없는도", "강릉")):
        with pytest.raises(ValueError):
            f(*bad)


@pytest.mark.anyio
async def test_visitors_average_uses_days_with_data():
    asked = []

    def h(request):
        asked.append(dict(request.url.params))
        if len(asked) == 1:
            return httpx2.Response(200, json={"resultCode": "99", "resultMsg": "UNKNOWN_ERROR(DuplicateKeyException ...)"})
        return answer([visitor("51150", "강릉시", d, w, n) for d, k in (("20261101", 1), ("20261102", 3)) for w, n in (("2", 100 * k), ("3", 10 * k))] + [visitor("51110", "춘천시", "20261101", "2", 999)])

    r = (await call("tour_region_visitors", {"region": "강원", "district": "강릉", "start": "2026-11-01", "end": "2026-11-03"}, h)).structured_content
    assert r["rows"] == [{"region": "강릉시", "days": 2, "daily_average": {"외지인": 200, "외국인": 20}, "sum_of_days": {"외지인": 400, "외국인": 40}}]
    assert "3일 가운데 2일" in r["note"] and "관광객 수와 같지" in r["cautions"][0] and len(asked) == 2 and "resultType" not in asked[1]
    assert KEY not in str(r) and r["attribution"]
    for args, text in (({"district": "강릉"}, "region에 시도"), ({"region": "강원", "by": "district", "start": "2025", "end": "2025"}, "186일"), ({"start": "2017-01"}, "2018년"), ({"by": "해"}, "by는")):
        e = await call("tour_region_visitors", args, h)
        assert e.is_error and text in e.content[0].text


@pytest.mark.anyio
async def test_index_sends_code_and_follows_merger():
    asked = []

    def h(request):
        p = request.url.params
        asked.append((p["baseYm"], p["areaCd"], p["tarSjrnDsIxCd"]))
        a = p["areaCd"]
        return answer([{"areaNm": a, "signguCd": c, "signguNm": n, "tarSjrnDsIxVal": "50.5"} for c, n in (("0", "_"), (a + "110", "목포시"), (a + "210", "동구"))])

    r = (await call("tour_region_index", {"region": "전남", "start_month": "2026-06", "end_month": "2026-07"}, h)).structured_content
    assert asked == [("202606", "46", "21"), ("202607", "12", "21")]
    assert [(x["month"], x["district"]) for x in r["rows"]] == [("2026-06", None), ("2026-06", "목포시"), ("2026-07", "목포시")]
    assert "실제 사람 수나 금액이 아니며" in r["cautions"][0] and "전남광주" in r["note"]
    r = (await call("tour_region_index", {"region": "전남", "start_month": "2026-06", "detail": "숙박"}, h)).structured_content
    assert asked[-1][2] == "2102" and r["rows"][0]["indicator"] == "숙박 비중"


@pytest.mark.anyio
async def test_not_applied_message_names_the_dataset():
    def h(request):
        return httpx2.Response(403, json={"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnReasonCode": "30"}}})

    e = await call("tour_spot_crowding", {"region": "서울", "district": "종로"}, h)
    assert e.is_error and "15128555" in e.content[0].text and "활용신청" in e.content[0].text and KEY not in e.content[0].text


@pytest.mark.anyio
async def test_facilities_group_and_list():
    rows = [{"crtrYr": "2024", "pblshYr": "2025", "sggCd": c, "fndnMnbdNm": o, "msmNm": n, "fyerVwngNope": v, "empCnt": 5, "clctnDataNocs": 0} for c, o, n, v in
            (("11110", "국립", "가상박물관", 100), ("11140", "사립", "나상박물관", 0), ("41111", "공립", "다상박물관", 300))]

    def h(request):
        return answer(rows if request.url.params["pblshYr"] == "2025" else [], part="data")

    r = (await call("culture_facilities", {"kind": "박물관", "by": "region"}, h)).structured_content
    top = r["groups"][0]
    assert top["region"] == "서울특별시" and top["facilities"] == 2 and top["sums"]["연간관람인원수"] == 100 and top["facilities_with_value"]["연간관람인원수"] == 1 and r["base_year"] == ["2024"]
    r = (await call("culture_facilities", {"kind": "박물관", "region": "경기", "district": "수원"}, h)).structured_content
    assert [f["name"] for f in r["facilities"]] == ["다상박물관"]
    e = await call("culture_facilities", {"kind": "박물관", "measures": ["없는항목"]}, h)
    assert e.is_error and "연간관람인원수" in e.content[0].text


@pytest.mark.anyio
async def test_sports_fund_totals():
    def h(request):
        y = request.url.params["biz_yr"]
        return answer([{"biz_yr": y, "org_nm": o, "dbs_nm": "가상사업", "pgm_nm": "생활", "sprt_amt": n, "tgyl_year_bsns_amt": n * 2} for o, n in (("가상시", 10), ("나상시", 30))] if y != "2024" else [])

    r = (await call("sports_fund", {"year": 2025, "start_year": 2023, "by": "org", "limit": 1}, h)).structured_content
    assert r["years"] == [2023, 2025] and r["totals"] == {"support": 80, "budget": 160} and r["table"] == [{"org": "나상시", "rows": 2, "support": 60, "budget": 120}]
    assert "자료가 없는 해: 2024" in r["note"]
    assert (await call("sports_fund", {"kind": "예산", "org": "가상시"}, h)).is_error


@pytest.mark.anyio
async def test_airport_pages_and_limit():
    rows = [{"ARP": "GMP", "AOD": "D", "SDT": "20261101", "HH": str(9 + n % 3), "PCT": "10", "TOF": "D"} for n in range(150)]
    total = [150]

    def h(request):
        n, p = int(request.url.params["numOfRows"]), int(request.url.params["pageNo"])
        assert n <= 100
        return answer(rows[(p - 1) * n: p * n], total[0])

    r = (await call("airport_passengers", {"airport": "김포공항", "start": "2026-11-01", "end": "2026-11-02", "by": "hour"}, h)).structured_content
    assert r["total"] == 1500 and [x["hour"] for x in r["rows"]] == ["09시", "10시", "11시"] and "2일 가운데 1일" in r["note"] and r["daily_average"] == 1500
    total[0] = 99999
    e = await call("airport_passengers", {"airport": "GMP", "start": "2026-01", "end": "2026-10"}, h)
    assert e.is_error and "기간을 줄이거나" in e.content[0].text
    assert "인천공항" in (await call("airport_passengers", {"airport": "인천"}, h)).content[0].text


@pytest.mark.anyio
async def test_game_ratings():
    def h(request):
        assert "key" not in str(request.url).lower()
        g = "".join(f"<item><gametitle>가상{n}</gametitle><rateddate>2026-1{n % 2}-01</rateddate><givenrate>{'전체이용가' if n else '청소년이용불가'}</givenrate><cancelstatus>False</cancelstatus></item>" for n in range(3))
        return httpx2.Response(200, text=f"<?xml version='1.0'?><result><tcount>3</tcount>{g}</result>")

    r = (await call("game_ratings", {"start": "2026", "by": "month"}, h, "game")).structured_content
    assert r["counts"] == [{"month": "2026-10", "count": 2}, {"month": "2026-11", "count": 1}]
    r = (await call("game_ratings", {"title": "가상", "rating": "청소년"}, h, "game")).structured_content
    assert [g["title"] for g in r["games"]] == ["가상0"]
    assert (await call("game_ratings", {}, h, "game")).is_error


@pytest.mark.anyio
async def test_find_datasets_tells_where_to_apply():
    r = (await call("find_datasets", {"keyword": "캠핑"})).structured_content
    assert r["not_connected_yet"][0]["apply_at"].endswith("15101933/openapi.do") and "아직 조회할 수 없습니다" in r["note"]
