"""로컬 원천데이터(MDSS 파일) 모듈 테스트 — 가짜 파일로 찾기·짝짓기·해석·적재·집계를 확인한다."""

from __future__ import annotations

import pytest
from local_fixtures import NEW_BASE, OLD_ROWS, Q1_CODES, build_data_dir, respondents, write_new_data
from mcp import Client

from mcst_stat_mcp import server
from mcst_stat_mcp.config import LocalSettings
from mcst_stat_mcp.local import codebook, datafile, files
from mcst_stat_mcp.local.store import LocalDataError, LocalStore

NEW_ID = "테스트조사-시설-2024"
OLD_ID = "테스트조사-2019"


@pytest.fixture
def data_dir(tmp_path):
    return build_data_dir(tmp_path / "mcst-data")


@pytest.fixture
def store(tmp_path, data_dir):
    return LocalStore(LocalSettings(data_dir=data_dir, db_path=tmp_path / "db" / "local.duckdb"))


# ---- 파일 찾기·짝짓기 ----

def test_clean_name_and_describe_base():
    assert files.clean_name("a_항목정의서.xlsx_1622684687963.upload") == "a_항목정의서.xlsx"
    assert files.describe_base(NEW_BASE) == ("테스트조사", "시설", "2024")
    assert files.describe_base("국민여가활동조사_2019") == ("국민여가활동조사", "", "2019")


def test_scan_and_pair(data_dir):
    found = files.scan_folder(data_dir)
    assert all(f.path.name != "desktop.ini" for f in found)
    kinds = {(f.name, f.kind, f.fmt) for f in found}
    assert ("테스트조사_2019_항목정의서.xlsx", "codebook", "xlsx") in kinds
    assert ("테스트조사_2019_데이터.txt", "data", "text") in kinds
    pairs, unknown = files.pair_files(found)
    by_id = {p.dataset_id: p for p in pairs}
    assert by_id[NEW_ID].complete and by_id[OLD_ID].complete
    assert not by_id["다른조사-2020"].complete
    assert unknown == []


# ---- 항목정의서 ----

def test_codebook_new_style(data_dir):
    cb = codebook.read_codebook(data_dir / f"{NEW_BASE}_항목정의서.xlsx", "xlsx")
    assert cb.header_row == 3
    names = [v.name for v in cb.variables]
    assert names == ["ID", "WT", "SQ1", "AREA", "Q1", "AGE"]
    v = cb.by_name()
    assert v["sq1"].label == "성별" and v["sq1"].codes == {"1": "남자", "2": "여자"}
    assert v["q1"].codes["9"] == "모름" and len(v["q1"].codes) == len(Q1_CODES)
    assert v["sq1"].is_coded and not v["age"].is_coded
    assert v["age"].codes == {"999": "무응답"}


def test_codebook_old_style_inline_codes(data_dir):
    path = data_dir / "옛자료" / "테스트조사_2019_항목정의서.xlsx_1622684687963.upload"
    cb = codebook.read_codebook(path, files.sniff_format(path))
    v = cb.by_name()
    assert v["v1"].label == "여가 만족 여부"
    assert v["v1"].codes == {"1": "예", "2": "아니오"}
    assert v["v2"].codes == {}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1=남자, 2=여자", {"1": "남자", "2": "여자"}),
        ("1) 예 2) 아니오", {"1": "예", "2": "아니오"}),
        ("1: 서울 / 2: 부산 / 3: 기타", {"1": "서울", "2": "부산", "3": "기타"}),
        ("자유 응답", {}),
    ],
)
def test_parse_inline_codes(text, expected):
    assert codebook.parse_inline_codes(text) == expected


def test_norm_code():
    assert [codebook.norm_code(x) for x in (1, 1.0, "01", " 1 ", "1.0", "", None, "A", 2.5)] == [
        "1", "1", "1", "1", "1", None, None, "A", "2.5"
    ]


def test_codebook_without_var_column_raises(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["제목만 있음"])
    wb.active.append(["가", "나"])
    path = tmp_path / "x.xlsx"
    wb.save(path)
    with pytest.raises(codebook.CodebookError, match="변수명"):
        codebook.read_codebook(path, "xlsx")


# ---- 데이터파일 ----

def test_sniff_cp949_tab_with_header(data_dir):
    layout = datafile.sniff(data_dir / f"{NEW_BASE}_데이터.txt", ["ID", "WT", "SQ1", "AREA", "Q1", "AGE"])
    assert layout.encoding == "cp949"
    assert layout.delimiter == "\t" and layout.has_header
    assert layout.columns[-1] == "NOTE"
    assert any("항목정의서에 없는 열" in w for w in layout.warnings)


def test_sniff_bom_comma_without_header(data_dir):
    path = data_dir / "옛자료" / "테스트조사_2019_데이터.txt_1622684786660.upload"
    layout = datafile.sniff(path, ["V1", "V2", "W"])
    assert layout.encoding == "utf-8-sig"
    assert layout.delimiter == "," and not layout.has_header
    assert layout.columns == ["V1", "V2", "W"]


def test_sniff_whitespace_and_transcode(tmp_path):
    src = tmp_path / "ws.txt"
    src.write_text("A  B   C\n1  2   3\n4  5   6\n", encoding="utf-8")
    layout = datafile.sniff(src, ["A", "B", "C"])
    assert layout.delimiter == datafile.WHITESPACE and layout.has_header
    out = tmp_path / "out.txt"
    datafile.transcode(src, layout, out)
    assert out.read_text(encoding="utf-8").splitlines()[1] == "1\t2\t3"


def test_sniff_mismatch_raises(tmp_path):
    src = tmp_path / "bad.txt"
    src.write_text("1,2\n3,4\n", encoding="utf-8")
    with pytest.raises(datafile.DataFileError, match="열 수"):
        datafile.sniff(src, ["A", "B", "C"])


# ---- 적재 ----

def test_load_reports_and_skips_unchanged(store, data_dir):
    dry = store.load(dry_run=True)
    assert {d["dataset_id"]: d["status"] for d in dry["datasets"]} == {
        NEW_ID: "will_load", OLD_ID: "will_load", "다른조사-2020": "incomplete",
    }
    first = store.load()
    status = {d["dataset_id"]: d for d in first["datasets"]}
    assert status[NEW_ID]["status"] == "loaded", status[NEW_ID]
    assert status[NEW_ID]["rows"] == 40 and status[NEW_ID]["weight_variable"] == "WT"
    assert status[OLD_ID]["status"] == "loaded" and status[OLD_ID]["rows"] == len(OLD_ROWS)
    assert status[OLD_ID]["weight_variable"] == "W"
    second = store.load()
    assert {d["dataset_id"]: d["status"] for d in second["datasets"]}[NEW_ID] == "unchanged"
    # 데이터가 바뀌면 다시 적재
    rows = respondents()[:30]
    write_new_data(data_dir / f"{NEW_BASE}_데이터.txt", rows)
    third = store.load()
    changed = {d["dataset_id"]: d for d in third["datasets"]}[NEW_ID]
    assert changed["status"] == "loaded" and changed["rows"] == 30


def test_load_subfolder_only(store):
    report = store.load(subfolder="옛자료")
    assert [d["dataset_id"] for d in report["datasets"]] == [OLD_ID]
    with pytest.raises(LocalDataError):
        store.load(subfolder="../밖")


def test_missing_data_dir(tmp_path):
    s = LocalStore(LocalSettings(data_dir=tmp_path / "없음", db_path=tmp_path / "l.duckdb"))
    with pytest.raises(LocalDataError, match="데이터 폴더가 없습니다"):
        s.load()
    assert s.list_datasets()["datasets"] == []


def test_list_and_describe(store):
    store.load()
    listed = store.list_datasets()
    assert {d["dataset_id"] for d in listed["datasets"]} == {NEW_ID, OLD_ID}
    assert [d["dataset_id"] for d in store.list_datasets("2019")["datasets"]] == [OLD_ID]
    desc = store.describe("시설", keyword="만족")
    assert desc["dataset"]["dataset_id"] == NEW_ID
    q1 = desc["variables"][0]
    assert q1["name"] == "Q1" and q1["code_count"] == 6
    assert q1["codes"][0] == {"code": "1", "label": "매우 불만족"}
    all_vars = store.describe(NEW_ID)["variables"]
    assert any(v.get("is_weight") for v in all_vars)
    assert any(v["name"] == "NOTE" for v in all_vars)  # 항목정의서에 없는 열도 보임
    with pytest.raises(LocalDataError, match="여러 개"):
        store.describe("테스트조사")


# ---- 집계 ----

def _expected_pct(rows, key, value, weight="WT", where=None):
    pool = [r for r in rows if (where is None or where(r))]
    total = sum(r[weight] for r in pool)
    return round(sum(r[weight] for r in pool if r[key] == value) / total * 100, 2)


def test_weighted_distribution(store):
    store.load()
    r = store.query(NEW_ID, "성별")
    assert r["stat"] == "distribution" and r["weighted"] and r["weight_variable"] == "WT"
    cats = {c["label"]: c for c in r["results"][0]["categories"]}
    rows = respondents()
    assert cats["남자"]["percent"] == _expected_pct(rows, "SQ1", 1)
    assert cats["남자"]["n"] == 20 and r["results"][0]["n"] == 40
    assert "로컬" in r["source"]["computed"] and "MDSS" in r["source"]["citation"]


def test_unweighted_and_group_and_filter_by_label(store):
    store.load()
    r = store.query(NEW_ID, "Q1", group_by=["성별"], filters={"지역": ["서울"]}, exclude_codes=["모름"], weighted=False)
    assert not r["weighted"]
    assert r["filters"][0]["values"] == [{"code": "1", "label": "서울"}]
    assert r["excluded_codes"] == [{"code": "9", "label": "모름"}]
    rows = [x for x in respondents() if x["AREA"] == 1 and x["Q1"] != 9]
    male = next(g for g in r["results"] if g["group"]["SQ1"]["label"] == "남자")
    assert male["n"] == sum(1 for x in rows if x["SQ1"] == 1)
    assert all(c["code"] != "9" for g in r["results"] for c in g["categories"])
    assert male.get("small_sample") is True  # n < 30


def test_mean_excludes_special_codes(store):
    store.load()
    r = store.query(NEW_ID, "연령")
    assert r["stat"] == "mean"
    assert r["auto_excluded_codes"] == [{"code": "999", "label": "무응답"}]
    rows = [x for x in respondents() if x["AGE"] != 999]
    expected = sum(x["AGE"] * x["WT"] for x in rows) / sum(x["WT"] for x in rows)
    assert r["results"][0]["mean"] == round(expected, 4)
    assert r["results"][0]["max"] == 59


def test_old_style_dataset_query(store):
    store.load()
    r = store.query(OLD_ID, "여가 만족 여부")
    cats = {c["label"]: c for c in r["results"][0]["categories"]}
    total = sum(w for _, _, w in OLD_ROWS)
    yes = sum(w for a, _, w in OLD_ROWS if a == 1)
    assert cats["예"]["percent"] == round(yes / total * 100, 2)
    m = store.query(OLD_ID, "V2", stat="mean", weighted=False)
    assert m["results"][0]["mean"] == round(sum(b for _, b, _ in OLD_ROWS) / len(OLD_ROWS), 4)


def test_query_errors(store):
    store.load()
    with pytest.raises(LocalDataError, match="찾지 못했습니다"):
        store.query(NEW_ID, "없는변수")
    with pytest.raises(LocalDataError, match="코드가 없습니다"):
        store.query(NEW_ID, "Q1", filters={"지역": ["제주"]})
    with pytest.raises(LocalDataError, match="최대 2개"):
        store.query(NEW_ID, "Q1", group_by=["성별", "지역", "연령"])
    with pytest.raises(LocalDataError, match="stat"):
        store.query(NEW_ID, "Q1", stat="median")


def test_query_before_load(tmp_path, data_dir):
    s = LocalStore(LocalSettings(data_dir=data_dir, db_path=tmp_path / "none.duckdb"))
    with pytest.raises(LocalDataError, match="load_local_files"):
        s.query(NEW_ID, "Q1")


# ---- MCP 도구로 호출 ----

@pytest.mark.anyio
async def test_local_tools_via_mcp(store):
    server.set_local_store(store)
    try:
        async with Client(server.mcp) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert {"load_local_files", "list_local_datasets", "describe_local_dataset", "query_local_dataset",
                    "get_api_key_guide"} <= set(tools)
            assert tools["load_local_files"].annotations.read_only_hint is False
            assert tools["query_local_dataset"].annotations.read_only_hint is True
            loaded = await c.call_tool("load_local_files", {})
            assert not loaded.is_error and loaded.structured_content["summary"]["loaded"] == 2
            q = await c.call_tool("query_local_dataset", {"dataset_id": NEW_ID, "target": "성별", "group_by": ["지역"]})
            assert not q.is_error
            assert len(q.structured_content["results"]) == 3
            bad = await c.call_tool("query_local_dataset", {"dataset_id": NEW_ID, "target": "없음"})
            assert bad.is_error and "찾지 못했습니다" in bad.content[0].text
    finally:
        server.set_local_store(None)
