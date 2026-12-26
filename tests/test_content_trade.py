"""콘텐츠 분야 무역 도구 테스트. 가짜 키와 지어낸 값만 쓴다."""

import logging

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import content_codes, customs, ecos, ext_tools, server

KEY = "CONTENTTESTKEY0123456789"


async def call(tool, args, handler=None, name="customs", cls=customs.CustomsClient, page=None):
    async def no_wait(_):
        return None

    if handler:
        c = cls(KEY, transport=httpx2.MockTransport(handler), sleep=no_wait)
        if page:
            c.PAGE = page
        ext_tools.set_ext_client(name, c)
    try:
        async with Client(server.mcp) as client:
            return await client.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client(name, None)


def test_book_is_complete():
    cats = content_codes.book()["categories"]
    assert {c["name"]: len(c["codes"]) for c in cats} == {"음반물": 3, "콘서트 응원도구": 1, "포토카드": 2, "영상물": 25, "서적": 7, "잡지 및 정기간행물": 7, "게임용품": 9}
    codes = [k["hs"] for c in cats for k in c["codes"]]
    assert len(set(codes)) == 54 and all(len(h) == 10 and h.isdigit() for h in codes)
    assert content_codes.prefixes(cats[:1], 2024, 2024) == ["852349"] and "852340" in content_codes.prefixes(cats[:1], 2011, 2011)


@pytest.mark.anyio
async def test_codes_lookup():
    r = (await call("content_trade_codes", {"category": "앨범"})).structured_content
    assert [k["period"] for k in r["categories"][0]["codes"]] == ["2022년부터", "2012~2022년", "2012년까지"] and "부록" in r["source"]["citation"]
    assert (await call("content_trade_codes", {"category": "영상물", "current_only": True})).structured_content["count"] == 3
    r = (await call("content_trade_codes", {"keyword": "4902"})).structured_content
    assert r["count"] == 7 and [c["category"] for c in r["categories"]] == ["잡지 및 정기간행물"]
    assert (await call("content_trade_codes", {"category": "없는것"})).is_error
    assert "note" in (await call("content_trade_codes", {"keyword": "우주선"})).structured_content


def trade_xml(rows, total=None):
    t = total or (sum(r[3] for r in rows), sum(r[4] for r in rows))
    one = lambda y, cc, nm, h, e, i: f"<item><balPayments>{e - i}</balPayments><expDlr>{e}</expDlr><expWgt>1</expWgt><hsCd>{h}</hsCd><impDlr>{i}</impDlr><impWgt>1</impWgt><statCd>{cc}</statCd><statCdCntnKor1>{nm}</statCdCntnKor1><statKor>품목</statKor><year>{y}</year></item>"  # noqa: E731
    body = one("총계", "-", "-", "-", *t) + "".join(one(y, nm[:1], nm, h, e, i) for y, nm, h, e, i in rows)
    return httpx2.Response(200, text=f'<?xml version="1.0" encoding="UTF-8"?><response><header><resultCode>00</resultCode><resultMsg>OK</resultMsg></header><body><items>{body}</items></body></response>')


ROWS = [("2026.01", "미국", "8523491040", 500, 20), ("2026.02", "일본", "8523491040", 300, 100), ("2026.01", "미국", "8523499099", 9999, 9999)]


@pytest.mark.anyio
async def test_goods_world_total_keeps_only_book_codes():
    seen = []

    def handler(q):
        seen.append(dict(q.url.params))
        return trade_xml(ROWS)

    r = (await call("content_goods_trade", {"category": "음반물", "start_month": "2026-01", "end_month": "2026-03"}, handler)).structured_content
    assert r["total"] == {"export_usd": 800, "import_usd": 120, "balance_usd": 680} and [s["hsSgn"] for s in seen] == ["852349"] and "cntyCd" not in seen[0]
    assert [c["country"] for c in r["top_export_countries"]] == ["미국", "일본"] and r["top_import_countries"][0]["country"] == "일본"
    assert [m["month"] for m in r["months"]] == ["2026-01", "2026-02"] and "2026-03" in r["note"] and any("콘텐츠산업 수출액" in c for c in r["cautions"])


@pytest.mark.anyio
async def test_goods_country_and_cut_data():
    seen = []

    def handler(q):
        seen.append(dict(q.url.params))
        return trade_xml([])

    r = (await call("content_goods_trade", {"country": "미국", "start_month": "2026-01"}, handler)).structured_content
    assert all(s["cntyCd"] == "US" for s in seen) and len(seen) == 16 and r["total"] is None and "top_export_countries" not in r
    r = await call("content_goods_trade", {"category": "음반물", "start_month": "2026-01"}, lambda q: trade_xml(ROWS, (10, 10)))
    assert r.is_error and "끝까지" in r.content[0].text


def ecos_rows(q, rows):
    p = q.url.path.split("/")
    a, z = int(p[6]), int(p[7])
    return httpx2.Response(200, json={"StatisticSearch": {"list_total_count": len(rows), "row": rows[a - 1: z]}})


def erow(code, name, t, v):
    return {"STAT_CODE": "T", "ITEM_CODE1": "AA0200", "ITEM_NAME1": "수출", "ITEM_CODE2": code, "ITEM_NAME2": name, "UNIT_NAME": "백만달러", "TIME": t, "DATA_VALUE": v}


SVC = [erow("ISF0000", "합계", "2026S1", "99"), erow("ISF0100", "콘텐츠산업", "2026S1", "30.5"), erow("ISF0105", "게임산업", "2026S1", "20"), erow("ISF0105", "게임산업", "2025S2", ""), erow("ISF0201", "농업", "2026S1", "1")]


@pytest.mark.anyio
async def test_service_exports_only_and_paging(caplog):
    caplog.set_level(logging.DEBUG)
    paths = []

    def handler(q):
        paths.append(q.url.path)
        return ecos_rows(q, SVC)

    kw = dict(name="ecos", cls=ecos.EcosClient, page=2)
    r = (await call("content_service_trade", {"start": "2025 하반기", "end": "2026 상반기"}, handler, **kw)).structured_content
    assert [s["item"] for s in r["series"]] == ["콘텐츠산업", "게임산업"] and r["series"][1]["values"] == {"2025S2": None, "2026S1": 20}
    assert len(paths) == 3 and "/304Y106/S/2025S2/2026S1/AA0200" in paths[0] and KEY in paths[0] and KEY not in caplog.text and "ECOS" in r["source"]["citation"]
    r = await call("content_service_trade", {"flow": "수지"}, handler, **kw)
    assert r.is_error and "수출만" in r.content[0].text


@pytest.mark.anyio
async def test_service_errors_hide_key():
    kw = dict(name="ecos", cls=ecos.EcosClient)
    for resp, text in ((httpx2.Response(200, json={"RESULT": {"CODE": "INFO-100", "MESSAGE": "bad " + KEY}}), "유효하지"), (httpx2.Response(500, text=KEY), "500"), (httpx2.Response(200, text="<html>" + KEY), "읽을 수")):
        r = await call("content_service_trade", {}, lambda q, x=resp: x, **kw)
        assert r.is_error and text in r.content[0].text and KEY not in r.content[0].text
    r = (await call("content_service_trade", {"kind": "저작권", "cycle": "분기"}, lambda q: httpx2.Response(200, json={"RESULT": {"CODE": "INFO-200", "MESSAGE": "없음"}}), **kw)).structured_content
    assert r["series"] == [] and "9월" in r["note"]
    for bad in ({"cycle": "분기", "start": "2025 상반기"}, {"start": "2009"}, {"kind": "없음"}, {"start": "2026", "end": "2024"}, {"items": ["우주"]}):
        assert (await call("content_service_trade", bad, lambda q: ecos_rows(q, SVC), **kw)).is_error


@pytest.mark.anyio
async def test_missing_key_guides(monkeypatch, tmp_path):
    monkeypatch.setattr(ext_tools, "external_key", lambda n: (_ for _ in ()).throw(ext_tools.ConfigError("ECOS_API_KEY가 설정되어 있지 않습니다.")))
    r = await call("content_service_trade", {})
    assert r.is_error and "ECOS_API_KEY" in r.content[0].text
