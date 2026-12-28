"""지방의회 도구 테스트 — 가짜 키와 지어낸 회의록만 쓴다."""

import json
from datetime import date

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import council, ext_tools, server

KEY = "CLIKTESTKEY0123456789"
# 최신순 250건: 하루에 한 건씩, 다섯에 하나는 문화 위원회
DAYS = [date.fromordinal(date(2026, 12, 20).toordinal() - i) for i in range(250)]
ROWS = [{"DOCID": f"CLIKR{i:04d}", "RASMBLY_SESN": "300", "RASMBLY_ID": "031032", "MTG_DE": d.strftime("%Y%m%d"), "RASMBLY_NM": "경기도 화성시의회", "RASMBLY_NUMPR": "10", "MINTS_ODR": "0" if i else "2",
         "MTGNM": "문화체육위원회" if i % 5 == 0 else "본회의"} for i, d in enumerate(DAYS)]
MARKED = """<p>제300회 화성시의회</p><p>○출석위원(2인)</p><p>홍가짜 김가짜</p>
<div><p><span class="bold">○위원장 <a href="#">홍가짜</a></span> 회의를 열겠습니다.</p></div>
<div><p><span class="bold">○<span>김가짜</span> 위원 </span>문화 재단 출연금이 왜 늘었습니까?</p></div>
<div><p><span class="bold">○문화예술과장 박가짜 </span>공연이 늘었습니다.</p><p>자세히 보고드리겠습니다.</p></div>
<div><p><span class="bold">○위원장 홍가짜</span>&nbsp;&nbsp;마치겠습니다.</p></div>"""
BOXED = {
    "인천": '<div class="item lineht" id="1"><a>통합국장 박가짜</a></div><a name="viewLine1"></a><div>예.</div><div class="item lineht" id="2"><a>김가짜 위원</a></div><a name="viewLine2"></a><div>문화재단은요?</div>',
    "전남": '<div class="item lineht" id="1"><a>▶ 문화국장 박 가 짜</a></div><a name="viewLine1"></a><div>예.</div><div class="item lineht" id="2"><a>위원 김 가 짜</a></div><a name="viewLine2"></a><div>문화재단은요?</div>',
    "서초": '<div class="line_name"> <span>문화과장</span> <span>박가짜</span> </div><div class="line">예.</div><div class="line_name"> <span>김가짜</span> <span>위원</span> </div><div class="line">문화재단은요?</div>',
    "울릉": '<dl><dt class="spkr-bld"><span></span>문화과장 박가짜</dt><dd>예.</dd></dl><dl><dt class="spkr-bld">위원 <a>김가짜</a></dt><dd>문화재단은요?</dd></dl>',
    "울주": '<div class="bx is-icon"><strong>문화과장 박가짜</strong> 예.<br></div><div class="bx is-icon"><strong><a>김가짜</a> 위원</strong> 문화재단은요?</div>',
    "부평": '<div class="col speaker bold"> 문화과장 박가짜 </div><div>예.</div><div class="col speaker bold"> 김가짜 위원 </div><div>문화재단은요?</div>',
}


def ok(service, **kw):
    return {"SERVICE": service, "RESULT_CODE": "SUCCESS", "RESULT_MESSAGE": "정상 처리되었습니다.", **kw}


class Site:
    def __init__(self, rows=ROWS, raw=MARKED):
        self.rows, self.raw, self.calls = rows, raw, []

    def __call__(self, request):
        p, service = request.url.params, request.url.path.rsplit("/", 1)[-1].removesuffix(".do")
        assert p["key"] == KEY and p["type"] == "json"
        self.calls.append(dict(p))
        if p["displayType"] == "detail":
            if service == "bill":
                return httpx2.Response(200, json=[ok("bill", RASMBLY_ID="031032", BI_SJ="가짜 조례안", CL_STD_NM="가결", ITNC_DE="20261203", CMIT_RESULT="수정가결", CMIT_PROCESS_DE="20261215", PLNMT_REPORT_DE="19700101", DELETE_DT="19700101000000",
                                                       BI_FILE_NM=["가짜+조례안.hwp"], BI_OUTLINE="")])
            return httpx2.Response(200, json=[ok("minutes", MTR_SJ="조회된 안건이 없습니다.", RASMBLY_SESN="300", RASMBLY_NM="경기도 화성시의회", MTG_DE="20261220", MTGNM="문화체육위원회", MINTS_HTML=self.raw, ORGINL_FILE_URL="")])
        assert int(p["listCount"]) <= 100
        a = int(p["startCount"])
        part = self.rows[a:a + int(p["listCount"])]
        return httpx2.Response(200, json=[ok(service, TOTAL_COUNT=len(self.rows), LIST_COUNT=len(part), LIST=[{"ROW": r} for r in part])])


async def call(tool, args, handler):
    async def no_wait(_):
        return None

    ext_tools.set_ext_client("clik", council.CouncilClient(KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        ext_tools.set_ext_client("clik", None)


@pytest.mark.anyio
async def test_search_dates_and_committee():
    site = Site()
    r = (await call("council_minutes_search", {"keyword": "문화재단", "council": "화성", "rows": 3}, site)).structured_content
    assert r["found"] == 250 and r["council"] == "경기도 화성시의회" and [m["id"] for m in r["minutes"]] == ["CLIKR0000", "CLIKR0001", "CLIKR0002"]
    assert r["minutes"][0]["sitting"] == "제2차" and "sitting" not in r["minutes"][1] and site.calls[0]["rasmblyId"] == "031032" and "page=2" in r["note"]
    assert "국회도서관" in r["attribution"]["reference"] and KEY not in str(r)
    # 날짜로 거르는 항목이 없는 자료에서 기간의 앞뒤가 하루도 어긋나지 않는지
    for a, b in ((0, 0), (3, 9), (95, 105), (0, 249), (240, 249), (130, 130)):
        q = {"council": "화성", "start_date": DAYS[b].isoformat(), "end_date": DAYS[a].isoformat(), "rows": 100}
        r = (await call("council_minutes_search", q, Site())).structured_content
        assert r["found"] == b - a + 1 and r["minutes"][0]["date"] == DAYS[a].isoformat()
        assert len(r["minutes"]) == min(100, b - a + 1)
    r = (await call("council_minutes_search", {"council": "화성", "start_date": "2027-01-01"}, Site())).structured_content
    assert r["found"] == 0 and "없습니다" in r["note"]
    r = (await call("council_minutes_search", {"council": "화성", "end_date": "2020-01-01"}, Site())).structured_content
    assert r["found"] == 0
    r = (await call("council_minutes_search", {"council": "화성", "committee": "문화 체육", "rows": 20, "page": 3}, Site())).structured_content
    assert r["matched"] == 50 and r["complete"] and len(r["minutes"]) == 10 and set(r["meetings_by_name"]) == {"문화체육위원회"}


@pytest.mark.anyio
async def test_search_says_when_not_all_read():
    r = (await call("council_minutes_search", {"keyword": "문화", "committee": "문화"}, Site(ROWS * 5))).structured_content
    assert r["complete"] is False and any("전체 수가 아닙니다" in c for c in r["cautions"])


@pytest.mark.anyio
async def test_bad_inputs_and_errors():
    for bad in ({}, {"council": "중구"}, {"council": "없는곳"}, {"council": "화성", "agenda_only": True}, {"council": "화성", "start_date": "2026-12-02", "end_date": "2026-12-01"}):
        assert (await call("council_minutes_search", bad, Site())).is_error
    assert (await call("council_minutes_read", {"minutes_id": "../x"}, Site())).is_error and (await call("council_bill_search", {}, Site())).is_error
    err = lambda q: httpx2.Response(200, json={"SERVICE": "minutes", "RESULT_CODE": "ERROR06", "RESULT_MESSAGE": f"잘못된 값 {KEY}"})  # noqa: E731
    r = await call("council_minutes_search", {"keyword": "x"}, err)
    assert r.is_error and "잘못된 값" in r.content[0].text and KEY not in r.content[0].text
    r = await call("council_minutes_search", {"keyword": "x"}, lambda q: httpx2.Response(200, text="<html>점검 중</html>"))
    assert r.is_error and "읽을 수 없습니다" in r.content[0].text


@pytest.mark.anyio
async def test_read():
    r = (await call("council_minutes_read", {"minutes_id": "CLIKR0000", "keyword": "문화재단"}, Site())).structured_content
    assert r["speeches_total"] == 4 and r["matched"] == 1 and r["hits_by_speaker"] == {"김가짜 위원": 1} and "agenda" not in r
    assert [(s["speaker"], s.get("hit")) for s in r["speeches"]] == [("홍가짜 위원장", None), ("김가짜 위원", True), ("문화예술과장", None)]
    assert "박가짜" not in str(r)  # 공무원은 직책만
    r = (await call("council_minutes_read", {"minutes_id": "CLIKR0000", "rows": 3}, Site())).structured_content
    assert r["matched"] == 4 and len(r["speeches"]) == 3 and r["speeches"][2]["text"] == "공연이 늘었습니다.\n자세히 보고드리겠습니다." and "page=2" in r["note"]
    r = (await call("council_minutes_read", {"minutes_id": "CLIKR0000", "speaker": "문화예술과장", "context": 0}, Site())).structured_content
    assert [s["speaker"] for s in r["speeches"]] == ["문화예술과장"]
    r = (await call("council_minutes_read", {"minutes_id": "CLIKR0000", "keyword": "없는말"}, Site())).structured_content
    assert r["matched"] == 0 and "찾지 못했" in r["note"]
    r = (await call("council_minutes_read", {"minutes_id": "CLIKR0000", "keyword": "재단"}, Site(raw="<p>문화재단 이야기</p><p>끝</p>"))).structured_content
    assert "speaker" not in r["speeches"][0] and any("짐작해서" in c for c in r["cautions"])
    assert (await call("council_minutes_read", {"minutes_id": "CLIKR0000"}, Site(raw=""))).is_error


@pytest.mark.parametrize("shape", BOXED)
def test_shapes(shape):
    s = council.speeches(BOXED[shape])
    assert len(s) == 2 and s[0]["member"] is False and "박" not in s[0]["speaker"] and s[0]["text"] == "예."
    assert s[1]["speaker"] == "김가짜 위원" and s[1]["member"] and s[1]["text"] == "문화재단은요?"


def test_speaker_names():
    f = lambda x: (council.speaker(x) or {}).get("speaker")  # noqa: E731
    assert f("○ 홍가짜(마선거구) 의원") == "홍가짜 의원" and f("예산결산특별위원회위원장 홍가짜") == "홍가짜 위원장" and f("○위원장직무대리 홍가짜") == "홍가짜 위원장직무대리"
    for staff, role in (("수석전문위원 홍가짜", "수석전문위원"), ("팀장 홍가짜(방청석에서)", "팀장"), ("문화과장 홍가짜입니다.", "문화과장"), ("○문화재단 대표이사 후보자 홍가짜", "문화재단 대표이사 후보자"), ("홍가짜", "직책이 적히지 않은 발언자")):
        assert f(staff) == role and council.speaker(staff)["member"] is False
    assert f("○출석위원(9인)") is None and f("일 시 : 2026년") is None


def test_plain_text_marks():
    s = council.speeches("○위원장 홍가짜  시작합니다.<br>○문화과장 박가짜  네.<br>더 말씀드리면<br>")
    assert [(x["speaker"], x["text"]) for x in s] == [("홍가짜 위원장", "시작합니다."), ("문화과장", "네.\n더 말씀드리면")]


@pytest.mark.anyio
async def test_bills():
    rows = [{"DOCID": "CLIKC1", "RASMBLY_ID": "031032", "BI_KND_NM": "조례안", "CL_STD_NM": "가결", "ITNC_DE": "20261203", "BI_SJ": "가짜 조례안", "BI_NO": "", "PROPSR": "홍가짜 의원"}]
    site = Site(rows)
    r = (await call("council_bill_search", {"keyword": "조례", "start_date": "2026-12-01", "end_date": "2026-12-31"}, site)).structured_content
    assert r["bills"] == [{"id": "CLIKC1", "proposed": "2026-12-03", "council": "경기도 화성시의회", "name": "가짜 조례안", "kind": "조례안", "status": "가결", "proposer": "홍가짜 의원"}]
    assert site.calls[0]["searchType"] == "ALL" and site.calls[0]["itncStartDt"] == "20261201" and site.calls[0]["itncEndDt"] == "20261231"
    r = (await call("council_bill_search", {"bill_id": "CLIKC1"}, site)).structured_content
    assert r["bill"]["committee"] == {"decided": "2026-12-15", "result": "수정가결"} and "plenary" not in r["bill"] and "withdrawn" not in r["bill"] and r["bill"]["files"] == ["가짜 조례안.hwp"]


def test_council_names():
    one = lambda x: [i for i, _ in council.find_councils(x)]  # noqa: E731
    assert one("서울") == ["002001"] and one("전남광주") == ["065001"] and one("화성시의회") == ["031032"] and one("전라남도의회") == ["061001"] and len(one("중구")) > 3 and one("없는곳") == []
    assert len(council.councils()) == 245 and json.dumps(council.councils())


def test_label_with_words_and_scripts():
    s = council.speeches('<p><b>○관광국장 홍가짜: 아닙니다.</b></p><p><b>○김가짜 위원</b> 네.</p>')
    assert [(x["speaker"], x["text"]) for x in s] == [("관광국장", "아닙니다."), ("김가짜 위원", "네.")]
    assert council.plain("<script>let a = 1;</script><p>회의록</p>") == "회의록"
