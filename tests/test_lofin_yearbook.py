"""지방재정365·문예연감 도구 테스트 — 가짜 키와 지어낸 값만 쓴다."""

import json
from datetime import date

import duckdb
import httpx2
import openpyxl
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, lofin, server, yearbook

KEY = "LOFINTESTKEY0123456789"


async def call(tool, args, handler=None):
    async def no_wait(_):
        return None

    if handler:
        ext_tools.set_ext_client("lofin", lofin.LofinClient(KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client("lofin", None)


def finance(rows):
    """지역은 거르고 분야코드는 무시하는, 실제 서버와 같은 가짜 서버"""

    def h(request):
        p = request.url.params
        got = [r for r in rows if p.get("wa_laf_cd") in (None, r["wa_laf_cd"])]
        n, i = int(p["pSize"]), int(p["pIndex"])
        if not got:
            return httpx2.Response(200, json={"RESULT": [{"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}]})
        return httpx2.Response(200, json={"BEDDH": [{"head": [{"list_total_count": len(got)}, {"RESULT": {"CODE": "INFO-000", "MESSAGE": "정상"}}]}, {"row": got[(i - 1) * n: i * n]}]})

    return h


ROWS = [{"fyr": "2025", "wa_laf_cd": r, "wa_laf_hg_nm": n, "fld_cd": f, "fld_nm": m, "bfae_totl_amt": 10, "bfae_prsm_amt": 5}
        for r, n in (("1100000", "서울"), ("2600000", "부산")) for f, m in (("010", "일반공공행정"), ("060", "문화및관광"))]


def test_catalog():
    ds = lofin.catalog()["datasets"]
    assert len(ds) == 146 == len({d["id"] for d in ds}) and all(d["columns"] and d["page"] for d in ds)
    assert not any("<" in lofin.years(d) for d in ds)
    assert "YCEHF" in {d["id"] for d in lofin.search("행사 축제")}


@pytest.mark.anyio
async def test_ignored_param_is_filtered_here():
    r = (await call("local_finance_get_data", {"service": "BEDDH", "params": {"fyr": "2025", "fld_cd": "060"}, "rows": 1}, finance(ROWS))).structured_content
    assert r["matched"] == 2 and r["rows"][0]["fld_nm"] == "문화및관광" and "지방재정365" in r["source"]["citation"]
    r = (await call("local_finance_get_data", {"service": "BEDDH", "params": {"fyr": "2025", "wa_laf_cd": "2600000"}, "where": {"fld_nm": "문화"}}, finance(ROWS))).structured_content
    assert [x["wa_laf_hg_nm"] for x in r["rows"]] == ["부산"]


@pytest.mark.anyio
async def test_finance_errors():
    r = await call("local_finance_get_data", {"service": "BEDDH", "params": {"fyr": "2025", "wa_laf_cd": "9"}}, finance(ROWS))
    assert r.structured_content["rows"] == [] and "2008~" in r.structured_content["note"]
    bad = lambda q: httpx2.Response(200, json={"RESULT": [{"CODE": "ERROR-290", "MESSAGE": "인증키가 유효하지 않습니다."}]})  # noqa: E731
    r = await call("local_finance_get_data", {"service": "BEDDH", "params": {"fyr": "2025"}}, bad)
    assert r.is_error and "LOFIN365_API_KEY" in r.content[0].text and KEY not in r.content[0].text and "국회" not in r.content[0].text
    for args, word in (({"service": "BEDDH"}, "fyr"), ({"service": "BEDDH", "params": {"fyr": "2025", "x": "1"}}, "없는 요청인자"), ({"service": "BEDDH", "params": {"fyr": "2025"}, "where": {"x": "1"}}, "where"), ({"service": "ZZZ"}, "찾지 못했습니다")):
        r = await call("local_finance_get_data", args, finance(ROWS))
        assert r.is_error and word in r.content[0].text


def test_values():
    y = yearbook
    assert (y.code("01_서울특별시"), y.code("2-재공연"), y.code("7번방")) == ("서울특별시", "재공연", "7번방")
    assert (y.region("02-부산광역시"), y.region("전북특별자치도"), y.region("평양"), y.region(None)) == ("부산", "전북", "기타", None)
    assert y.span("12.20-01.10", 2012) == (date(2011, 12, 20), date(2012, 1, 10))
    assert y.as_date(39083, 2007) == date(2007, 1, 1) and y.as_date("2012.02.31", 2012) is None and y.clean("\u200b가\xa0 나") == "가 나"


def test_parse_wide_sheet(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "(공연예술) 편람"
    ws.append(["연번", "대분류", None, "중분류", "소분류(장르)", None, None, "세부장르", None, None, "공연명1", "단체명", "시작일", "종료일", "공연횟수(회)", "지역 1"])
    ws.append([None] * 7 + ["양악", None, "연극"])
    ws.append([None, "공연예술", "융합", None, "양악", "연극", "혼합", "기악", "성악", "뮤지컬"])
    ws.append([1, 1, None, 2, 1, None, None, 1, 1, None, "가짜 음악회", "가짜 악단", date(2016, 3, 1), date(2016, 3, 2), 2, "서울특별시"])
    ws.append([2, 1, None, 1, 1, 1, 1, None, None, 1, "가짜 뮤지컬", "가짜 극단", date(2016, 4, 1), date(2016, 4, 5), 7, "경기도"])
    p = tmp_path / "2017(2016년도)_공연예술_편람.xlsx"
    wb.save(p)
    a, b = (dict(zip(yearbook.COLUMNS, r)) for r in yearbook.parse(p, 2016))
    assert (a["genre"], a["subgenre"], a["category"], a["region"], a["days"], a["runs"]) == ("양악", "기악;성악", "재공연", "서울", 2, 2)
    assert (b["genre"], b["genres"], b["subgenre"], b["category"]) == ("혼합", "양악;연극", "뮤지컬", "창작초연")


def test_parse_book_genre_heading(tmp_path):
    for i, name in enumerate(("소분류(장르)", "대표장르")):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "(문학) 단행본"
        ws.append(["연번", "대분류", "중분류", name, None, "서명", "저자", "발행지역"])
        ws.append([None, None, None, "시", "소설"])
        ws.append([1, "국내도서", "일반도서", None, 1, "가짜 책", "가짜 작가", "경기도"])
        p = tmp_path / f"2018(2017년도)_문학_편람{i}.xlsx"
        wb.save(p)
        r = dict(zip(yearbook.COLUMNS, yearbook.parse(p, 2017)[0]))
        assert (r["genre"], r["category"], r["region"]) == ("소설", "국내도서 일반도서", "경기")


@pytest.mark.anyio
async def test_yearbook_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("MCST_DB_PATH", str(tmp_path / "local.duckdb"))
    r = await call("yearbook_stats", {"kind": "공연"})
    assert r.is_error and "load_yearbook" in r.content[0].text
    con = duckdb.connect(str(tmp_path / "yearbook.duckdb"))
    con.execute("CREATE TABLE items (" + ", ".join(f"{c} {({'year': 'INTEGER', 'counted': 'BOOLEAN', 'start_date': 'DATE', 'end_date': 'DATE', 'runs': 'DOUBLE'}).get(c, 'VARCHAR')}" for c in yearbook.COLUMNS) + ")")
    for y, g, s, rg, n, ok in ((2014, "연극", "뮤지컬", "서울", 3, True), (2016, "연극", "연극;뮤지컬", "부산", 5, True), (2016, "무용", "발레", "서울", 1, True), (2016, "무용", "발레", "서울", 1, False)):
        con.execute("INSERT INTO items (year, kind, counted, genre, subgenre, title, start_date, runs, region) VALUES (?, '공연', ?, ?, ?, ?, ?, ?, ?)", [y, ok, g, s, f"가짜 {s} 100%", date(y, 5, 1), n, rg])
    con.close()
    r = (await call("yearbook_stats", {"kind": "공연", "start_year": 2014, "end_year": 2016})).structured_content
    assert [(x["year"], x["value"]) for x in r["rows"]] == [(2014, 1), (2016, 2)] and any("이어서 비교" in c for c in r["cautions"])
    r = (await call("yearbook_stats", {"kind": "공연", "by": "region", "genre": "뮤지컬", "start_year": 2014, "end_year": 2016, "measure": "runs"})).structured_content
    assert r["total"] == 8 and {x["region"]: x["value"] for x in r["rows"]} == {"부산": 5, "서울": 3}
    r = (await call("yearbook_search", {"kind": "공연", "keyword": "100% 발레"})).structured_content
    assert r["matched"] == 2 and "공공누리 제2유형" in r["source"]["license_note"]
    r = (await call("yearbook_search", {"kind": "공연", "keyword": "' OR 1=1 --"})).structured_content
    assert r["matched"] == 0
    assert (await call("yearbook_stats", {"kind": "공연", "by": "title"})).is_error


@pytest.mark.anyio
async def test_same_named_districts_are_not_merged(tmp_path, monkeypatch):
    monkeypatch.setenv("MCST_DB_PATH", str(tmp_path / "local.duckdb"))
    con = duckdb.connect(str(tmp_path / "yearbook.duckdb"))
    con.execute("CREATE TABLE items (" + ", ".join(f"{c} {({'year': 'INTEGER', 'counted': 'BOOLEAN', 'start_date': 'DATE', 'end_date': 'DATE', 'runs': 'DOUBLE'}).get(c, 'VARCHAR')}" for c in yearbook.COLUMNS) + ")")
    for y, kind, rg, d in ((2024, "공연", "서울", "중구"), (2024, "공연", "서울", "중구"), (2024, "공연", "부산", "중구"), (2020, "전시", "전북", "진안군"), (2022, "공연", "경북", "군위군"), (2023, "전시", "대구", "군위군")):
        con.execute("INSERT INTO items (year, kind, counted, region, district) VALUES (?, ?, true, ?, ?)", [y, kind, rg, d])
    con.close()
    r = (await call("yearbook_stats", {"kind": "공연", "by": "district"})).structured_content
    assert r["rows"] == [{"region": "서울", "district": "중구", "value": 2}, {"region": "부산", "district": "중구", "value": 1}]
    assert r["zero"] == ["대구 군위군", "전북 진안군"] and any("0건" in c for c in r["cautions"])


def test_deploy_copies_yearbook():
    s = (server.__file__ and __import__("pathlib").Path(server.__file__).parents[2] / "scripts" / "deploy_cloudrun.py").read_text("utf-8")
    assert "yearbook.duckdb" in s and "LOFIN365_API_KEY" in s
    assert json.loads(json.dumps(yearbook.OFFICIAL[2024])) == {"단행본": 15024, "전시": 17145, "국악": 2098, "양악": 14760, "연극": 9316, "무용": 1626, "혼합": 2473}
