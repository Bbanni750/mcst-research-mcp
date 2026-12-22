"""실제 MDSS 파일 서식(2026-12-09 확인)을 흉내 낸 가짜 파일로 하는 테스트.

실제 파일에서 확인한 특징:
- 항목정의서가 '항목정의서' 시트(연번|변수명|변수설명|데이터형태)와
  '코드' 시트(연번|변수명|변수설명|코드|코드값 설명, 변수별 병합 셀)로 나뉜다. 참고표 시트도 있다.
- 다른 연도는 '항목ID|항목명|변수명|데이터타입' + '코드정의서'(…|코드값|코드명)처럼 열 순서·이름이 다르다.
- 데이터파일 이름이 '…_데이터.txt'가 아니라 '…_공연장.txt'인 경우가 있다.
값은 모두 임의의 가짜 값이다(실제 통계 아님).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook

from mcst_stat_mcp.config import LocalSettings
from mcst_stat_mcp.local import codebook, files
from mcst_stat_mcp.local.store import LocalDataError, LocalStore

GENRE = {1: "연극", 2: "뮤지컬", 3: "무용"}
TYPE = {1: "국공립", 2: "민간"}


def _rows():
    return [
        {"응답자ID": i, "WT1": 1.0 + (i % 3) * 0.5, "type": 1 if i % 4 == 0 else 2,
         "genre": (i % 3) + 1, "A1K4": 1990 + i}
        for i in range(1, 31)
    ]


def write_split_codebook(path: Path, with_code_sheet: bool = True) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(["연번", "변수명", "변수설명", "데이터형태 "])  # 실제 파일처럼 끝에 공백
    ws.append([1, "응답자ID", "응답자ID", "숫자형"])
    ws.append([2, "WT1", "가중치", "숫자형"])
    ws.append([3, "type", "단체특성", "코드형"])
    ws.append([4, "genre", "장르", "코드형"])
    ws.append([5, "A1K4", "개관연도", "숫자형"])
    if with_code_sheet:
        cs = wb.create_sheet("코드")
        cs.append(["연번", "변수명", "변수설명", "코드", "코드값 설명"])
        row = 2
        for no, var, label, codes in ((3, "type", "단체특성", TYPE), (4, "genre", "장르", GENRE)):
            start = row
            for i, (code, name) in enumerate(codes.items()):
                cs.append([no, var, label, code, name] if i == 0 else [None, None, None, code, name])
                row += 1
            for col in (1, 2, 3):  # 실제 파일처럼 변수별로 병합
                cs.merge_cells(start_row=start, start_column=col, end_row=row - 1, end_column=col)
        cs.append([99, "ZZ_ONLY_IN_CODES", "코드표에만 있음", 1, "예"])
        ref = wb.create_sheet("종사자규모")
        ref.append([None, "<규모 기준>"])
        ref.append([None, "구분", "규모1", "규모2"])
        ref.append([None, "중앙정부", "5명 미만", "5~9명"])
    wb.save(path)


def write_alt_codebook(path: Path) -> None:
    """다른 연도 서식: 항목명이 변수명 앞, '데이터타입', '코드정의서' 시트의 '코드값|코드명'."""
    wb = Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(["항목ID", "항목명", "변수명", "데이터타입"])
    ws.append([1, "응답ID", "응답자ID", "숫자형"])
    ws.append([2, "가중치", "WT1", "숫자형"])
    ws.append([3, "단체특성", "type", "코드형"])
    ws.append([4, "장르", "genre", "코드형"])
    ws.append([5, "개관연도", "A1K4", "숫자형"])
    cs = wb.create_sheet("코드정의서")
    cs.append(["항목ID", "항목명", "변수명", "코드값", "코드명"])
    for no, label, var, codes in ((3, "단체특성", "type", TYPE), (4, "장르", "genre", GENRE)):
        for i, (code, name) in enumerate(codes.items()):
            cs.append([no, label, var, code, name] if i == 0 else [None, None, None, code, name])
    wb.save(path)


def write_data(path: Path) -> None:
    cols = ["응답자ID", "WT1", "type", "genre", "A1K4"]
    lines = ["\t".join(cols)] + ["\t".join(str(r[c]) for c in cols) for r in _rows()]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))


@pytest.fixture
def real_dir(tmp_path):
    root = tmp_path / "mcst-data"
    a = root / "공연예술조사(공연단체)_2025"
    a.mkdir(parents=True)
    write_split_codebook(a / "2. 공연예술조사_공연단체(2024 기준)_항목정의서.xlsx")
    write_data(a / "2. 공연예술조사_공연단체(2024 기준)_데이터.txt")
    b = root / "공연예술조사(공연장)_2024"
    b.mkdir()
    write_alt_codebook(b / "공연예술조사_공연장_2024(2023기준)_항목정의서.xlsx")
    write_data(b / "공연예술조사_공연장_2024(2023기준)_공연장.txt")  # '_데이터'가 없는 이름
    c = root / "코드표없음"
    c.mkdir()
    write_split_codebook(c / "테스트조사_2024_항목정의서.xlsx", with_code_sheet=False)
    write_data(c / "테스트조사_2024_데이터.txt")
    return root


@pytest.fixture
def store(tmp_path, real_dir):
    return LocalStore(LocalSettings(data_dir=real_dir, db_path=tmp_path / "db" / "local.duckdb"))


# ---- 1. 코드 시트 합치기 ----

def test_split_codebook_merges_code_sheet(real_dir):
    cb = codebook.read_codebook(
        real_dir / "공연예술조사(공연단체)_2025" / "2. 공연예술조사_공연단체(2024 기준)_항목정의서.xlsx", "xlsx"
    )
    v = cb.by_name()
    assert [x.name for x in cb.variables] == ["응답자ID", "WT1", "type", "genre", "A1K4"]
    assert v["genre"].codes == {"1": "연극", "2": "뮤지컬", "3": "무용"}
    assert v["type"].codes == {"1": "국공립", "2": "민간"}
    assert v["genre"].label == "장르" and v["genre"].is_coded
    assert not v["a1k4"].codes
    assert cb.sheet == "항목정의서 + 코드"
    assert not any("코드값 열을 찾지 못해" in w for w in cb.warnings)
    assert any("ZZ_ONLY_IN_CODES" in w for w in cb.warnings)  # 변수 목록에 없는 코드표 변수


def test_alt_layout_codebook(real_dir):
    cb = codebook.read_codebook(
        real_dir / "공연예술조사(공연장)_2024" / "공연예술조사_공연장_2024(2023기준)_항목정의서.xlsx", "xlsx"
    )
    v = cb.by_name()
    assert v["genre"].label == "장르" and v["genre"].vtype == "코드형"
    assert v["genre"].codes == {"1": "연극", "2": "뮤지컬", "3": "무용"}
    assert cb.sheet == "항목정의서 + 코드정의서"


def test_codebook_without_code_sheet_still_warns(real_dir):
    cb = codebook.read_codebook(real_dir / "코드표없음" / "테스트조사_2024_항목정의서.xlsx", "xlsx")
    assert any("코드값 열을 찾지 못해" in w for w in cb.warnings)


# ---- 2. 같은 폴더 짝짓기 ----

def test_pair_leftovers_in_same_folder(real_dir):
    pairs, _ = files.pair_files(files.scan_folder(real_dir))
    by_id = {p.dataset_id: p for p in pairs}
    hall = by_id["공연예술조사-공연장-2023"]
    assert hall.complete
    assert hall.data.name.endswith("_공연장.txt")
    assert hall.notes and "같은 폴더" in hall.notes[0]
    assert not any(p.dataset_id.startswith("공연예술조사-공연장_공연장") for p in pairs)


def test_no_folder_pairing_when_ambiguous(tmp_path):
    root = tmp_path / "d"
    root.mkdir()
    write_split_codebook(root / "가조사_2024_항목정의서.xlsx")
    write_split_codebook(root / "나조사_2024_항목정의서.xlsx")
    write_data(root / "가조사_2024_공연장.txt")
    write_data(root / "나조사_2024_공연시설.txt")
    pairs, _ = files.pair_files(files.scan_folder(root))
    assert not any(p.complete for p in pairs)  # 어느 것끼리 짝인지 모르므로 묶지 않음


# ---- 적재·집계 ----

def test_load_real_format_with_labels(store):
    report = store.load()
    by_id = {d["dataset_id"]: d for d in report["datasets"]}
    assert by_id["공연예술조사-공연단체-2024"]["status"] == "loaded"
    hall = by_id["공연예술조사-공연장-2023"]
    assert hall["status"] == "loaded" and any("같은 폴더" in w for w in hall["warnings"])
    r = store.query("공연예술조사-공연단체-2024", "장르")
    labels = {c["label"] for c in r["results"][0]["categories"]}
    assert labels == {"연극", "뮤지컬", "무용"}
    f = store.query("공연예술조사-공연장-2023", "genre", filters={"type": ["민간"]})
    assert f["filters"][0]["values"] == [{"code": "2", "label": "민간"}]
    assert f["results"][0]["n"] == sum(1 for r in _rows() if r["type"] == 2)


def test_parser_version_change_triggers_reload(store, monkeypatch):
    from mcst_stat_mcp.local import store as store_mod

    store.load()
    again = {d["dataset_id"]: d["status"] for d in store.load()["datasets"]}
    assert again["공연예술조사-공연단체-2024"] == "unchanged"
    monkeypatch.setattr(store_mod, "PARSER_VERSION", store_mod.PARSER_VERSION + 1)
    bumped = {d["dataset_id"]: d["status"] for d in store.load()["datasets"]}
    assert bumped["공연예술조사-공연단체-2024"] == "loaded"  # 해석 규칙이 바뀌면 다시 읽음


# ---- 3. 코드표 없을 때 이름 필터 ----

def test_name_filter_without_codebook_codes_is_explained(store):
    store.load()
    with pytest.raises(LocalDataError, match="코드표를 찾지 못해"):
        store.query("테스트조사-2024", "A1K4", stat="mean", filters={"type": ["민간"]})
    ok = store.query("테스트조사-2024", "A1K4", stat="mean", filters={"type": ["2"]})  # 코드 숫자는 됨
    assert ok["results"][0]["n"] == sum(1 for r in _rows() if r["type"] == 2)


def test_codebook_with_label_header_and_value_column_code_sheet(tmp_path):
    """광고산업조사 2025 서식: '레이블' 머리글, 코드 시트는 '항목번호 | 값(=변수명) | 항목명 | 코드 | 레이블'."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(["항목번호", "변수명", "레이블", "데이터타입", None])
    ws.append([1, "ID", "연번", "숫자형", "#REF!"])
    ws.append([2, "WT", "가중치", "숫자형", None])
    ws.append([3, "DE1", "조사업종 구분", "코드형", None])
    cs = wb.create_sheet("코드북")
    cs.append(["항목번호", "값", "항목명", "코드", "레이블"])
    cs.append([3, "DE1", "조사업종 구분", 1, "광고대행업"])
    cs.append([None, None, None, 2, "광고제작업"])
    path = tmp_path / "광고산업조사_2025_항목정의서.xlsx"
    wb.save(path)

    cb = codebook.read_codebook(path, "xlsx")
    v = cb.by_name()
    assert v["wt"].label == "가중치" and v["de1"].label == "조사업종 구분"
    assert v["de1"].codes == {"1": "광고대행업", "2": "광고제작업"}
    assert not any("코드값 열을 찾지 못해" in w for w in cb.warnings)


def test_codebook_range_rows_expand_to_each_variable(tmp_path):
    """콘텐츠산업조사 게임(2026-12-13): 'SQ3_0_1 TO SQ3_0_4', 'SQ1_1 ~ SQ1_3'처럼 한 행에 여러 변수."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(["변수명", "항목명", "데이터타입"])
    ws.append(["WT0", "가중치", "숫자형"])
    ws.append(["SQ1_1", "사업체 유형_게임제작", "코드형"])
    ws.append(["SQ3_0_1 TO SQ3_0_4", "전체 영위 플랫폼", "코드형"])
    for i in range(1, 6):
        ws.append([f"A{i}", f"매출_{i}", "숫자형"])
    cs = wb.create_sheet("코드북")
    cs.append(["변수명", "항목명", "코드값", "코드명"])
    cs.append(["SQ1_1 ~ SQ1_3", "사업체 유형", 1, "예"])
    cs.append([None, None, 2, "아니오"])
    cs.append(["SQ3_0_1 TO SQ3_0_4", "전체 영위 플랫폼", 1, "PC"])
    cs.append([None, None, 2, "모바일"])
    path = tmp_path / "코드북_테스트.xlsx"
    wb.save(path)

    cb = codebook.read_codebook(path, "xlsx")
    v = cb.by_name()
    assert [x.name for x in cb.variables][:6] == ["WT0", "SQ1_1", "SQ3_0_1", "SQ3_0_2", "SQ3_0_3", "SQ3_0_4"]
    assert v["sq3_0_3"].label == "전체 영위 플랫폼" and v["sq3_0_3"].codes == {"1": "PC", "2": "모바일"}
    assert v["sq1_1"].codes == {"1": "예", "2": "아니오"}
    assert not any("코드표에만 있고" in w and "SQ3_0" in w for w in cb.warnings)


def test_range_expansion_ignores_ordinary_names():
    vs = [codebook.Variable("A1-2"), codebook.Variable("Q1_10 ~ Q1_2"), codebook.Variable("X1 TO Y3")]
    assert [v.name for v in codebook.expand_ranges(vs)] == ["A1-2", "Q1_10 ~ Q1_2", "X1 TO Y3"]



def test_numbered_codebook_without_variable_names(tmp_path):
    """예술인실태조사 2006~2015 서식: '항목번호 | 항목명 | 데이터타입 | 데이터길이'와 '항목번호 | 항목명 | 코드값 | 코드명'(2026-12-18).

    변수명 열이 없으면 항목번호를 'V번호'로 쓴다. 참고표의 '번호' 열은 그대로 둔다.
    """
    import openpyxl

    from mcst_stat_mcp.local.codebook import read_codebook

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(["항목번호", "항목명", "데이터타입", "데이터길이"])
    ws.append([1.0, "현재 활동 예술분야", "코드형", 2.0])
    ws.append([2.0, "나이", "숫자형", 3.0])
    ws.append([3.0, "가중치", "숫자형", 10.0])
    cs = wb.create_sheet("코드정의서")
    cs.append(["항목번호", "항목명", "코드값", "코드명"])
    cs.append([1.0, "현재 활동 예술분야", 1.0, "문학"])
    cs.append([1.0, "현재 활동 예술분야", 2.0, "미술"])
    ref = wb.create_sheet("참고표")
    ref.append(["번호", "항목"])
    ref.append([1, "기타"])
    path = tmp_path / "예술인실태조사_2015_항목정의서.xlsx"
    wb.save(path)

    cb = read_codebook(path, "xlsx")
    assert [v.name for v in cb.variables] == ["V1", "V2", "V3"]
    assert cb.variables[0].label == "현재 활동 예술분야"
    assert cb.variables[0].codes == {"1": "문학", "2": "미술"}
    assert not cb.variables[1].is_coded


def test_numbered_code_sheet_item_lists():
    """외래관광객조사 2017·2018 코드표 시트: 항목번호 칸에 '164~193, 211~213', '409, 410' (2026-12-18)."""
    from mcst_stat_mcp.local.codebook import number_list

    assert number_list("164~166, 211~212") == [164, 165, 166, 211, 212]
    assert number_list("409, 410") == [409, 410]
    assert number_list("39~41\n119,120") == [39, 40, 41, 119, 120]
    assert number_list("12.0") == [12]
    assert number_list("Q1~Q3") is None


def test_header_row_with_numbered_codebook(tmp_path):
    """데이터 첫 줄이 머리글(Q1, WT …)인데 항목정의서는 번호 서식(V1…)이면 머리글을 건너뛰고 V번호로 붙인다."""
    from mcst_stat_mcp.local.datafile import sniff

    path = tmp_path / "data.txt"
    path.write_text("Q1\tQ2A1\tWT\n1\t2\t1.5\n3\t\t0.7\n", encoding="cp949")
    layout = sniff(path, ["V1", "V2", "V3"])
    assert layout.has_header and layout.rename and layout.columns == ["V1", "V2", "V3"]
    path.write_text("1\t2\t1.5\n3\t4\t0.7\n", encoding="cp949")
    layout = sniff(path, ["V1", "V2", "V3"])
    assert not layout.has_header and not layout.rename


def test_weight_label_with_space():
    from mcst_stat_mcp.local.codebook import Variable
    from mcst_stat_mcp.local.store import detect_weight

    vs = [Variable("F1", "성별"), Variable("F293", "가중 변수")]
    assert detect_weight(vs, {"f1", "f293"}) == "F293"


def test_overall_weight_preferred_over_quarterly():
    from mcst_stat_mcp.local.codebook import Variable
    from mcst_stat_mcp.local.store import detect_weight

    vs = [Variable("weight1", "1분기 가중치"), Variable("weight2", "2분기 가중치"), Variable("weight", "1~4분기 전체 가중치")]
    assert detect_weight(vs, {"weight1", "weight2", "weight"}) == "weight"
    assert detect_weight([Variable("P357", "WT2")], {"p357"}) == "P357"
