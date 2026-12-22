import pytest

from mcst_stat_mcp.tree import InvalidIdError, TreeIndex, kind_of, normalize_id, sort_rows


@pytest.mark.parametrize(
    "raw,expected",
    [("STBL-1014264", "STBL-1014264"), ("1014264", "STBL-1014264"),
     (" stbl-1014264 ", "STBL-1014264")],
)
def test_normalize_id(raw, expected):
    assert normalize_id(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "STBL-", "STBL-12a", "1014264,1014265", "../etc"])
def test_normalize_id_rejects_bad(raw):
    with pytest.raises(InvalidIdError):
        normalize_id(raw)


def test_kind_of():
    assert kind_of({"lwrClsfEn": "Y"}) == "분류"
    assert kind_of({"lwrClsfEn": None}) == "통계표"
    assert kind_of({}) == "통계표"


def test_sort_rows_by_numeric_sortseq():
    rows = [{"sortSeq": "10"}, {"sortSeq": "2"}, {"sortSeq": "1"}]
    assert [r["sortSeq"] for r in sort_rows(rows)] == ["1", "2", "10"]


def test_path():
    t = TreeIndex()
    t.add("A", "문화", None, "분야")
    t.add("B", "국민여가활동조사", "A", "분류")
    t.add("C", "국민여가생활 실태", "B", "분류")
    assert t.path_text("C") == "문화 > 국민여가활동조사 > 국민여가생활 실태"
    assert t.path_text("Z") is None


def test_path_partial_and_cycle_safe():
    t = TreeIndex()
    t.add("C", "표", "UNKNOWN", "통계표")
    assert t.path_text("C") == "표"
    t.add("X", "x", "Y", "분류")
    t.add("Y", "y", "X", "분류")
    assert t.path_text("X") in ("y > x", "x > y")
