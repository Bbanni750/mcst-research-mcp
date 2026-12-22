"""table.py와 도구 ④⑤ 테스트.

실제 통계 데이터는 저장소에 넣지 않는다(규칙 3). 아래 표는 구조만 흉내 낸 가짜이며 숫자도 임의 값이다.
"""

import pytest
from mcp import Client

from mcst_stat_mcp import server
from mcst_stat_mcp.client import ERROR_MESSAGES, McstApiError
from mcst_stat_mcp.table import TableFilterError, filter_table, parse_table, to_number
from mcst_stat_mcp.tree import TreeIndex


def cell(year, row1, col1, val, row2=None, r1s="1", r2s=None, c1s="1"):
    c = {"년도": year, "ROW1": row1, "ROW1_SORT": r1s, "COL1": col1, "COL1_SORT": c1s, "SORT_ORD": "0"}
    if row2 is not None:
        c["ROW2"] = row2
        c["ROW2_SORT"] = r2s
    if val is not None:
        c["artcDataVl"] = val
    return c


def fake_table():
    cells = []
    for y in ("2023", "2025"):
        cells += [
            cell(y, "전체", "표본수", "100.0000", c1s="0"),
            cell(y, "전체", "항목가", "10.5000", c1s="1"),
            cell(y, "전체", "항목나", "20.0000", c1s="2"),
            cell(y, "전체", "항목 다", None if y == "2025" else "3.2500", c1s="3"),
        ]
        for r2, r2s in (("20대", "2"), ("10대", "1")):
            cells += [
                cell(y, "연령별", "표본수", "50.0000", r2, "2", r2s, "0"),
                cell(y, "연령별", "항목가", "1.0000", r2, "2", r2s, "1"),
                cell(y, "연령별", "항목나", "2.0000", r2, "2", r2s, "2"),
                cell(y, "연령별", "항목 다", None if y == "2025" else "3.0000", r2, "2", r2s, "3"),
            ]
    return {
        "statsMngNo": "STBL-9000001",
        "statsNm": "가짜 표",
        "artcList": [
            {"artcType": "01", "artcNm": "여가활동", "artcCd": "CODE-1", "pstnSeq": "1"},
            {"artcType": "02", "artcNm": "구분", "artcCd": "CODE-2", "pstnSeq": "1"},
            {"artcType": "02", "artcNm": "NOVAL", "artcCd": "CODE-2", "pstnSeq": "2"},
        ],
        "artcVlList": cells,
    }


# ---- table.py 단위 ----

def test_to_number():
    assert to_number("12.0000") == 12 and isinstance(to_number("12.0000"), int)
    assert to_number("3.4000") == 3.4
    assert to_number("12345.0000") == 12345
    assert to_number(None) is None and to_number("-") is None


def test_structure():
    t = parse_table(fake_table())
    assert t.row_keys == ["ROW1", "ROW2"] and t.col_keys == ["COL1"]
    assert t.header_names == {"COL1": "여가활동", "ROW1": "구분"}  # NOVAL 무시
    assert t.years == ["2023", "2025"] and t.latest_year == "2025"
    assert t.groups() == ["전체", "연령별"]
    assert t.subgroups("연령별") == ["10대", "20대"]  # ROW2_SORT 순
    assert t.items() == ["표본수", "항목가", "항목나", "항목 다"]
    assert t.items_missing_in("2025") == ["항목 다"]
    assert t.items_missing_in("2023") == []


def test_default_filter_latest_total_without_sample():
    f = filter_table(parse_table(fake_table()))
    assert f.years == ["2025"] and f.group == "전체"
    assert f.items == ["항목가", "항목나", "항목 다"]
    assert f.rows == [{"year": "2025", "group": "전체", "values": {"항목가": 10.5, "항목나": 20, "항목 다": None}}]
    assert f.missing == [{"year": "2025", "subgroup": None, "item": "항목 다"}]


def test_filter_group_subgroup_items_fuzzy_names():
    f = filter_table(parse_table(fake_table()), years="all", group="연령", subgroups=["20 대"], items=["항목다"])
    assert f.group == "연령별" and f.subgroups == ["20대"] and f.items == ["항목 다"]
    assert [(r["year"], r["subgroup"], r["values"]) for r in f.rows] == [
        ("2023", "20대", {"항목 다": 3}), ("2025", "20대", {"항목 다": None}),
    ]


def test_rows_follow_subgroup_order():
    f = filter_table(parse_table(fake_table()), group="연령별", items=["항목가"])
    assert [r["subgroup"] for r in f.rows] == ["10대", "20대"]


def test_include_sample_size():
    f = filter_table(parse_table(fake_table()), include_sample_size=True)
    assert f.items[0] == "표본수" and f.rows[0]["values"]["표본수"] == 100


@pytest.mark.parametrize(
    "kwargs,msg",
    [
        ({"years": ["2019"]}, "있는 연도: 2023, 2025"),
        ({"group": "성별"}, "사용할 수 있는 값"),
        ({"items": ["항목"]}, "여러 개"),
        ({"group": "전체", "subgroups": ["20대"]}, "상세구분이 없습니다"),
    ],
)
def test_filter_errors_list_choices(kwargs, msg):
    with pytest.raises(TableFilterError, match=msg):
        filter_table(parse_table(fake_table()), **kwargs)


def test_max_cells_truncates_by_row():
    f = filter_table(parse_table(fake_table()), years="all", group="연령별", max_cells=7)
    assert f.truncated and f.cells == 6 and len(f.rows) == 2


def test_deeper_rows_and_cols_are_joined():
    raw = {"statsMngNo": "X", "statsNm": "깊은 표", "artcList": [], "artcVlList": [
        {"년도": "2025", "ROW1": "지역", "ROW2": "서울", "ROW3": "강남", "COL1": "A", "COL2": "a1", "artcDataVl": "1"},
        {"년도": "2025", "ROW1": "지역", "ROW2": "서울", "ROW3": "강남", "COL1": "A", "COL2": "a2", "artcDataVl": "2"},
    ]}
    t = parse_table(raw)
    assert t.row_keys == ["ROW1", "ROW2", "ROW3"] and t.items() == ["A > a1", "A > a2"]
    f = filter_table(t, group="지역")
    assert f.rows == [{"year": "2025", "group": "지역", "subgroup": "서울 > 강남", "values": {"A > a1": 1, "A > a2": 2}}]


# ---- 도구 ④⑤ ----

class FakeClient:
    def __init__(self):
        self.calls = []

    async def get_table_data(self, ids):
        self.calls.append(list(ids))
        if ids == ["STBL-9000001"]:
            return [fake_table()]
        if ids == ["STBL-1019931"]:
            raise McstApiError("13", ERROR_MESSAGES["13"], "getStatsInfo")
        raise McstApiError("1", ERROR_MESSAGES["1"], "getStatsInfo")


@pytest.fixture
def fake():
    tree = TreeIndex()
    tree.add("STBL-1014250", "문화", None, "분야")
    tree.add("STBL-1014264", "국민여가활동조사", "STBL-1014250", "분류")
    tree.add("STBL-1019931", "국민여가생활 실태", "STBL-1014264", "분류")
    tree.add("STBL-9000001", "가짜 표", "STBL-1019931", "통계표")
    f = FakeClient()
    server.set_client(f, tree)
    yield f
    server.set_client(None)


async def call(name, args):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args)


@pytest.mark.anyio
async def test_get_table_structure(fake):
    r = await call("get_table_structure", {"table_id": "9000001"})
    assert not r.is_error
    d = r.structured_content
    assert d["table"]["path"] == "문화 > 국민여가활동조사 > 국민여가생활 실태 > 가짜 표"
    assert d["years"] == ["2023", "2025"] and d["latest_year"] == "2025"
    assert d["groups"] == [{"name": "전체", "subgroups": []}, {"name": "연령별", "subgroups": ["10대", "20대"]}]
    assert d["items"] == ["항목가", "항목나", "항목 다"] and d["has_sample_size"] is True
    assert d["items_missing_in_latest_year"] == ["항목 다"]
    assert d["link"] == "https://stat.mcst.go.kr/portal/subject/subject01/STBL-1014264/stat/STBL-9000001"
    assert "단위" in d["unit_note"]


@pytest.mark.anyio
async def test_get_table_data_with_source(fake):
    r = await call("get_table_data", {"table_id": "STBL-9000001", "group": "연령별",
                                      "subgroups": ["20대"], "items": ["항목가"], "years": ["2023", "2025"]})
    assert not r.is_error
    d = r.structured_content
    assert [row["values"] for row in d["rows"]] == [{"항목가": 1}, {"항목가": 1}]
    s = d["source"]
    assert s["stat_name"] == "국민여가활동조사"
    assert s["table_id"] == "STBL-9000001" and s["years"] == ["2023", "2025"]
    assert s["link"].endswith("/subject01/STBL-1014264/stat/STBL-9000001")
    assert s["citation"] == "출처: 문화체육관광부 문화셈터(https://stat.mcst.go.kr)"
    assert "제1유형" not in s["citation"]  # 유형을 단정하지 않는다
    assert "공공누리" in s["license_note"] and "비공식" in s["notice"]


@pytest.mark.anyio
async def test_get_table_data_default_and_missing_note(fake):
    d = (await call("get_table_data", {"table_id": "9000001"})).structured_content
    assert d["filters"]["years"] == ["2025"] and d["filters"]["group"] == "전체"
    assert d["rows"][0]["values"]["항목 다"] is None
    assert any("null" in n for n in d["notes"])


@pytest.mark.anyio
async def test_get_table_data_bad_filter_is_tool_error(fake):
    r = await call("get_table_data", {"table_id": "9000001", "years": ["1999"]})
    assert r.is_error and "있는 연도" in r.content[0].text


@pytest.mark.anyio
async def test_unknown_path_gives_unconfirmed_stat_name_and_site_link():
    class C:
        async def get_table_data(self, ids):
            return [fake_table()]

    server.set_client(C())
    try:
        d = (await call("get_table_data", {"table_id": "9000001"})).structured_content
    finally:
        server.set_client(None)
    assert "미확인" in d["source"]["stat_name"]
    assert d["source"]["link"] == "https://stat.mcst.go.kr"


@pytest.mark.anyio
async def test_class_id_gives_lower_classification_message(fake):
    r = await call("get_table_structure", {"table_id": "STBL-1019931"})
    assert r.is_error and "하위 분류" in r.content[0].text
