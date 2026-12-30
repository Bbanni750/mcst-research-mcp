"""kopis_stats의 연·월 합계 — 가짜 키와 지어낸 값만 쓴다."""

from datetime import date, timedelta

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, kobis, kopis, server

KEY = "KOPISTESTKEY0123456789"


async def call(args, monkeypatch, skip=()):
    async def no_wait(_):
        return None

    def h(request):
        q = request.url.params
        a, z = (date(int(q[k][:4]), int(q[k][4:6]), int(q[k][6:])) for k in ("stdate", "eddate"))
        assert (z - a).days < 31
        days = [a + timedelta(i) for i in range((z - a).days + 1)]
        rows = "".join(f"<prfst><prfdt>{d:%Y%m%d}</prfdt><amount>1,000</amount><nmrs>10</nmrs><prfcnt>5</prfcnt></prfst>" for d in days if d not in skip)
        return httpx2.Response(200, text=f"<prfsts><prfst><prfdt>합계</prfdt><amount>999999</amount></prfst>{rows}</prfsts>")

    monkeypatch.setattr(kobis, "yesterday", lambda: date(2026, 12, 29))
    ext_tools.set_ext_client("kopis", kopis.KopisClient(KEY, transport=httpx2.MockTransport(h), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool("kopis_stats", args)
    finally:
        ext_tools.set_ext_client("kopis", None)


@pytest.mark.anyio
async def test_month_and_year(monkeypatch):
    r = (await call({"by": "month"}, monkeypatch)).structured_content
    assert len(r["rows"]) == 12 and r["rows"][0] == {"month": "2026-01", "amount": 31000, "nmrs": 310, "days": 31, "complete": True}
    assert r["rows"][-1]["days"] == 29 and not r["rows"][-1]["complete"] and "note" in r and r["source"]["required_note"] and KEY not in str(r)
    r = (await call({"by": "year", "start_date": "2024", "end_date": "2025"}, monkeypatch)).structured_content
    assert [(x["year"], x["days"], x["amount"], x["complete"]) for x in r["rows"]] == [("2024", 366, 366000, True), ("2025", 365, 365000, True)] and "note" not in r
    r = (await call({"by": "year", "basis": "booking", "start_date": "2026", "end_date": "2026"}, monkeypatch)).structured_content
    assert r["rows"][0]["days"] == 363 and r["period"] == "2026.01.01~2026.12.29"


@pytest.mark.anyio
async def test_missing_day_shows(monkeypatch):
    r = (await call({"by": "month", "start_date": "2026-03", "end_date": "2026-03"}, monkeypatch, {date(2026, 3, 5)})).structured_content
    assert r["rows"][0]["days"] == 30 and not r["rows"][0]["complete"]


@pytest.mark.anyio
async def test_refusals(monkeypatch):
    for args, word in (({"start_date": "2023", "end_date": "2025"}, "24개월"), ({"genre": "뮤지컬"}, "genre"), ({"end_date": "2027-03"}, "오지 않은"), ({"start_date": "2026-05", "end_date": "2026-02"}, "앞입니다")):
        r = await call({"by": "month", **args}, monkeypatch)
        assert r.is_error and word in r.content[0].text
