"""국고보조금 도구 테스트 — 가짜 키와 지어낸 값만 쓴다."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, server, subsidy

KEY = "SUBSIDYTESTKEY0123456789"


def item(name, amount, ministry="문화체육관광부", section="관광"):
    return {"BSNSYEAR": "2025", "JRSD_NM": ministry, "REALM_NM": "문화및관광", "SECT_NM": section, "DTLBZ_NM": name, "DTBZ_NM": "가짜 세부", "EXTI_NM": "민간경상보조", "BGAMT": str(amount), "STDR_DE": "20261214"}


ITEMS = [r for r in (item("국회 지원", 100000, "국회"), item("가짜 축제 A &amp; B", 300000)) for _ in range(12)] + [item("바뀐 축제", 1200000)] * 6
MINISTRY = [{"BSNSYEAR": "2025", "JRSD_NM": "문화체육관광부", "SECT_NM": s, "BGAMT": str(a * 12)} for s, a in (("관광", 900000), ("체육", 100000))]


class Fake:
    """실제 서버처럼 한 번에 1,000줄(여기서는 5줄)까지만 주고, 부처 이름이 같을 때만 거른다."""

    def __init__(self):
        self.calls = []

    def __call__(self, request):
        p, op = request.url.params, request.url.path.rsplit("/", 1)[1]
        self.calls.append(op)
        rows = {subsidy.BY_ITEM: ITEMS, subsidy.BY_MINISTRY: MINISTRY, "T_OPD_PBNS": [{"PBLANC_NM": "가짜 공모", "REALM_NM": "보건", "CHARGER_NM": "가나다", "CHARGER_EMAIL": "x@example.com", "BSNS_SMRY": "가" * 900}]}.get(op, [])
        rows = [r for r in rows if p.get("jrsd_nm") in (None, r.get("JRSD_NM")) and (op == "T_OPD_PBNS" or p.get("bsnsyear") == "2025")]
        n, i = min(int(p["numOfRows"]), 5), int(p["pageNo"])
        part = rows[(i - 1) * n: i * n]
        return httpx2.Response(200, json={"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE"}, "body": {"pageNo": i, "totalCount": len(rows), "items": {"item": part} if part else "", "numOfRows": n}}})


async def call(tool, args, handler=None):
    async def no_wait(_):
        return None

    ext_tools.set_ext_client("subsidy", subsidy.SubsidyClient(KEY, transport=httpx2.MockTransport(handler or Fake()), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client("subsidy", None)


@pytest.mark.anyio
async def test_budget_divides_repeats():
    r = (await call("subsidy_budget", {"by": "section", "start_year": 2025})).structured_content
    assert r["repeats"] == {"2025": 12} and r["total"] == 10 and r["rows"] == [{"section": "관광", "budget": 9}, {"section": "체육", "budget": 1}]
    r = (await call("subsidy_budget", {"start_year": 2024, "end_year": 2025})).structured_content
    assert [x["year"] for x in r["rows"]] == [2025] and "2024" in r["note"]
    assert (await call("subsidy_budget", {"start_year": 2001})).is_error and (await call("subsidy_budget", {"by": "x"})).is_error


@pytest.mark.anyio
async def test_projects_reads_every_page_and_flags_changes():
    r = (await call("subsidy_projects", {"year": 2025, "keyword": "축제"})).structured_content
    assert [(p["name"], p["budget"]) for p in r["projects"]] == [("바뀐 축제", 6), ("가짜 축제 A & B", 3)]
    assert r["matched_budget"] == 9 and "6번만" in r["projects"][0]["changed_in_year"] and any("어림값" in c for c in r["cautions"]) and not any("줄만 읽었습니다" in c for c in r["cautions"])
    r = (await call("subsidy_projects", {"year": 2025, "ministry": "없는부"})).structured_content
    assert r["matched"] == 0 and "정확히" in r["note"]


@pytest.mark.anyio
async def test_data():
    r = (await call("subsidy_data", {})).structured_content
    assert len(r["datasets"]) == 7
    r = (await call("subsidy_data", {"dataset": "공모사업", "year": 2025, "params": {"realm_nm": "문화및관광"}})).structured_content
    assert "CHARGER_NM" not in r["rows"][0] and "CHARGER_EMAIL" not in r["rows"][0] and len(r["rows"][0]["BSNS_SMRY"]) == 501 and "realm_nm" in r["cautions"][0]
    for a, w in (({"dataset": "비목별보조금예산현황", "year": 2025}, "부풀려"), ({"dataset": "공모사업"}, "year"), ({"dataset": "공모사업", "year": 2025, "params": {"x": 1}}, "없는 조건"), ({"dataset": "없음", "year": 2025}, "쓸 수 있는 자료")):
        r = await call("subsidy_data", a)
        assert r.is_error and w in r.content[0].text


@pytest.mark.anyio
@pytest.mark.parametrize("resp", [
    httpx2.Response(200, json={"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnReasonCode": "30"}}}),
    httpx2.Response(403, text="<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE_ACCESS_DENIED_ERROR</errMsg><returnReasonCode>20</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"),
])
async def test_not_applied(resp):
    r = await call("subsidy_budget", {"start_year": 2025}, lambda q: resp)
    assert r.is_error and "국고보조금 정보" in r.content[0].text and "출입국" not in r.content[0].text and KEY not in r.content[0].text
