"""공휴일·날씨·인구·국민연금 도구 — 가짜 키와 지어낸 값만 쓴다."""

from datetime import date

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import background_tools as bg
from mcst_stat_mcp import ext_tools, opendata, server

KEY = "BACKGROUNDTESTKEY0123456789"


async def call(tool, args, handler=None):
    async def no_wait(_):
        return None

    if handler:
        ext_tools.set_ext_client("opendata", opendata.OpenDataClient(KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client("opendata", None)


def answer(items, total=None):
    return httpx2.Response(200, json={"response": {"header": {"resultCode": "00", "resultMsg": "OK"}, "body": {"totalCount": len(items) if total is None else total, "items": {"item": items} if items else ""}}})


def test_month_counts_and_breaks():
    off = {date(2026, 9, 24): ["추석"], date(2026, 9, 25): ["추석"], date(2026, 9, 26): ["추석"], date(2026, 10, 9): ["한글날"]}
    sep, octo = bg.month_counts(2026, off)[8:10]
    assert (sep["weekend_days"], sep["weekday_holidays"], sep["days_off"]) == (8, 2, 10)  # 토요일과 겹친 26일은 한 번만
    assert (octo["weekend_days"], octo["days_off"]) == (9, 10)
    assert [(b["from"], b["days"]) for b in bg.long_breaks(2026, off)] == [("2026-09-24", 4), ("2026-10-09", 3)]


def test_station_names():
    assert bg.station("강릉")[:2] == (105, "강릉") and bg.station("경주")[1] == "경주시" and bg.station("강릉시")[1] == "강릉"
    no, name, note = bg.station("강원특별자치도")
    assert (no, name) == (101, "춘천") and "대신" in note and bg.station("서울특별시")[2] is None and bg.station("경기")[1] == "수원"
    assert bg.station("고창")[1] == "고창" and bg.station("고창군")[1] == "고창군"
    with pytest.raises(Exception, match="관측소가 없습니다"):
        bg.station("없는곳")


def test_weather_sum_counts():
    raw = [{"tm": "2025-07-01", "avgTa": "28.0", "maxTa": "33.0", "minTa": "24.0", "sumRn": "0.0", "ddMes": ""}, {"tm": "2025-07-02", "avgTa": "", "maxTa": "", "minTa": "", "sumRn": "0.1", "ddMes": ""},
           {"tm": "2025-07-03", "avgTa": "26.0", "maxTa": "30.0", "minTa": "-12.0", "sumRn": "", "ddMes": "2.1"}]
    r = bg.weather_sum([bg.weather_day(x) for x in raw], 7)[0]
    assert (r["mean_temperature"], r["highest"], r["lowest"], r["rain_mm"], r["rainy_days"], r["hot_days"], r["freezing_days"], r["snow_cover_days"], r["days_with_data"]) == (27.0, 33.0, -12.0, 0.1, 1, 1, 1, 1, 3)


@pytest.mark.anyio
async def test_holidays_tool():
    def h(request):
        assert request.url.params["_type"] == "json"
        y = request.url.params["solYear"]
        return answer([{"dateName": "추석", "isHoliday": "Y", "locdate": int(y + ("0925" if y == "2026" else "1006"))}])

    r = (await call("holidays", {"year": 2026, "compare_year": 2025}, h)).structured_content
    assert r["holidays"] == [{"date": "2026-09-25", "weekday": "금", "name": "추석"}] and r["compare"][8]["difference"] == 1 and KEY not in str(r) and r["attribution"]
    e = await call("holidays", {"year": 2001}, h)
    assert e.is_error and "2004~2028" in str(e.content)


@pytest.mark.anyio
async def test_weather_tool():
    def h(request):
        assert request.url.params["stnIds"] == "108" and request.url.params["dataType"] == "JSON"
        return answer([{"tm": "2025-07-01", "avgTa": "28.0", "maxTa": "33.0", "minTa": "24.0", "sumRn": "3"}])

    r = (await call("weather_history", {"region": "서울", "start": "2025-07", "end": "2025-07"}, h)).structured_content
    assert r["rows"][0]["rain_mm"] == 3 and "31일 가운데 1일" in r["note"] and "제1유형" in r["source"]["license_note"]
    assert len((await call("weather_history", {}, h)).structured_content["rows"]) == 1  # 기간을 비우면 최근 12개월
    for bad in ({"by": "week"}, {"start": "2020", "end": "2021", "by": "day"}, {"start": "2099"}):
        assert (await call("weather_history", bad, h)).is_error


def person(code, sido, sgg="", dong="", n=10):
    ages = {f"{s}{a}AgeNmprCnt": str(n) for s in ("male", "feml") for a in range(0, 101, 10)}
    return {"admmCd": code, "ctpvNm": sido, "sggNm": sgg, "dongNm": dong, "totNmprCnt": str(22 * n), "maleNmprCnt": str(11 * n), "femlNmprCnt": str(11 * n), **ages}


def census(request):
    p = request.url.params
    old = p["srchFrYm"] < "202306"
    if p["srchFrYm"] == "209901":
        rows = []
    elif p["lv"] == "1":
        rows = [person("4200000000", "강원도") if old else person("5100000000", "강원특별자치도", n=9), person("1200000000", "전남광주통합특별시"), person("4100000000", "경기도")]
    elif p["lv"] == "2":
        assert p["admmCd"] == ("4200000000" if old else "5100000000")
        rows = [person(p["admmCd"][:2] + "15000000", "강원도" if old else "강원특별자치도", "강릉시")]
    else:
        rows = [person("5115051000", "강원특별자치도", "강릉시", "홍제동")]
    head = {"resultCode": "0" if rows else "3", "resultMsg": "NORMAL_SERVICE" if rows else "NODATA_ERROR", "totalCount": str(len(rows))}
    return httpx2.Response(200, json={"Response": {"head": head, "items": {"item": rows if len(rows) != 1 else rows[0]} if rows else ""}})


@pytest.mark.anyio
async def test_population():
    r = (await call("population_by_age", {"region": "강원", "month": "2026-11", "compare_month": "2022-11"}, census)).structured_content
    x = r["rows"][0]
    assert x["total"] == 198 and x["age_60_plus"] == 90 and x["compare"]["change"] == -22 and x["compare"]["change_percent"] == -10.0  # 이름과 코드가 바뀐 도
    assert x["age_60_plus_percent"] == 45.5 and x["age_20_39_percent"] == 18.2 and len(x["ages"]) == 11
    r = (await call("population_by_age", {"region": "강원", "district": "강릉", "by": "dong", "month": "2026-11"}, census)).structured_content
    assert r["rows"][0]["region"] == "강원특별자치도 강릉시 홍제동"
    r = (await call("population_by_age", {"region": "광주", "month": "2026-11"}, census)).structured_content
    assert "전남광주" in r["rows"][0]["region"] and any("합쳐져" in c for c in r["cautions"])
    r = (await call("population_by_age", {"region": "경기 ", "month": "2026-11"}, census)).structured_content
    assert r["rows"][0]["region"] == "경기도"
    seen = []

    def late(request):  # 지난달 자료가 아직 없으면 한 달 앞을 본다
        seen.append(request.url.params["srchFrYm"])
        return census(request) if len(seen) > 1 else httpx2.Response(200, json={"Response": {"head": {"resultCode": "3", "resultMsg": "NODATA_ERROR", "totalCount": "0"}, "items": ""}})

    r = (await call("population_by_age", {}, late)).structured_content
    assert len(r["rows"]) == 3 and seen[0] > seen[1]
    for bad, text in (({"month": "2022-09"}, "2022년 10월"), ({"district": "강릉"}, "region에 시도"), ({"region": "없는도", "month": "2026-11"}, "찾지 못"), ({"region": "강원", "by": "dong"}, "district에"), ({"month": "2099-01"}, "자료가 없")):
        e = await call("population_by_age", bad, census)
        assert e.is_error and text in str(e.content), bad


@pytest.mark.anyio
async def test_pension():
    def w(name, ym, seq, biz="111111****"):
        return {"wkplNm": name, "dataCrtYm": ym, "seq": seq, "bzowrRgstNo": biz, "wkplStylDvcd": "1", "wkplJnngStcd": "1", "wkplRoadNmDtlAddr": "서울특별시 중구 어느길"}

    def h(request):
        p, path = request.url.params, request.url.path
        assert p["dataType"] == "json"
        if path.endswith("getBassInfoSearchV2"):
            return answer([w("다른가나다관광", "202611", 9, "222222****"), w("(주)가나다", "202611", 2), w("(주)가나다", "202610", 1), w("건설사/일용/가나다 신축", "202611", 7, "333333****"), w("가나다관광공사", "202611", 8, "444444****")])
        if path.endswith("getDetailInfoSearchV2"):
            return answer([{"jnngpCnt": int(p["seq"]) * 10, "vldtVlKrnNm": "여행사업"}])
        return answer([{"nwAcqzrCnt": 3, "lssJnngpCnt": 1}])

    r = (await call("pension_workplaces", {"name": "가나다", "trend": True}, h)).structured_content
    first = r["workplaces"][0]
    assert first["name"] == "(주)가나다" and first["subscribers"] == 20 and [t["subscribers"] for t in first["trend"]] == [10, 20] and first["trend"][0]["joined"] == 3
    assert {x["name"] for x in r["workplaces"]} == {"(주)가나다", "다른가나다관광", "가나다관광공사"} and "1개는 뺐" in r["note"] and first["address"] == "서울특별시 중구"
    r = (await call("pension_workplaces", {"name": "가나다", "include_sites": True}, h)).structured_content
    assert r["found"] == 4
    for bad in ({"name": "가"}, {"name": "가나다", "business_no": "123"}):
        assert (await call("pension_workplaces", bad, h)).is_error
    r = (await call("pension_workplaces", {"name": "없는회사"}, lambda q: answer([]))).structured_content
    assert r["found"] == 0 and "찾은 사업장이 없" in r["note"]
