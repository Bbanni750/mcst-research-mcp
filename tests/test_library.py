"""도서관 도구 — 가짜 키와 지어낸 값만 쓴다."""

import re

import httpx2
import pytest

from mcst_stat_mcp import library_tools as lt, opendata, store
from test_opendata import KEY, call


def lib(n, **kw):
    r = {"LIBRARY_ID": f"14{n:04}", "RDFS_label": f"가상{n}도서관", "NLON_libraryType": "공공", "FOAF_phone": "031-000-0000", "NLON_openingYear": "2020", **kw}
    return "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in r.items()) + "</item>"


ROWS = [lib(n) for n in range(40)] + [lib(40, RDFS_label="가상 만화 도서관", NLON_libraryType="작은도서관", FOAF_phone="010-0000-0000", FOAF_homepage="www.example.com", NLON_openingYear=""), lib(41, RDFS_label="."), lib(42, RDFS_label="kolisnetTest"), lib(43, LIBRARY_ID="110043", FOAF_phone="02-000-0000", NLON_libraryType="전문․특수")]


def page(items, total):
    return httpx2.Response(200, text=f"<response><header><resultCode>00</resultCode></header><body><items>{''.join(items)}</items><totalCount>{total}</totalCount></body></response>")


def server(rows=ROWS, total=None, seen=None):
    def h(request):
        q = request.url.params
        n, p = int(q["numOfRows"]), int(q["pageNo"])
        assert n <= 20
        if seen is not None:
            seen.append(p)
        return page(rows[(p - 1) * n: p * n], len(rows) if total is None else total)
    return h


@pytest.mark.anyio
async def test_search_and_count():
    r = (await call("library_search", {"name": "만화"}, server())).structured_content
    assert r["matched"] == 1 and r["libraries"][0] == {"id": "140040", "name": "가상 만화 도서관", "kind": "작은도서관", "homepage": "http://www.example.com"}
    assert KEY not in str(r) and "010-" not in str(r) and r["attribution"] and r["source"]["link"].endswith("15154373/openapi.do")
    r = (await call("library_search", {"by": "kind"}, server())).structured_content
    assert r["matched"] == 42 and r["groups"][0] == {"kind": "공공도서관", "libraries": 40}  # 이름이 없거나 시험용인 두 줄은 뺀다
    r = (await call("library_search", {"by": "region"}, server())).structured_content
    assert {g["region"]: g["libraries"] for g in r["groups"]} == {"경기": 40, "서울": 1} and r["unknown"] == 1
    r = (await call("library_search", {"opened_from": 2019, "by": "opened"}, server())).structured_content
    assert r["groups"] == [{"opened": 2020, "libraries": 41}] and r["excluded_without_year"] == 1
    for kind, n in (("공공", 40), ("전문도서관", 1), ("작은 도서관", 1)):
        assert (await call("library_search", {"kind": kind}, server())).structured_content["matched"] == n
    assert (await call("library_search", {"region": "수원"}, server())).is_error and (await call("library_search", {"kind": "없는종류"}, server())).is_error


@pytest.mark.anyio
async def test_missing_rows_are_an_error_not_a_small_number():
    r = await call("library_search", {"by": "kind"}, server(total=60))
    assert r.is_error and "44줄만" in r.content[0].text


@pytest.mark.anyio
async def test_not_applied_tells_where_to_apply():
    text = "<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"
    r = await call("library_search", {}, lambda q: httpx2.Response(403, text=text))
    assert r.is_error and "15154373" in r.content[0].text and "활용신청" in r.content[0].text and KEY not in r.content[0].text


@pytest.mark.anyio
async def test_kept_once_without_mobile_numbers(tmp_path, monkeypatch):
    monkeypatch.setenv(store.ENV, str(tmp_path))
    seen = []
    for _ in range(2):
        c = opendata.OpenDataClient(KEY, transport=httpx2.MockTransport(server(seen=seen)))
        r = await c.every_page(lt.LIBRARY, lt.P_LIBRARY, lt.tidy)
        await c.aclose()
        assert r["total"] == 44 and "010" not in "".join(x["phone"] for x in r["items"])
    assert len(seen) == 4  # 전체 수 한 번과 세 쪽. 두 번째는 저장소에서 읽는다


@pytest.mark.anyio
async def test_rate_limit_is_waited_out():
    n = [0]

    def h(request):
        n[0] += 1
        if n[0] % 3 == 0:
            return httpx2.Response(429, text="<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR</errMsg><returnReasonCode>23</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
        return server()(request)

    assert (await call("library_search", {}, h)).structured_content["matched"] == 42


@pytest.mark.anyio
async def test_records():
    r = (await call("library_records", {}, lambda q: page([], 7))).structured_content
    assert set(r["records"].values()) == {7} and len(r["records"]) == 5


def test_personal_numbers_never_pass():
    assert lt.clean_phone("010-1234-5678") == "" and lt.clean_phone("02-123-4567") == "02-123-4567"
    assert lt.clean_text("문의 010 1234 5678") == "" and lt.clean_url("http://x.kr/01012345678") == ""
    assert lt.guess_region("140001", "02-000-0000") == "경기" and lt.guess_region("110001", "031-000-0000") == "" and lt.guess_region("120001", "") == ""
    assert not re.search("test", "".join(lt.REGIONS))
