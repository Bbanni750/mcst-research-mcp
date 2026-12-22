"""출입국관광통계(공공데이터포털) 클라이언트·도구 테스트 — 인터넷 없이 가짜 응답과 가짜 클라이언트로 검사한다.

응답 예시는 활용가이드 v1.3의 예제 형식을 흉내 낸 가짜 값이다(실제 수치 아님).
"""

from datetime import date

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import config, ext_tools, server, tour_tools
from mcst_stat_mcp.extbase import ExternalApiError
from mcst_stat_mcp.tourstat import TourStatClient

FAKE_KEY = "TOURTESTKEY0123456789abcdefABCDEF0123456789abcdefABCDEF01234567"


def body(items: str, total: int) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><response><header><resultCode>0000</resultCode>'
        f"<resultMsg>OK</resultMsg></header><body><items>{items}</items><numOfRows>1000</numOfRows>"
        f"<pageNo>1</pageNo><totalCount>{total}</totalCount></body></response>"
    )


def item(**kw) -> str:
    return "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in kw.items()) + "</item>"


GATEWAY_403 = """<?xml version="1.0" encoding="UTF-8"?><OpenAPI_ServiceResponse><cmmMsgHeader>
<errMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</errMsg><returnAuthMsg>등록되지 않은 서비스키</returnAuthMsg>
<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"""


class Server:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        return self.responses.pop(0)


async def _nosleep(_s):
    return None


def client(srv) -> TourStatClient:
    return TourStatClient(FAKE_KEY, transport=httpx2.MockTransport(srv), sleep=_nosleep)


def xml(text, status=200):
    return httpx2.Response(status, text=text, headers={"content-type": "application/xml"})


@pytest.fixture
def no_keys(monkeypatch, tmp_path):
    for name in ("KOPIS_API_KEY", "KOBIS_API_KEY", "DATA_GO_KR_API_KEY", "MCST_API_KEY", "MCST_INSTALL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_env_file", lambda: None)
    ext_tools.set_ext_client("datagokr", None)
    yield
    ext_tools.set_ext_client("datagokr", None)


# ---- 설정 ----

def test_encoded_key_is_decoded(monkeypatch, no_keys):
    monkeypatch.setenv("DATA_GO_KR_API_KEY", "abc%2Bdef%3D%3D")
    assert config.external_key("datagokr") == "abc+def=="
    monkeypatch.setenv("DATA_GO_KR_API_KEY", "abc+def==")
    assert config.external_key("datagokr") == "abc+def=="


# ---- 클라이언트 ----

@pytest.mark.anyio
async def test_fetch_all_pages_and_url():
    srv = Server(
        xml(body(item(natCd="112", natKorNm="중 국", num="3,000") * 2, 3)),
        xml(body(item(natCd="130", natKorNm="일 본", num="1000"), 3)),
    )
    c = client(srv)
    data = await c.fetch_all("getEdrcntTourismStatsList", {"YM": "202610", "ED_CD": "E", "NAT_CD": None})
    await c.aclose()
    assert len(data["items"]) == 3 and data["total"] == 3 and not data["truncated"]
    q = srv.requests[0].url.params
    assert srv.requests[0].url.path.endswith("/EdrcntTourismStatsService/getEdrcntTourismStatsList")
    assert q["serviceKey"] == FAKE_KEY and q["YM"] == "202610" and q["numOfRows"] == "1000" and "NAT_CD" not in q
    assert srv.requests[1].url.params["pageNo"] == "2"


@pytest.mark.anyio
async def test_gateway_error_explained_and_key_hidden():
    c = client(Server(xml(GATEWAY_403, status=403)))
    with pytest.raises(ExternalApiError) as ei:
        await c.fetch_all("getTourismBalcList", {"YM": "202012"})
    await c.aclose()
    assert ei.value.code == "30" and "활용신청" in ei.value.message
    assert FAKE_KEY not in str(ei.value)


@pytest.mark.anyio
async def test_result_code_error_and_not_xml():
    bad = body("", 0).replace("<resultCode>0000", "<resultCode>99").replace(">OK<", ">FAIL<")
    c = client(Server(xml(bad), xml("not xml")))
    with pytest.raises(ExternalApiError) as ei:
        await c.fetch_all("getTourismBalcList", {"YM": "202001"})
    assert ei.value.code == "99"
    with pytest.raises(ExternalApiError) as ei:
        await c.fetch_all("getTourismBalcList", {"YM": "202002"})
    assert ei.value.code == "FORMAT"
    await c.aclose()


# ---- 입력값 ----

def test_month_range_and_resolvers(monkeypatch):
    assert tour_tools.month_range("2025-11", "2026-02") == [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]
    assert tour_tools.month_range(None, "202603") == [(2026, 3)]
    with pytest.raises(Exception):
        tour_tools.month_range("2024-01", "2026-12")  # 36개월
    with pytest.raises(Exception):
        tour_tools.month_range("2026-13", None)
    assert tour_tools.resolve_country("중국") == "112"
    assert tour_tools.resolve_country("미국") == "275"
    assert tour_tools.resolve_country("130") == "130"
    assert tour_tools._resolve("20대", tour_tools.ts.AGES, tour_tools.AGE_ALIASES, "연령대") == "30"
    assert tour_tools._resolve("관광", tour_tools.ts.PURPOSES, {}, "목적") == "02"
    assert tour_tools._resolve("2", tour_tools.ts.PURPOSES, {}, "목적") == "02"
    assert tour_tools._resolve("인천공항", tour_tools.ts.PORTS, {}, "입·출국항") == "IA"


# ---- 도구(가짜 클라이언트) ----

class FakeTour:
    def __init__(self, pages: dict[str, list[dict]]):
        self.pages = pages
        self.calls: list[tuple[str, dict]] = []

    async def fetch_all(self, op, params, max_pages=5):
        self.calls.append((op, {k: v for k, v in params.items() if v}))
        rows = self.pages.get(f"{op}:{params.get('YM')}", [])
        return {"items": [dict(r) for r in rows], "total": len(rows), "truncated": False}


async def call(name, args=None):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args or {})


@pytest.mark.anyio
async def test_tour_tools_registered_readonly():
    async with Client(server.mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    for n in ("tour_visitor_counts", "tour_visitor_details", "tour_avg_stay", "tour_balance"):
        assert tools[n].description and tools[n].annotations.read_only_hint is True


@pytest.mark.anyio
async def test_visitor_counts_top_countries_and_missing_month(no_keys):
    op = "getEdrcntTourismStatsList"
    fake = FakeTour({
        f"{op}:202609": [{"natCd": "112", "natKorNm": "중 국", "num": "300"},
                         {"natCd": "130", "natKorNm": "일 본", "num": "100"}],
    })
    ext_tools.set_ext_client("datagokr", fake)
    r = await call("tour_visitor_counts", {"start_month": "2026-09", "end_month": "2026-10", "top": 1})
    assert not r.is_error, r.content[0].text
    d = r.structured_content
    assert d["monthly"] == [{"month": "2026-09", "visitors": 400}, {"month": "2026-10", "visitors": None}]
    assert d["top_countries"] == [{"country": "중국", "visitors": 300, "share_percent": 75.0}]
    assert d["missing_months"] == ["2026-10"]
    assert "한국문화관광연구원" in d["source"]["citation"] and "표본조사" in d["source"]["data_note"]
    assert fake.calls[0][1] == {"YM": "202609", "ED_CD": "E"}


@pytest.mark.anyio
async def test_visitor_counts_outbound_uses_korea(no_keys):
    op = "getEdrcntTourismStatsList"
    fake = FakeTour({f"{op}:202610": [{"natCd": "100", "natKorNm": "한 국", "num": "2382464"}]})
    ext_tools.set_ext_client("datagokr", fake)
    r = await call("tour_visitor_counts", {"direction": "outbound", "start_month": "202610"})
    d = r.structured_content
    assert d["period_total"] == 2382464 and "top_countries" not in d
    assert fake.calls[0][1] == {"YM": "202610", "ED_CD": "D", "NAT_CD": "100"}


@pytest.mark.anyio
async def test_visitor_details_groups_and_requires_country(no_keys):
    op = "getForeignTuristStatsList"
    rows = [
        {"sexCd": "F", "sex": "여성", "ageCd": "30", "age": "21 - 30", "num": "70"},
        {"sexCd": "F", "sex": "여성", "ageCd": "40", "age": "31 - 40", "num": "10"},
        {"sexCd": "M", "sex": "남성", "ageCd": "30", "age": "21 - 30", "num": "20"},
    ]
    fake = FakeTour({f"{op}:202610": rows})
    ext_tools.set_ext_client("datagokr", fake)
    r = await call("tour_visitor_details", {"group_by": "sex", "month": "2026-10", "country": "일본",
                                            "purpose": "관광"})
    assert not r.is_error, r.content[0].text
    d = r.structured_content
    assert d["total"] == 100
    assert d["groups"][0] == {"code": "F", "name": "여성", "visitors": 80, "share_percent": 80.0}
    assert fake.calls[0][1] == {"YM": "202610", "NAT_CD": "130", "TRA_PURP_CD": "02"}

    r = await call("tour_visitor_details", {"group_by": "age", "month": "2026-10"})
    assert r.is_error and "country" in r.content[0].text
    r = await call("tour_visitor_details", {"group_by": "purpose", "direction": "outbound"})
    assert r.is_error


@pytest.mark.anyio
async def test_avg_stay_sorted_by_total_days(no_keys):
    op = "getForeignTuristAvrgList"
    fake = FakeTour({f"{op}:202610": [
        {"natCd": "391", "natKorNm": "크로아티아", "sojAvg": "9.2", "sojTot": "4039"},
        {"natCd": "130", "natKorNm": "일 본", "sojAvg": "3.1", "sojTot": "971444"},
    ]})
    ext_tools.set_ext_client("datagokr", fake)
    r = await call("tour_avg_stay", {"month": "2026-10"})
    rows = r.structured_content["rows"]
    assert rows[0] == {"country": "일본", "country_code": "130", "avg_stay_days": 3.1, "total_stay_days": 971444}


@pytest.mark.anyio
async def test_balance_default_and_after_2020(no_keys):
    op = "getTourismBalcList"
    fake = FakeTour({f"{op}:202012": [{"tr": "745100", "te": "1096400", "tb": "-351300",
                                       "trPerhead": "11951", "tePerhead": "13540", "ym": "202012"}]})
    ext_tools.set_ext_client("datagokr", fake)
    r = await call("tour_balance")
    d = r.structured_content
    assert d["rows"][0]["tb"] == -351300 and d["rows"][0]["month"] == "2020-12"
    r = await call("tour_balance", {"start_month": "2020-12", "end_month": "2021-01"})
    d = r.structured_content
    assert d["missing_months"] == ["2021-01"] and "2020-12" in d["note"]
    assert len(fake.calls) == 2  # 2021-01은 호출하지 않는다


@pytest.mark.anyio
async def test_missing_key_is_tool_error_and_in_guide(no_keys):
    r = await call("tour_avg_stay", {"month": "2026-10"})
    assert r.is_error and "DATA_GO_KR_API_KEY" in r.content[0].text
    server.set_client(None)
    r = await call("get_api_key_guide", {"check": False})
    assert r.structured_content["other_apis"]["datagokr"]["key_status"] == "missing"


def test_default_month_is_two_months_back(monkeypatch):
    class D(date):
        @classmethod
        def today(cls):
            return cls(2026, 1, 15)

    monkeypatch.setattr(tour_tools, "date", D)
    assert tour_tools.default_month() == (2025, 11)


@pytest.mark.anyio
async def test_one_month_timeout_does_not_fail_whole_range(no_keys):
    class Flaky(FakeTour):
        async def fetch_all(self, op, params, max_pages=5):
            if params["YM"] == "202609":
                raise ExternalApiError("출입국관광통계", "NETWORK", "연결 실패", op)
            return await super().fetch_all(op, params, max_pages)

    op = "getEdrcntTourismStatsList"
    fake = Flaky({f"{op}:202608": [{"natCd": "130", "natKorNm": "일 본", "num": "10"}],
                  f"{op}:202610": [{"natCd": "130", "natKorNm": "일 본", "num": "20"}]})
    ext_tools.set_ext_client("datagokr", fake)
    r = await call("tour_visitor_counts", {"start_month": "2026-08", "end_month": "2026-10", "country": "일본"})
    assert not r.is_error, r.content[0].text
    d = r.structured_content
    assert d["period_total"] == 30 and d["failed_months"] == ["2026-09"] and "missing_months" not in d
