"""국회 회의록 도구 테스트 — 응답 구조만 흉내 낸 가짜 회의로 검사한다."""

import json

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import ext_tools, minutes_tools, server
from mcst_stat_mcp.assembly import AssemblyClient

FAKE_KEY = "ASSEMBLYTESTKEY0123456789"
make = {}


def agenda(no, name, day="2026-12-02", **over):
    return {"CONFER_NUM": no, "TITLE": f"제22대 가짜위원회 {no}", "CLASS_NAME": "상임위원회", "DAE_NUM": 22,
            "COMM_NAME": "문화체육관광위원회", "CONF_DATE": day, "SUB_NAME": name, "VOD_LINK_URL": None,
            "CONF_LINK_URL": f"https://example.test/s{no}", "PDF_LINK_URL": f"https://example.test/{no}.pdf", **over}


def special(no, committee, day, dgr="제2차"):
    return {"CONF_ID": f"N{no}", "ERACO": "제22대", "SESS": "제400회", "DGR": dgr, "CONF_DT": day, "CONF_KND": "회의록",
            "CMIT_CD": "AN", "CMIT_NM": committee, "DOWN_URL": f"https://example.test/{no}.pdf"}


@pytest.fixture
def use():
    def _use(service, rows, total=None):
        seen = []

        def handle(request):
            seen.append(request.url.params)
            assert request.url.path.endswith("/" + service)
            if not rows:
                return httpx2.Response(200, text=json.dumps({"RESULT": {"CODE": "INFO-200", "MESSAGE": "없음"}}))
            head = [{"list_total_count": total or len(rows)}, {"RESULT": {"CODE": "INFO-000", "MESSAGE": "정상"}}]
            return httpx2.Response(200, text=json.dumps({service: [{"head": head}, {"row": rows}]}, ensure_ascii=False))

        async def nosleep(_s):
            return None

        # 연결이 끝나면 서버가 클라이언트를 닫으므로 부를 때마다 새로 끼운다
        make["client"] = lambda: AssemblyClient(FAKE_KEY, transport=httpx2.MockTransport(handle), sleep=nosleep)
        return seen

    yield _use
    ext_tools.set_ext_client("assembly", None)


async def call(name, args):
    ext_tools.set_ext_client("assembly", make["client"]())
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args)


@pytest.mark.anyio
async def test_agendas_grouped_into_meetings(use):
    seen = use(minutes_tools.COMMITTEE, [agenda(7, "10. 나"), agenda(7, "2. 가`#`(의안번호 1)`#`"), agenda(7, "10. 나"),
                                         agenda(8, "1. 다", "2026-12-05")])
    d = (await call("minutes_search", {"committee": "문화체육관광", "date": "202612"})).structured_content
    assert seen[0]["DAE_NUM"] == "22" and seen[0]["CONF_DATE"] == "2026-12" and seen[0]["COMM_NAME"] == "문화체육관광"
    assert d["matched_meetings"] == 2 and [m["date"] for m in d["meetings"]] == ["2026-12-05", "2026-12-02"]
    assert d["meetings"][1]["agendas"] == ["2. 가(의안번호 1)", "10. 나"] and d["meetings"][1]["agenda_count"] == 2
    assert "발언 내용은 이 자료에 없습니다" in d["note"] and "제22대" in d["attribution"]["reference"]
    assert FAKE_KEY not in json.dumps(d, ensure_ascii=False)


@pytest.mark.anyio
async def test_date_term_and_required(use):
    seen = use(minutes_tools.COMMITTEE, [agenda(1, "1. 가")])
    await call("minutes_search", {"agenda": "관광"})
    assert seen[-1]["CONF_DATE"] == "-"
    await call("minutes_search", {"agenda": "관광", "date": "2021"})
    assert seen[-1]["DAE_NUM"] == "21"
    r = await call("minutes_search", {"agenda": "관광", "date": "2024"})
    assert r.is_error and "제21대와 제22대" in r.content[0].text
    assert (await call("minutes_search", {})).is_error
    assert (await call("minutes_search", {"date": "2026-13"})).is_error


@pytest.mark.anyio
async def test_truncated_is_said(use):
    seen = use(minutes_tools.COMMITTEE, [agenda(1, "1. 가")], total=9000)
    d = (await call("minutes_search", {"committee": "문화"})).structured_content
    assert len(seen) == minutes_tools.MAX_PAGES and "전체 회의 수가 아닙니다" in d["note"]


@pytest.mark.anyio
async def test_hearing_audit_filters_by_name_not_code(use):
    seen = use("VCONFAPIGCONFLIST", [special(1, "환경노동위원회", "2026-10-14"), special(2, "문화체육관광위원회", "2026-10-14", "제999차"),
                                     special(3, "문화체육관광위원회", "2025-10-14")])
    d = (await call("minutes_hearing_audit", {"kind": "국감", "committee": "문화체육관광", "date": "2026"})).structured_content
    assert seen[0]["ERACO"] == "제22대" and "CMIT_CD" not in seen[0]
    assert [m["minutes_pdf"] for m in d["meetings"]] == ["https://example.test/2.pdf"] and "meeting_no" not in d["meetings"][0]
    assert (await call("minutes_hearing_audit", {"kind": "본회의"})).is_error


@pytest.mark.anyio
async def test_empty(use):
    use("VCONFPHCONFLIST", [])
    d = (await call("minutes_hearing_audit", {"kind": "공청회"})).structured_content
    assert d["matched_meetings"] == 0 and "조건에 맞는 회의가 없습니다" in d["note"]
