"""KOPIS·KOBIS 클라이언트·도구 테스트 — 인터넷 없이 가짜 응답(MockTransport)과 가짜 클라이언트로 검사한다.

응답 예시는 각 기관 Open API 명세 화면의 예제 형식을 줄여 흉내 낸 가짜 값이다(실제 수치 아님).
"""

import logging
from datetime import date, timedelta

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import config, ext_tools, server
from mcst_stat_mcp.extbase import ExternalApiError
from mcst_stat_mcp.kobis import KobisClient
from mcst_stat_mcp.kopis import KopisClient, parse_xml_rows

FAKE_KEY = "EXTTESTKEY0123456789abcdef"

LIST_XML = """<?xml version="1.0" encoding="UTF-8"?>
<dbs>
  <db><mt20id>PF000001</mt20id><prfnm>가짜 연극</prfnm><genrenm>연극</genrenm><area>서울특별시</area></db>
  <db><mt20id>PF000002</mt20id><prfnm>가짜 뮤지컬</prfnm><genrenm>뮤지컬</genrenm><area>부산광역시</area></db>
</dbs>"""

DETAIL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<dbs><db>
  <mt20id>PF000001</mt20id><prfnm>가짜 연극</prfnm><pcseguidance>전석 10,000원</pcseguidance>
  <styurls><styurl>http://example.invalid/1.jpg</styurl></styurls>
  <relates>
    <relate><relatenm>예매처A</relatenm><relateurl>http://example.invalid/a</relateurl></relate>
    <relate><relatenm>예매처B</relatenm><relateurl>http://example.invalid/b</relateurl></relate>
  </relates>
</db></dbs>"""

VENUE_XML = """<dbs><db><fcltynm>가짜공원</fcltynm><mt10id>FC000001</mt10id><seatscale>1,234</seatscale>
<mt13s><mt13><prfplcnm>A홀</prfplcnm><seatscale>1,000</seatscale></mt13></mt13s></db></dbs>"""

STATS_XML = """<prfsts><prfst><cate>연극</cate><prfdtcnt>1,003</prfdtcnt><nmrs>55345</nmrs>
<nmrsshr>12.8</nmrsshr><amount>1496352101</amount></prfst></prfsts>"""

KOPIS_ERR = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?><dbs><db><returncode>02</returncode>
<errmsg>SERVICE KEY IS NOT REGISTERED ERROR</errmsg><responsetime>2026-12-16 09:11:06</responsetime></db></dbs>"""

KOPIS_NODATA = """<dbs><db><returncode>04</returncode><errmsg>NODATA ERROR</errmsg></db></dbs>"""

DAILY_JSON = {
    "boxOfficeResult": {
        "boxofficeType": "일별 박스오피스",
        "showRange": "20261201~20261201",
        "dailyBoxOfficeList": [
            {"rnum": "1", "rank": "1", "rankInten": "0", "rankOldAndNew": "OLD", "movieCd": "20260001",
             "movieNm": "가짜 영화", "openDt": "2026-11-20", "salesAmt": "123456789", "salesShare": "40.5",
             "audiCnt": "12345", "audiAcc": "456789", "scrnCnt": "1000", "showCnt": "4000"},
        ],
    }
}


class Server:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Sleeps:
    def __init__(self):
        self.calls = []

    async def __call__(self, s):
        self.calls.append(s)


def kopis_client(srv, **kw):
    return KopisClient(FAKE_KEY, transport=httpx2.MockTransport(srv), sleep=Sleeps(), **kw)


def kobis_client(srv, **kw):
    return KobisClient(FAKE_KEY, transport=httpx2.MockTransport(srv), sleep=Sleeps(), **kw)


def xml(text):
    return httpx2.Response(200, text=text, headers={"content-type": "application/xml; charset=UTF-8"})


# ---- 설정 ----

@pytest.fixture
def no_ext_keys(monkeypatch, tmp_path):
    for name in ("KOPIS_API_KEY", "KOBIS_API_KEY", "DATA_GO_KR_API_KEY", "MCST_API_KEY", "MCST_INSTALL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_env_file", lambda: None)
    for name in ("kopis", "kobis", "datagokr"):
        ext_tools.set_ext_client(name, None)
    yield
    for name in ("kopis", "kobis", "datagokr"):
        ext_tools.set_ext_client(name, None)


def test_external_key_from_value_or_url(monkeypatch, no_ext_keys):
    monkeypatch.setenv("KOPIS_API_KEY", f'  "{FAKE_KEY}" ')
    assert config.external_key("kopis") == FAKE_KEY
    monkeypatch.setenv("KOBIS_API_KEY", f"https://www.kobis.or.kr/x.json?key={FAKE_KEY}&targetDt=20120101")
    assert config.external_key("kobis") == FAKE_KEY
    monkeypatch.setenv("KOPIS_API_KEY", f"http://kopis.or.kr/openApi/restful/pblprfr?service={FAKE_KEY}&cpage=1")
    assert config.external_key("kopis") == FAKE_KEY


def test_external_key_missing_and_invalid(monkeypatch, no_ext_keys):
    status, msg, src = config.external_key_status("kopis")
    assert status == "missing" and src.kind == "none" and "KOPIS_API_KEY" in msg
    with pytest.raises(config.ConfigError):
        config.external_key("kobis")
    monkeypatch.setenv("KOBIS_API_KEY", "https://www.kobis.or.kr/x.json?targetDt=1")
    status, msg, _ = config.external_key_status("kobis")
    assert status == "invalid"
    monkeypatch.setenv("KOBIS_API_KEY", "ab cd")
    assert config.external_key_status("kobis")[0] == "invalid"


def test_external_key_from_dotenv(no_ext_keys, tmp_path):
    (tmp_path / ".env").write_text(f"KOBIS_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    status, _, src = config.external_key_status("kobis")
    assert status == "set" and src.kind == "dotenv"
    assert FAKE_KEY not in repr(src)


# ---- KOPIS 클라이언트 ----

def test_parse_xml_rows_nested_lists():
    rows = parse_xml_rows(DETAIL_XML)
    assert len(rows) == 1
    d = rows[0]
    assert d["styurls"] == ["http://example.invalid/1.jpg"]  # 하나뿐이어도 목록
    assert [r["relatenm"] for r in d["relates"]] == ["예매처A", "예매처B"]
    venue = parse_xml_rows(VENUE_XML)[0]
    assert venue["mt13s"] == [{"prfplcnm": "A홀", "seatscale": "1,000"}]
    assert parse_xml_rows("<dbs></dbs>") == []


@pytest.mark.anyio
async def test_kopis_request_url_and_memory_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    srv = Server(xml(LIST_XML))
    async with kopis_client(srv) as c:
        rows = await c.performances({"stdate": "20261201", "eddate": "20261231", "cpage": "1", "rows": "10",
                                     "shcate": None})
        again = await c.performances({"stdate": "20261201", "eddate": "20261231", "cpage": "1", "rows": "10"})
    assert [r["mt20id"] for r in rows] == ["PF000001", "PF000002"] and again == rows
    assert len(srv.requests) == 1  # 두 번째는 메모리 캐시
    req = srv.requests[0]
    assert req.url.scheme == "https" and req.url.host == "kopis.or.kr"
    assert req.url.path == "/openApi/restful/pblprfr"
    assert req.url.params["service"] == FAKE_KEY
    assert "shcate" not in req.url.params  # 빈 값은 보내지 않음
    assert not list(tmp_path.rglob("*.json"))  # 디스크에 저장하지 않음


@pytest.mark.anyio
async def test_kopis_error_hides_key_and_nodata_is_empty(caplog):
    caplog.set_level(logging.DEBUG)
    srv = Server(xml(KOPIS_ERR), xml(KOPIS_ERR), xml(KOPIS_NODATA))
    async with kopis_client(srv) as c:
        for _ in range(2):
            with pytest.raises(ExternalApiError) as exc:
                await c.box_office({"stdate": "20261201", "eddate": "20261207"})
            assert exc.value.code == "02" and "KOPIS_API_KEY" in str(exc.value)
            assert FAKE_KEY not in str(exc.value)
        assert await c.performance_detail("PF999999") == []
    assert len(srv.requests) == 3  # 오류는 캐시하지 않음
    for rec in caplog.records:
        assert FAKE_KEY not in rec.getMessage()


@pytest.mark.anyio
async def test_kopis_network_error_retries_then_hides_key():
    leaky = f"connect failed https://kopis.or.kr/...?service={FAKE_KEY}"
    srv = Server(httpx2.ConnectError(leaky), httpx2.ConnectError(leaky))
    async with kopis_client(srv) as c:
        with pytest.raises(ExternalApiError) as exc:
            await c.venues({"cpage": "1", "rows": "5"})
    assert exc.value.code == "NETWORK" and FAKE_KEY not in str(exc.value)
    assert exc.value.__cause__ is None and len(srv.requests) == 2


@pytest.mark.anyio
async def test_kopis_not_xml():
    srv = Server(httpx2.Response(200, text="<html><body>점검 중"))
    async with kopis_client(srv) as c:
        with pytest.raises(ExternalApiError) as exc:
            await c.stats("prfstsCate", {"stdate": "20261201", "eddate": "20261207"})
    assert exc.value.code == "FORMAT"


# ---- KOBIS 클라이언트 ----

@pytest.mark.anyio
async def test_kobis_unwraps_result_and_builds_url():
    srv = Server(httpx2.Response(200, json=DAILY_JSON),
                 httpx2.Response(200, json={"codes": [{"fullCd": "0105001000", "korNm": "서울시"}]}))
    async with kobis_client(srv) as c:
        r = await c.daily_box_office({"targetDt": "20261201", "itemPerPage": "10"})
        codes = await c.codes("0105000000")
    assert r["dailyBoxOfficeList"][0]["movieNm"] == "가짜 영화"
    assert codes["codes"][0]["korNm"] == "서울시"  # …Result 없이 오는 응답
    req = srv.requests[0]
    assert req.url.host == "www.kobis.or.kr" and req.url.scheme == "https"
    assert req.url.path == "/kobisopenapi/webservice/rest/boxoffice/searchDailyBoxOfficeList.json"
    assert req.url.params["key"] == FAKE_KEY


@pytest.mark.anyio
async def test_kobis_fault_info_raises():
    fault = {"faultInfo": {"message": "유효하지않은 키값입니다.", "errorCode": "320010"}}
    srv = Server(httpx2.Response(200, json=fault))
    async with kobis_client(srv) as c:
        with pytest.raises(ExternalApiError) as exc:
            await c.movie_info("20260001")
    assert exc.value.code == "320010" and "KOBIS_API_KEY" in str(exc.value)
    assert FAKE_KEY not in str(exc.value)


# ---- 도구 (가짜 클라이언트) ----

class FakeKobis:
    def __init__(self):
        self.calls = []

    async def daily_box_office(self, params):
        self.calls.append(("daily", params))
        return DAILY_JSON["boxOfficeResult"]

    async def weekly_box_office(self, params):
        self.calls.append(("weekly", params))
        return {"boxofficeType": "주말 박스오피스", "showRange": "20261127~20261129", "yearWeekTime": "202648",
                "weeklyBoxOfficeList": []}


class FakeKopis:
    def __init__(self):
        self.calls = []

    async def performances(self, params):
        self.calls.append(("pblprfr", params))
        return parse_xml_rows(LIST_XML)

    async def stats(self, path, params):
        self.calls.append((path, params))
        return parse_xml_rows(STATS_XML)

    async def box_office(self, params):
        self.calls.append(("boxoffice", params))
        return [{"rnum": "2", "prfnm": "B", "mt20id": "PF2"}, {"rnum": "1", "prfnm": "A", "mt20id": "PF1"}]


@pytest.fixture
def fakes(no_ext_keys):
    kb, kp = FakeKobis(), FakeKopis()
    ext_tools.set_ext_client("kobis", kb)
    ext_tools.set_ext_client("kopis", kp)
    return kb, kp


async def call(name, args=None):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args or {})


@pytest.mark.anyio
async def test_ext_tools_registered_readonly():
    async with Client(server.mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    names = {
        "kobis_box_office", "kobis_search_movies", "kobis_movie_info", "kobis_codes",
        "kopis_search_performances", "kopis_performance_detail", "kopis_search_venues",
        "kopis_venue_detail", "kopis_box_office", "kopis_stats",
    }
    assert names <= set(tools)
    for n in names:
        assert tools[n].description and tools[n].annotations.read_only_hint is True


@pytest.mark.anyio
async def test_kobis_box_office_defaults_to_yesterday_with_numbers_and_source(fakes):
    kb, _ = fakes
    r = await call("kobis_box_office")
    assert not r.is_error, r.content[0].text
    d = r.structured_content
    _, params = kb.calls[0]
    assert params["targetDt"] == (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    m = d["movies"][0]
    assert m["audiCnt"] == 12345 and m["salesShare"] == 40.5 and m["movieCd"] == "20260001"
    assert d["fields"]["audiCnt"] == "관객수"
    assert "KOBIS" in d["source"]["citation"] and "섞지 말고" in d["source"]["usage_note"]


@pytest.mark.anyio
async def test_kobis_box_office_weekend_and_validation(fakes):
    kb, _ = fakes
    r = await call("kobis_box_office", {"period": "weekend", "target_date": "2026-11-29", "nation": "korean"})
    assert not r.is_error
    _, params = kb.calls[0]
    assert params["weekGb"] == "1" and params["repNationCd"] == "K" and params["targetDt"] == "20261129"
    assert r.structured_content["year_week"] == "202648"
    bad = await call("kobis_box_office", {"target_date": date.today().isoformat()})
    assert bad.is_error and "집계" in bad.content[0].text
    bad = await call("kobis_box_office", {"period": "monthly"})
    assert bad.is_error


@pytest.mark.anyio
async def test_kopis_performances_genre_area_names_and_default_range(fakes):
    _, kp = fakes
    r = await call("kopis_search_performances", {"genre": "뮤지컬", "area": "부산", "state": "공연중"})
    assert not r.is_error, r.content[0].text
    _, params = kp.calls[0]
    assert params["shcate"] == "GGGA" and params["signgucode"] == "26" and params["prfstate"] == "02"
    assert params["stdate"] == date.today().strftime("%Y%m%d")
    assert params["eddate"] == (date.today() + timedelta(days=30)).strftime("%Y%m%d")
    d = r.structured_content
    assert d["performances"][0]["performance_id"] == "PF000001"
    assert "발권된 분량" in d["source"]["required_note"]


@pytest.mark.anyio
async def test_kopis_range_over_31_days_rejected(fakes):
    r = await call("kopis_search_performances", {"start_date": "2026-01-01", "end_date": "2026-03-01"})
    assert r.is_error and "31일" in r.content[0].text
    r = await call("kopis_stats", {"by": "weekday", "start_date": "2026-12-01", "end_date": "2026-12-10"})
    assert r.is_error and "7일" in r.content[0].text  # 요일별 공연통계는 7일까지
    r = await call("kopis_search_performances", {"genre": "판소리랩"})
    assert r.is_error and "장르" in r.content[0].text


def test_kopis_genre_codes_match_live_labels():
    """2026-12-25 실제 응답: shcate=EEEA는 '복합', EEEB는 '서커스/마술'만 돌려준다. 전에 둘이 바뀌어 있었다."""
    from mcst_stat_mcp.kopis import GENRES, GENRE_ALIASES

    assert GENRES["EEEA"] == "복합" and GENRES["EEEB"] == "서커스/마술"
    assert GENRE_ALIASES["복합"] == "EEEA" and GENRE_ALIASES["서커스"] == GENRE_ALIASES["마술"] == "EEEB"
    assert set(GENRE_ALIASES.values()) == set(GENRES)
    for alias, code in GENRE_ALIASES.items():  # 이름에 든 별명은 그 장르의 코드를 가리킨다
        named = [c for c, label in GENRES.items() if alias in label]
        assert not named or code in named, alias


@pytest.mark.anyio
async def test_kopis_stats_genre_numbers_and_ignored_filters(fakes):
    _, kp = fakes
    r = await call("kopis_stats", {"by": "genre", "start_date": "20261201", "end_date": "20261207", "title": "x"})
    assert not r.is_error, r.content[0].text
    path, params = kp.calls[0]
    assert path == "prfstsCate" and params["stdate"] == "20261201" and params["eddate"] == "20261207"
    d = r.structured_content
    row = d["rows"][0]
    assert row["prfdtcnt"] == 1003 and row["nmrsshr"] == 12.8
    assert d["period"] == "2026.12.01~2026.12.07"
    assert "title" in d["note"]
    r = await call("kopis_stats", {"basis": "booking", "by": "area"})
    assert r.is_error and "조합" in r.content[0].text


@pytest.mark.anyio
async def test_kopis_box_office_sorted_by_rank(fakes):
    r = await call("kopis_box_office", {"start_date": "2026-12-01"})
    assert not r.is_error
    d = r.structured_content
    assert [x["rnum"] for x in d["ranking"]] == [1, 2]
    assert d["period"] == "2026.12.01~2026.12.07"


@pytest.mark.anyio
async def test_missing_ext_key_is_tool_error(no_ext_keys):
    r = await call("kobis_box_office")
    assert r.is_error and "KOBIS_API_KEY" in r.content[0].text
    r = await call("kopis_stats", {"by": "area"})
    assert r.is_error and "KOPIS_API_KEY" in r.content[0].text


@pytest.mark.anyio
async def test_api_key_guide_lists_other_apis(monkeypatch, no_ext_keys):
    monkeypatch.setenv("KOPIS_API_KEY", FAKE_KEY)
    server.set_client(None)
    r = await call("get_api_key_guide", {"check": False})
    assert not r.is_error
    d = r.structured_content
    assert FAKE_KEY not in r.content[0].text
    assert d["other_apis"]["kopis"]["key_status"] == "set"
    assert d["other_apis"]["kobis"]["key_status"] == "missing"
    assert any("KOBIS_API_KEY" in w for w in d["other_apis"]["kobis"]["where_to_put"])


@pytest.mark.anyio
async def test_kopis_venue_detail_numbers_in_halls(no_ext_keys):
    class FakeVenue:
        async def venue_detail(self, vid):
            return parse_xml_rows(VENUE_XML)

    ext_tools.set_ext_client("kopis", FakeVenue())
    r = await call("kopis_venue_detail", {"venue_id": "fc000001"})
    assert not r.is_error, r.content[0].text
    v = r.structured_content["venue"]
    assert v["seatscale"] == 1234 and v["mt13s"][0]["seatscale"] == 1000


@pytest.mark.anyio
async def test_kobis_movie_code_with_letters_accepted(no_ext_keys):
    class FakeInfo:
        async def movie_info(self, code):
            return {"movieInfo": {"movieCd": code, "movieNm": "가짜", "audits": [{"auditNo": "1", "watchGradeNm": "15세"}]}}

    ext_tools.set_ext_client("kobis", FakeInfo())
    r = await call("kobis_movie_info", {"movie_code": "2025A108"})
    assert not r.is_error and r.structured_content["movie_code"] == "2025A108"
    bad = await call("kobis_movie_info", {"movie_code": "20&key=x"})
    assert bad.is_error
