"""관세청 수출입 도구 테스트 — 명세의 항목 이름으로 만든 가짜 값으로 검사한다."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import customs, ext_tools, server

FAKE_KEY = "CUSTOMSTESTKEY0123456789"
make = {}


def item(year, hs, exp, imp, name="가짜품목"):
    return (f"<item><year>{year}</year><statCd>US</statCd><statCdCntnKor1>미국</statCdCntnKor1><hsCd>{hs}</hsCd><statKor>{name}</statKor>"
            f"<expDlr>{exp}</expDlr><impDlr>{imp}</impDlr><balPayments>{exp - imp}</balPayments><expWgt>1</expWgt><impWgt>2</impWgt></item>")


def ok(*items):
    return 200, f"<response><header><resultCode>00</resultCode></header><body><items>{''.join(items)}</items></body></response>"


DENIED = (403, "<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</errMsg>"
               "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")


@pytest.fixture
def use():
    def _use(reply):
        seen = []

        def handle(request):
            seen.append(request.url)
            return httpx2.Response(reply[0], text=reply[1])

        # 연결이 끝나면 서버가 클라이언트를 닫으므로 부를 때마다 새로 끼운다
        make["client"] = lambda: customs.CustomsClient(FAKE_KEY, transport=httpx2.MockTransport(handle))
        return seen

    yield _use
    ext_tools.set_ext_client("customs", None)


async def call(args):
    ext_tools.set_ext_client("customs", make["client"]())
    async with Client(server.mcp) as c:
        return await c.call_tool("trade_by_country", args)


@pytest.mark.anyio
async def test_totals_do_not_double_count(use):
    seen = use(ok(item("총계", "-", 999, 999), item("2026.01", "9701", 30, 3), item("2026.01", "9701210000", 10, 1),
                  item("2026.01", "9701220000", 20, 2), item("2026.02", "9701210000", 5, 0)))
    d = (await call({"hs_code": "97.01", "country": "미국", "start_month": "2026-01", "end_month": "2026-03"})).structured_content
    p = seen[0].params
    assert seen[0].path == "/1220000/nitemtrade/getNitemtradeList"
    assert (p["strtYymm"], p["endYymm"], p["cntyCd"], p["hsSgn"]) == ("202601", "202603", "US", "9701")
    assert d["total"]["export_usd"] == 35 and d["total"]["import_usd"] == 3
    assert [m["export_usd"] for m in d["months"]] == [30, 5]
    assert [i["hs_code"] for i in d["items"]] == ["9701220000", "9701210000"]
    assert "2026-03" in d["note"] and "합계 줄" in d["note"] and "물품" in d["cautions"][0]
    assert "관세청" in d["attribution"]["reference"] and FAKE_KEY not in str(d)


@pytest.mark.anyio
async def test_not_applied_message(use):
    use(DENIED)
    r = await call({"hs_code": "97", "country": "US"})
    assert r.is_error and "활용신청" in r.content[0].text and "관세청" in r.content[0].text and FAKE_KEY not in r.content[0].text


@pytest.mark.anyio
async def test_bad_input_and_empty(use):
    use(ok())
    for bad in ({"hs_code": "970", "country": "US"}, {"hs_code": "97", "country": "없는나라"},
                {"hs_code": "97", "country": "US", "start_month": "2025-01", "end_month": "2026-01"}):
        assert (await call(bad)).is_error
    d = (await call({"hs_code": "97", "country": "uk"})).structured_content
    assert d["total"] is None and d["conditions"]["country_code"] == "GB" and "0으로 단정하지" in d["note"] and "쓰이지 않는 HS코드" in d["note"]
