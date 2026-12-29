"""정답 비교: 이미 공표된 값을 도구가 똑같이 돌려주는지 본다.

- 문예연감(인터넷 없이, 적재한 자료가 있을 때만): 보고서의 공식 건수, 시군구 합계.
- 나머지는 실제 API를 부른다. 실행: `uv run pytest -m live tests/test_answers.py`
  공표값이 나중에 정정되면 실패할 수 있다. 그때는 기관의 발표를 확인한 뒤 고친다. 키가 없는 기관은 건너뛴다.
KOBIS·KOPIS 값은 저장하지 않는다(이용약관: 실시간 조회).
"""

import json

import pytest
from mcp import Client

from mcst_stat_mcp import yearbook as yb
from mcst_stat_mcp.server import mcp

needs_yearbook = pytest.mark.skipif(not yb.default_db().exists(), reason="문예연감 자료를 적재하지 않은 PC")


async def ask(tool, **args):
    async with Client(mcp) as client:
        r = await client.call_tool(tool, args)
    text = r.content[0].text
    if r.is_error and "키" in text:
        pytest.skip(f"{tool}: 인증키 없음")
    assert not r.is_error, text
    return json.loads(text)


# ---- 문예연감 ----

@needs_yearbook
@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["공연", "전시", "단행본"])
async def test_yearbook_matches_official_counts(kind):
    rows = {r["year"]: r for r in (await ask("yearbook_stats", kind=kind, by="year", start_year=2010))["rows"]}
    for year in yb.OFFICIAL:
        assert rows[year]["value"] == rows[year]["official"], year


@needs_yearbook
@pytest.mark.anyio
async def test_yearbook_districts_keep_their_region():
    whole = await ask("yearbook_stats", kind="공연", by="district", start_year=2024, end_year=2024, limit=200)
    junggu = {r["region"] for r in whole["rows"] if r["district"] == "중구"}
    assert {"서울", "부산", "대구", "인천", "대전", "울산"} == junggu
    total = 0
    for region in yb.SHORT:
        one = await ask("yearbook_stats", kind="공연", by="district", region=region, start_year=2024, end_year=2024, limit=200)
        assert sum(r["value"] for r in one["rows"]) == one["total"]
        total += one["total"]
    assert total == whole["total"] == 30273


@needs_yearbook
@pytest.mark.anyio
async def test_yearbook_tells_zero_places():
    for year, place, there in ((2024, "전북 진안군", True), (2024, "경북 군위군", False), (2016, "인천 미추홀구", False)):
        r = await ask("yearbook_stats", kind="공연", by="district", region=place[:2], start_year=year, end_year=year)
        assert (place in r["zero"]) is there


# ---- 실제 API ----

@pytest.mark.live
@pytest.mark.anyio
@pytest.mark.parametrize(("direction", "year", "people"), [("inbound", 2019, 17_502_756), ("inbound", 2024, 16_369_629), ("outbound", 2024, 28_686_435)])
async def test_tourists(direction, year, people):
    assert (await ask("tour_visitor_counts", direction=direction, start_month=f"{year}-01", end_month=f"{year}-12"))["period_total"] == people


@pytest.mark.live
@pytest.mark.anyio
@pytest.mark.parametrize(("month", "people"), [("2023-12", 51_325_329), ("2024-12", 51_217_221)])
async def test_population(month, people):
    rows = (await ask("population_by_age", month=month))["rows"]
    assert len(rows) == 17 and sum(r["total"] for r in rows) == people


@pytest.mark.live
@pytest.mark.anyio
async def test_adult_reading_rate():
    rows = json.dumps(await ask("get_table_data", table_id="STBL-1029672", years=["2021", "2023", "2025"], group="전체", items=["독서한 적 있음"]), ensure_ascii=False)
    for value in ("47.5", "43", "38.5"):
        assert value in rows


@pytest.mark.live
@pytest.mark.anyio
@pytest.mark.parametrize(("year", "count"), [(2024, 1271), (2025, 1296)])
async def test_public_libraries(year, count):
    r = await ask("culture_facilities", kind="공공도서관", year=year, by="region")
    assert r["matched"] == count == sum(g["facilities"] for g in r["groups"]) and r["base_year"] == [str(year - 1)]


@pytest.mark.live
@pytest.mark.anyio
@pytest.mark.parametrize(("day", "high"), [("2018-08-01", 39.6), ("2024-08-13", 36.4)])
async def test_weather(day, high):
    assert (await ask("weather_history", region="서울", start=day, end=day, by="day"))["rows"][0]["high"] == high


@pytest.mark.live
@pytest.mark.anyio
async def test_bank_of_korea():
    cpi = await ask("econ_get_data", table="901Y009", items=["총지수"], start="2020", end="2024", cycle="연")
    assert {r["period"]: r["value"] for r in cpi["rows"]}.items() >= {"2020": 100, "2023": 111.59, "2024": 114.18}.items()
    rate = await ask("econ_get_data", table="722Y001", items=["한국은행 기준금리"], start="202312", end="202412", cycle="월")
    assert {r["period"]: r["value"] for r in rate["rows"]}.items() >= {"202312": 3.5, "202412": 3}.items()


@pytest.mark.live
@pytest.mark.anyio
async def test_hanstyle_budget():
    r = await ask("subsidy_projects", year=2026, keyword="한스타일")
    assert r["matched_budget"] == pytest.approx(80.32) and r["matched"] == 4
