"""도구 ③ search_stat_tables 와 search.py 테스트 (가짜 트리, 인터넷 없음)."""

import pytest
from mcp import Client

from mcst_stat_mcp import server
from mcst_stat_mcp.client import ERROR_MESSAGES, McstApiError
from mcst_stat_mcp.search import (
    collect_tables,
    is_old_class,
    match_tables,
    normalize_text,
    split_keywords,
)
from mcst_stat_mcp.tree import TreeIndex


def cls(id, name, seq):
    return {"statsClsfNo": id, "statsClsfNm": name, "lwrClsfEn": "Y", "sortSeq": str(seq)}


def tbl(id, name, seq):
    return {"statsClsfNo": id, "statsClsfNm": name, "lwrClsfEn": None, "sortSeq": str(seq)}


TREE = {
    "CATS": [cls("STBL-1014250", "문화", 2), cls("STBL-1014253", "관광", 5)],
    "STBL-1014250": [cls("STBL-1014264", "국민여가활동조사", 1), cls("STBL-1014259", "국민문화예술활동조사", 2)],
    "STBL-1014253": [cls("STBL-1014282", "국민여행조사", 1)],
    "STBL-1014264": [
        cls("STBL-1019931", "국민여가생활 실태", 1),
        cls("STBL-1012586", "여가인식 실태", 2),
        cls("STBL-1027879", "2010년 이전 통계표", 4),
    ],
    "STBL-1019931": [
        tbl("STBL-1028353", "지난 1년 동안 한번이상 참여한 여가활동 유형(복수응답)-문화예술관람활동", 1),
        tbl("STBL-1026934", "지난 1년 동안 평일 하루 평균 여가시간", 28),
        tbl("STBL-1026935", "지난 1년 동안 휴일 하루 평균 여가시간", 29),
        tbl("STBL-1026938", "지난 1년 동안 평일 여가시간에 대한 평가", 30),
    ],
    "STBL-1012586": [tbl("STBL-1012600", "여가시간 충분도 인식", 1)],
    "STBL-1027879": [cls("STBL-1027880", "국민여가생활 실태", 1)],
    "STBL-1027880": [tbl("STBL-1000001", "평일 여가시간(2008)", 1)],
    "STBL-1014259": [], "STBL-1014282": [],
    "STBL-1028353": [],
}


class FakeClient:
    def __init__(self):
        self.calls = []

    async def get_categories(self):
        return TREE["CATS"]

    async def get_classifications(self, cid):
        self.calls.append(cid)
        if cid not in TREE:
            raise McstApiError("1", ERROR_MESSAGES["1"], "getStatsClsfList")
        return TREE[cid]


@pytest.fixture
def fake():
    f = FakeClient()
    server.set_client(f)
    yield f
    server.set_client(None)


async def search(**args):
    async with Client(server.mcp) as c:
        return await c.call_tool("search_stat_tables", args)


# ---- search.py 단위 ----

def test_normalize_and_split():
    assert normalize_text(" 유형(복수응답)-문화 예술_관람 ") == "유형복수응답문화예술관람"
    assert split_keywords("  평일   여가-시간 ") == ["평일", "여가시간"]
    assert split_keywords("  - ") == []


def test_is_old_class():
    assert is_old_class("2010년 이전 통계표")
    assert is_old_class("2017년 이전")
    assert not is_old_class("국민여가생활 실태")
    assert not is_old_class("이전 거주지")


def test_match_and_and_phrase_ranking():
    tables = [
        ("A", "평일 여가시간에 대한 평가", "p"),
        ("B", "휴일 평균 여가시간", "p"),
        ("C", "평일 하루 평균 여가시간", "p"),
    ]
    got = [t[0] for t in match_tables(tables, "평일 여가시간")]
    assert got == ["A", "C"]  # B는 '평일' 없음, A는 구절 그대로 포함 → 앞
    assert [t[0] for t in match_tables(tables, "평균 여가시간")] == ["B", "C"]
    assert match_tables(tables, "   ") == []


@pytest.mark.anyio
async def test_collect_skips_old_by_default():
    f, tree = FakeClient(), TreeIndex()
    r = await collect_tables(f, tree, "STBL-1014264")
    ids = {t[0] for t in r.tables}
    assert "STBL-1000001" not in ids and "STBL-1026934" in ids
    assert r.skipped_old == ["2010년 이전 통계표"]
    assert r.complete and r.calls == 3
    r2 = await collect_tables(FakeClient(), TreeIndex(), "STBL-1014264", include_old=True)
    assert "STBL-1000001" in {t[0] for t in r2.tables}


@pytest.mark.anyio
async def test_collect_respects_max_calls():
    r = await collect_tables(FakeClient(), TreeIndex(), "STBL-1014264", include_old=True, max_calls=2)
    assert r.calls == 2 and r.complete is False


# ---- 도구 ③ ----

@pytest.mark.anyio
async def test_search_by_id_with_paths(fake):
    r = await search(keyword="평일 여가시간", stat_id="1014264")
    assert not r.is_error
    d = r.structured_content
    assert d["scope"]["id"] == "STBL-1014264"
    # 1026938("평일 여가시간에 대한 평가")은 구절을 그대로 포함 → 앞
    assert [x["id"] for x in d["results"]] == ["STBL-1026938", "STBL-1026934"]
    assert d["results"][0]["path"] == "국민여가생활 실태"  # 위쪽 경로는 아직 모름(① 미호출)
    assert d["searched"]["skipped_old"] == 1 and d["searched"]["complete"] is True
    assert "get_table_structure" in d["next_step"]


@pytest.mark.anyio
async def test_search_by_stat_name_gives_full_path(fake):
    d = (await search(keyword="휴일", stat_id="국민여가활동조사")).structured_content
    assert d["scope"]["id"] == "STBL-1014264"
    assert d["scope"]["path"] == "문화 > 국민여가활동조사"
    assert d["results"][0]["path"] == "문화 > 국민여가활동조사 > 국민여가생활 실태"


@pytest.mark.anyio
async def test_search_ambiguous_name(fake):
    r = await search(keyword="x", stat_id="국민")
    assert r.is_error and "여러 개" in r.content[0].text


@pytest.mark.anyio
async def test_search_unknown_name(fake):
    r = await search(keyword="x", stat_id="없는통계")
    assert r.is_error and "list_stat_categories" in r.content[0].text


@pytest.mark.anyio
async def test_search_include_old(fake):
    d = (await search(keyword="평일 여가시간", stat_id="STBL-1014264", include_old=True)).structured_content
    assert "STBL-1000001" in [x["id"] for x in d["results"]]


@pytest.mark.anyio
async def test_search_no_hits_suggests_include_old(fake):
    d = (await search(keyword="우주여행", stat_id="STBL-1014264")).structured_content
    assert d["result_count"] == 0 and "include_old" in d["next_step"]
    assert "상위 개념" in d["next_step"]


@pytest.mark.anyio
async def test_search_limit_and_truncation(fake):
    d = (await search(keyword="여가시간", stat_id="STBL-1014264", limit=1)).structured_content
    assert d["result_count"] == 4 and d["truncated"] is True and len(d["results"]) == 1


@pytest.mark.anyio
async def test_search_without_scope_does_not_crawl(fake):
    d = (await search(keyword="여가시간")).structured_content
    assert d["scope"] is None and d["already_seen_results"] == []
    assert {"category": "문화", "name": "국민여가활동조사", "id": "STBL-1014264"} in d["stats"]
    assert "STBL-1019931" not in fake.calls  # 통계 아래로 내려가지 않음
    await search(keyword="여가시간", stat_id="STBL-1014264")
    d2 = (await search(keyword="평일 여가시간")).structured_content
    assert [x["id"] for x in d2["already_seen_results"]] == ["STBL-1026938", "STBL-1026934"]


@pytest.mark.anyio
async def test_search_empty_keyword(fake):
    r = await search(keyword="  ", stat_id="STBL-1014264")
    assert r.is_error and "keyword" in r.content[0].text
    assert fake.calls == []


@pytest.mark.anyio
async def test_search_scope_without_tables(fake):
    d = (await search(keyword="x", stat_id="STBL-1028353")).structured_content
    assert d["searched"]["tables"] == 0 and "통계표가 없습니다" in d["next_step"]
