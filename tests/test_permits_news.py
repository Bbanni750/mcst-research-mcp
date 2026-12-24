"""인허가·정책뉴스 도구 테스트 — 명세와 실제 응답 모양으로 만든 가짜 값으로 검사한다."""

import json

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, permits, policynews, server

KEY = "PERMITTESTKEY0123456789"
DENIED = {"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnAuthMsg": "등록되지 않은 서비스키", "returnReasonCode": "30"}}}


def body(rows, total=None):
    return {"response": {"header": {"resultCode": "0", "resultMsg": "정상"}, "body": {"totalCount": len(rows) if total is None else total, "items": {"item": rows}}}}


class Fake:
    """시도·상태·인허가일 조건을 실제로 거르는 작은 자료"""

    def __init__(self, rows):
        self.rows, self.seen = rows, []

    def __call__(self, request):
        p = request.url.params
        self.seen.append(request.url)
        rows = self.rows
        code = p.get("cond[OPN_ATMY_GRP_CD::EQ]")
        if request.url.path.endswith("info_v2") and not code:
            rows = []
        if code:
            rows = [r for r in rows if r["_r"] + "_ALL" == code]
        if s := p.get("cond[SALS_STTS_CD::EQ]"):
            rows = [r for r in rows if r["SALS_STTS_CD"] == s]
        d = lambda r: r["LCPMT_YMD"].replace("-", "")  # noqa: E731
        if v := p.get("cond[LCPMT_YMD::GTE]"):
            rows = [r for r in rows if d(r) >= v]
        if v := p.get("cond[LCPMT_YMD::LT]"):
            rows = [r for r in rows if d(r) < v]
        n, pg = int(p["numOfRows"]), int(p["pageNo"])
        return httpx2.Response(200, json=body(rows[(pg - 1) * n: pg * n], len(rows)))


def row(region="6110000", status="01", licensed="2025-03-01", closed="", **k):
    return {"_r": region, "BPLC_NM": "가짜극장", "SALS_STTS_CD": status, "SALS_STTS_NM": permits.STATUS.get(status, ""), "LCPMT_YMD": licensed, "CLSBIZ_YMD": closed,
            "ROAD_NM_ADDR": "", "LOTNO_ADDR": "서울특별시 종로구 **", "TELNO": "02-000-0000", **k}


async def call(tool, args, name, cls, handler):
    async def no_wait(_):
        return None

    ext_tools.set_ext_client(name, cls(KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client(name, None)


def permit(tool, args, handler):
    return call(tool, args, "permits", permits.PermitClient, handler)


def test_catalog_and_names():
    assert len(permits.types()) == 195 and len({t["slug"] for t in permits.types()}) == 195
    assert permits.resolve_type("PC방")["name"] == "인터넷컴퓨터게임시설제공업" and permits.resolve_type("노래연습장")["name"] == "노래연습장업"
    assert permits.resolve_region("전라남도") == permits.resolve_region("광주") == "전남광주" and permits.resolve_region("경기도") == "경기" and permits.resolve_region("") is None
    assert all((t["op"] == "info") == (not t["slug"][-3:-1] == "_v") for t in permits.types())
    with pytest.raises(ValueError, match="여러 개"):
        permits.resolve_type("영화")


@pytest.mark.anyio
async def test_status_and_region_counts():
    f = Fake([row(), row("6410000"), row("6130000", "03", closed="2024-05-01"), row(status="99")])
    d = (await permit("permit_stats", {"business_type": "공연장"}, f)).structured_content
    assert d["total"] == 4 and {r["status"]: r["count"] for r in d["rows"]}["영업/정상"] == 2 and "1건 다릅니다" in d["note"]
    d = (await permit("permit_stats", {"business_type": "공연장", "by": "region"}, f)).structured_content
    assert d["status"] == "영업/정상" and {r["region"]: r["count"] for r in d["rows"] if r["count"]} == {"서울": 1, "경기": 1} and any("전남광주" in c for c in d["cautions"])
    assert KEY not in json.dumps(d, ensure_ascii=False) and "행정안전부" in d["attribution"]["reference"]


@pytest.mark.anyio
async def test_large_type_sums_regions_instead_of_zero():
    f = Fake([row(), row("6260000"), row("6260000")])
    d = (await permit("permit_stats", {"business_type": "휴게음식점", "by": "licensed_year", "start_year": 2025, "end_year": 2025}, f)).structured_content
    assert d["total"] == 3 and len(f.seen) == 16
    r = await permit("permit_search", {"business_type": "휴게음식점"}, f)
    assert r.is_error and "region" in r.content[0].text


@pytest.mark.anyio
async def test_closed_year_reads_every_page():
    f = Fake([row(status="03", closed="2023-01-02")] * 150 + [row(status="03", closed="2024-01-02")] * 60 + [row(status="03")] * 2 + [row()])
    d = (await permit("permit_stats", {"business_type": "공연장", "by": "closed_year", "start_year": 2023, "end_year": 2024}, f)).structured_content
    assert [r["count"] for r in d["rows"]] == [150, 60] and "비어 있는 2건" in d["note"]


@pytest.mark.anyio
async def test_search_hides_phone_and_uses_inclusive_end():
    f = Fake([row(licensed="2025-03-31"), row(licensed="2025-04-01")])
    d = (await permit("permit_search", {"business_type": "공연장", "licensed_from": "2025-03-01", "licensed_to": "2025-03-31"}, f)).structured_content
    assert d["matched"] == 1 and d["items"][0]["address"].startswith("서울") and "02-000" not in str(d)


@pytest.mark.anyio
async def test_not_applied_points_to_that_type():
    deny = lambda r: httpx2.Response(403, json=DENIED)  # noqa: E731
    r = await permit("permit_stats", {"business_type": "당구장업"}, deny)
    t = permits.resolve_type("당구장업")
    assert r.is_error and permits.apply_url(t) in r.content[0].text and KEY not in r.content[0].text
    d = (await permit("permit_types", {"keyword": "당구장", "check": True}, deny)).structured_content
    assert d["types"][0]["usable"] is False and d["usable_count"] == 0


def news(i, title, minister, when="12/23/2026 18:18:00"):
    return (f"<NewsItem><NewsItemId>{i}</NewsItemId><ApproveDate>{when}</ApproveDate><Title><![CDATA[{title}]]></Title><SubTitle1><![CDATA[부제<br>둘]]></SubTitle1>"
            f"<DataContents><![CDATA[<p>본문&nbsp;관광</p><table><tr><td>표</td></tr></table>]]></DataContents><MinisterCode>{minister}</MinisterCode>"
            f"<OriginalUrl><![CDATA[https://www.korea.kr/news/policyNewsView.do?newsId={i}&call_from=openData]]></OriginalUrl><KoglType>1</KoglType></NewsItem>")


@pytest.mark.anyio
async def test_policy_news_splits_three_days_and_filters():
    seen = []

    def handle(request):
        p = request.url.params
        seen.append((p["startDate"], p["endDate"]))
        return httpx2.Response(200, text="<response><header><resultCode>0</resultCode><resultMsg>NORMAL_SERVICE</resultMsg></header><body>"
                               + news(1, "지역 관광", "문화체육관광부") + news(2, "세금", "국세청") + "</body></response>")

    d = (await call("policy_news", {"start_date": "2026-12-01", "end_date": "2026-12-07", "ministry": "문화", "keyword": "관광 지역"},
                    "policynews", policynews.PolicyNewsClient, handle)).structured_content
    assert seen == [("20261201", "20261203"), ("20261204", "20261206"), ("20261207", "20261207")]
    assert d["searched"] == 2 and d["matched"] == 1
    n = d["items"][0]
    assert n["approved"] == "2026-12-23 18:18" and n["link"].endswith("newsId=1") and n["excerpt"] == "본문 관광" and "정책브리핑" in d["source"]["citation"]


@pytest.mark.anyio
async def test_policy_news_error_is_not_empty_result():
    bad = lambda r: httpx2.Response(200, text="<response><header><resultCode>0</resultCode><resultMsg>THREE_DAYS_OVER_ERROR</resultMsg></header><body/></response>")  # noqa: E731
    r = await call("policy_news", {}, "policynews", policynews.PolicyNewsClient, bad)
    assert r.is_error and "THREE_DAYS" in r.content[0].text
