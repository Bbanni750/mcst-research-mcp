"""항목정의서가 코드를 '다른 곳 참고'로 적은 서식 테스트(국민여행·국민여가활동·국민문화예술활동조사, 2026-12-22 확인).

값은 모두 임의의 가짜 값이다(실제 통계 아님).
"""

from __future__ import annotations

from openpyxl import Workbook

from mcst_stat_mcp.config import LocalSettings
from mcst_stat_mcp.local import codebook
from mcst_stat_mcp.local.store import LocalStore

MAIN = ["연번", "변수명", "변수설명", "데이터형태"]
CODES = ["연번", "변수명", "변수설명", "코드", "코드값 설명"]
VARS = [("ID", "응답자ID", "숫자형"), ("WT", "가중치", "숫자형")]


def _book(path, variables, codes, extra=()):
    wb = Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(MAIN)
    for i, v in enumerate([*VARS, *variables], 1):
        ws.append([i, *v])
    cs = wb.create_sheet("코드")
    cs.append(CODES)
    for row in codes:
        cs.append(row)
    for title, rows in extra:
        sheet = wb.create_sheet(title)
        for row in rows:
            sheet.append(row)
    wb.save(path)
    return path


def _read(path):
    return codebook.read_codebook(path, "xlsx").by_name()


def test_same_as_other_variable(tmp_path):
    cb = _read(_book(
        tmp_path / "a.xlsx",
        [("Q1", "숙박시설", "코드형"), ("Q2", "숙박시설(2회)", "코드형")],
        [[3, "Q1", "숙박시설", 1, "호텔"], [None, None, None, 2, "민박"], [4, "Q2", "숙박시설(2회)", None, "※ Q1와 동일"]],
    ))
    assert cb["Q2".casefold()].codes == {"1": "호텔", "2": "민박"}


def test_numbered_reference_and_wrong_number(tmp_path):
    ref = ("코드참조번호", [
        ["코드참조번호", "문항", "코드", "코드값"],
        [1, "문1.여가 만족도", 1, "가"], [None, None, 2, "나"],
        [2, "문5.생활 만족도", 1, "불만족"], [None, None, 2, "만족"],
    ])
    cb = _read(_book(
        tmp_path / "a.xlsx",
        [("Q1", "문1.여가 만족도", "코드형"), ("Q5", "문5.생활 만족도", "코드형"), ("Q9", "문9.그 밖", "코드형")],
        [[3, "Q1", "문1.여가 만족도", None, "[코드북 시트 참조]_1"],
         [4, "Q5", "문5.생활 만족도", None, "[코드북 시트 참조]_1"],  # 원본 오기: 문5는 2번 표
         [5, "Q9", "문9.그 밖", None, "[코드북 시트 참조]_1"]],  # 어느 표에도 없는 문항이면 적힌 번호를 따른다
        [ref],
    ))
    assert cb["q1"].codes["1"] == "가"
    assert cb["q5"].codes == {"1": "불만족", "2": "만족"}
    assert cb["q9"].codes["1"] == "가"


def test_region_and_country_reference(tmp_path):
    region = ("시도 및 시군구 코드", [
        ["시도 코드", "시도명", "시군구명", "시군구 코드"],
        [11, "서울", None, None], [11, "서울", "종로구", 10], [26, "부산", "중구", 110],
    ])
    country = ("국가 코드", [["국가명", "국가코드"], ["가나라", 1], ["다라국", 2]])
    cb = _read(_book(
        tmp_path / "a.xlsx",
        [("R", "방문 지역", "코드형"), ("C", "방문 국가", "코드형")],
        [[3, "R", "방문 지역", None, "※ 시도 및 시군구 코드 참고"], [4, "C", "방문 국가", None, "※ 국가 코드 시트 참고"]],
        [region, country],
    ))
    assert cb["r"].codes["11010"] == "서울 종로구"
    assert cb["r"].codes["26110"] == "부산 중구"
    assert cb["r"].codes["11000"] == "서울"
    assert cb["c"].codes == {"1": "가나라", "2": "다라국"}


def test_unknown_reference_is_left_alone(tmp_path):
    cb = _read(_book(
        tmp_path / "a.xlsx",
        [("Q1", "무엇", "코드형"), ("Q2", "성별", "코드형")],
        [[3, "Q1", "무엇", None, "※ 별도 문서 참고"], [4, "Q2", "성별", 1, "남"], [None, None, None, 2, "여"]],
    ))
    assert cb["q1"].codes == {}
    assert cb["q2"].codes == {"1": "남", "2": "여"}


def test_wrong_reference_is_dropped_at_load(tmp_path):
    """참조가 가리킨 코드표가 데이터 값과 맞지 않으면 코드명을 붙이지 않고 경고한다."""
    root = tmp_path / "mcst-data" / "가짜조사(전체)_2024"
    root.mkdir(parents=True)
    _book(
        root / "가짜조사_2024_항목정의서.xlsx",
        [("Q1", "숙박시설", "코드형"), ("Q2", "방문 지역", "코드형"), ("Q3", "숙박시설(2회)", "코드형")],
        [[3, "Q1", "숙박시설", 1, "호텔"], [None, None, None, 2, "민박"],
         [4, "Q2", "방문 지역", None, "※ Q1와 동일"], [5, "Q3", "숙박시설(2회)", None, "※ Q1와 동일"]],
    )
    lines = ["ID\tWT\tQ1\tQ2\tQ3"] + [f"{i}\t1.0\t{i % 2 + 1}\t{11000 + i % 5}\t{i % 2 + 1}" for i in range(1, 31)]
    (root / "가짜조사_2024_데이터.txt").write_bytes("\r\n".join(lines).encode("cp949"))
    store = LocalStore(LocalSettings(data_dir=tmp_path / "mcst-data", db_path=tmp_path / "db" / "local.duckdb"))
    store.load()
    info = store.describe("가짜조사-2024")
    by = {v["name"]: v for v in info["variables"]}
    assert by["Q2"]["code_count"] == 0
    assert by["Q3"]["code_count"] == 2
    assert any("Q2" in w for w in info["dataset"]["warnings"])


def _vars(*pairs):
    return [codebook.Variable(name=n, label=lab) for n, lab in pairs]


def test_shifted_question_numbers_are_aligned():
    vs = _vars(("Q1", "문1"), ("Q2", "문2.학력"), ("Q2_1", "문2-1"), ("Q3", "문3.혼인"), ("Q4", "문4.나이"),
               ("Q4_1", "가"), ("Q4_2", "나"), ("Q4_3", "다"), ("Q4_4", "라"))
    cols = ["Q1", "Q3", "Q3_1", "Q4", "Q5", "Q5_1", "Q5_2", "Q5_3", "Q5_4", "WT"]
    notes = codebook.align_question_numbers(vs, cols)
    assert [v.name for v in vs] == ["Q1", "Q3", "Q3_1", "Q4", "Q5", "Q5_1", "Q5_2", "Q5_3", "Q5_4"]
    assert "Q2~Q4" in notes[0]


def test_partly_missing_questions_are_not_shifted():
    vs = _vars(*[(f"Q{i}", f"문{i}") for i in range(1, 9)])
    before = [v.name for v in vs]
    assert codebook.align_question_numbers(vs, ["Q1", "Q2", "Q9"]) == []
    assert [v.name for v in vs] == before


def test_single_misnumbered_question():
    vs = _vars(("Q22", "문22. 학력"), ("Q24", "문23. 혼인상태"), ("Q25", "문25. 장애"))
    notes = codebook.align_question_numbers(vs, ["Q22", "Q23", "Q24", "Q25"])
    assert [v.name for v in vs] == ["Q22", "Q23", "Q25"]
    assert len(notes) == 1


def test_query_notes_values_missing_from_code_table(tmp_path):
    root = tmp_path / "mcst-data" / "가짜조사(전체)_2024"
    root.mkdir(parents=True)
    _book(root / "가짜조사_2024_항목정의서.xlsx", [("Q1", "만족도", "코드형")],
          [[3, "Q1", "만족도", 1, "불만족"], [None, None, None, 2, "만족"]])
    lines = ["ID\tWT\tQ1"] + [f"{i}\t1.0\t{9 if i % 3 == 0 else i % 2 + 1}" for i in range(1, 121)]
    (root / "가짜조사_2024_데이터.txt").write_bytes("\r\n".join(lines).encode("cp949"))
    store = LocalStore(LocalSettings(data_dir=tmp_path / "mcst-data", db_path=tmp_path / "db" / "local.duckdb"))
    store.load()
    notes = store.query("가짜조사-2024", "Q1")["notes"]
    assert any("33%" in n and "코드 9" in n for n in notes)


def _sheets(path, **sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    wb.save(path)
    return path


def test_two_name_columns(tmp_path):
    """'연번 | 변수명 | 변수명'(근로자휴가조사 2025): 영문 이름이 든 쪽이 변수명."""
    cb = _read(_sheets(tmp_path / "a.xlsx", 항목정의서=[
        ["연번", "변수명", "변수명", "데이터타입"], [1, "응답자ID", "ID", "숫자형"], [2, "업종", "L_IND", "코드형"]]))
    assert cb["l_ind"].label == "업종"


def test_swapped_name_and_label(tmp_path):
    """머리글과 내용이 서로 바뀐 파일(장애인생활체육조사 2022)."""
    cb = _read(_sheets(
        tmp_path / "a.xlsx",
        항목정의서=[["항목ID", "항목명", "변수명", "데이터타입"], [1, "SQ1", "성별", "코드형"], [2, "SQ2", "연령", "숫자형"], [3, "wt", "가중치", "숫자형"]],
        코드정의서=[["항목ID", "항목명", "변수명", "코드값", "코드명"], [1, "SQ1", "성별", 1, "남자"], [None, None, None, 2, "여자"]],
    ))
    assert cb["sq1"].label == "성별"
    assert cb["sq1"].codes == {"1": "남자", "2": "여자"}


def test_code_sheet_linked_by_number(tmp_path):
    """코드 시트에 변수명 없이 항목번호만 있음(장애인생활체육조사 2020). 항목명이 다르면 붙이지 않는다."""
    cb = _read(_sheets(
        tmp_path / "a.xlsx",
        항목정의서=[["항목번호", "항목명", "변수명", "데이터타입"], [1, "아이디", "ID", "숫자형"], [2, "성별", "SEX", "코드형"], [3, "지역", "LOC", "코드형"]],
        코드북=[["항목번호", "항목명", "코드값", "코드명"], [2, "성별", 1, "남자"], [None, None, 2, "여자"], [3, "다른 문항", 1, "가"]],
    ))
    assert cb["sex"].codes == {"1": "남자", "2": "여자"}
    assert cb["loc"].codes == {}


def test_list_with_range(tmp_path):
    cb = _read(_book(tmp_path / "a.xlsx", [(n, n, "코드형") for n in ("B3_1", "B3_2", "B3_3", "B3_97")],
                     [[3, "B3_1~B3_3, B3_97", "시설", 1, "1순위"], [None, None, None, 2, "2순위"]]))
    assert all(cb[n].codes == {"1": "1순위", "2": "2순위"} for n in ("b3_1", "b3_2", "b3_3", "b3_97"))


def test_misnamed_weight():
    vs = _vars(("Q1", "성별"), ("WTB2", "가중치_근로자2"))
    assert codebook.align_question_numbers(vs, ["Q1", "WTB"])
    assert vs[1].name == "WTB"


def _fake_store(tmp_path, variables, codes, lines, cautions=None):
    data = tmp_path / "mcst-data"
    root = data / "가짜조사(전체)_2024"
    root.mkdir(parents=True)
    _book(root / "가짜조사_2024_항목정의서.xlsx", variables, codes)
    (root / "가짜조사_2024_데이터.txt").write_bytes("\r\n".join(lines).encode("cp949"))
    if cautions:
        _sheets(data / "주의사항.xlsx", 주의사항=[["원천데이터 주의사항"], ["데이터셋", "변수", "주의 문구", "근거"], *cautions])
    return LocalStore(LocalSettings(data_dir=data, db_path=tmp_path / "db" / "local.duckdb"))


SCALE = [[3, "Q1", "만족도", 1, "불만족"], [None, None, None, 2, "보통"], [None, None, None, 3, "만족"], [None, None, None, 8, "모름"]]


def test_text_variable_is_a_distribution(tmp_path):
    lines = ["ID\tWT\tA3"] + [f"{i}\t1.0\t{'강원' if i % 2 else '서울'}" for i in range(1, 41)]
    store = _fake_store(tmp_path, [("A3", "지역", "문자형")], [], lines)
    store.load()
    out = store.query("가짜조사-2024", "A3")
    assert out["stat"] == "distribution"
    assert {c["code"]: c["percent"] for c in out["results"][0]["categories"]} == {"강원": 50.0, "서울": 50.0}


def test_cautions_are_shown_where_they_apply(tmp_path):
    lines = ["ID\tWT\tQ1\tQ2"] + [f"{i}\t1.0\t{i % 3 + 1}\t{i % 3 + 1}" for i in range(1, 61)]
    store = _fake_store(
        tmp_path, [("Q1", "만족도", "코드형"), ("Q2", "다른 만족도", "코드형")],
        [*SCALE, [4, "Q2", "다른 만족도", 1, "가"], [None, None, None, 2, "나"], [None, None, None, 3, "다"]], lines,
        [["가짜조사-*", None, "전체 주의", "시험"], ["가짜조사-2024조사", "Q2, Q3", "Q2만 주의", ""], ["없는조사-2020", "", "맞는 데이터 없음", ""]],
    )
    report = store.load()
    assert report["cautions"]["count"] == 3
    assert report["cautions"]["unmatched"] == ["없는조사-2020"]
    assert "unrecognized_files" not in report
    assert store.query("가짜조사-2024", "Q1")["cautions"] == ["전체 주의"]
    both = ["전체 주의", "[Q2, Q3] Q2만 주의"]
    assert store.query("가짜조사-2024", "Q2")["cautions"] == both
    assert store.query("가짜조사-2024", "Q1", group_by=["Q2"])["cautions"] == both
    assert store.query("가짜조사-2024", "Q1", filters={"Q2": ["1"]})["cautions"] == both
    assert store.describe("가짜조사-2024")["cautions"] == both
    assert store.list_datasets()["datasets"][0]["caution_count"] == 2
    assert store.list_datasets("가짜")["datasets"][0]["cautions"] == both
    # 원격 서버 결과에도 남는다
    from mcst_stat_mcp.remote import protect_listing, protect_query
    assert protect_query(store.query("가짜조사-2024", "Q2"), 5)["cautions"] == both
    assert protect_listing(store.describe("가짜조사-2024"))["cautions"] == both
    # 엑셀 파일을 못 받고 DB만 받은 사람, 파일이 망가진 경우에도 DB의 내용을 지우지 않는다
    (tmp_path / "mcst-data" / "주의사항.xlsx").write_bytes(b"broken")
    assert "error" in store.load()["cautions"]
    (tmp_path / "mcst-data" / "주의사항.xlsx").unlink()
    store.load()
    assert store.query("가짜조사-2024", "Q2")["cautions"] == both


def test_old_database_without_cautions(tmp_path):
    import duckdb

    lines = ["ID\tWT\tQ1"] + [f"{i}\t1.0\t{i % 3 + 1}" for i in range(1, 41)]
    store = _fake_store(tmp_path, [("Q1", "만족도", "코드형")], SCALE, lines)
    store.load()
    con = duckdb.connect(str(tmp_path / "db" / "local.duckdb"))
    con.execute("DROP TABLE _cautions")
    con.close()
    assert store.query("가짜조사-2024", "Q1")["cautions"] is None
    assert store.list_datasets()["count"] == 1


def test_scale_mean_and_undocumented_code(tmp_path):
    """코드형 평균은 점수만 쓰고 모름(8)·코드표에 없는 값(9)은 뺀다. 9는 exclude_codes로도 뺄 수 있다."""
    vals = [1, 2, 3, 3, 8, 9]
    lines = ["ID\tWT\tQ1"] + [f"{i}\t1.0\t{vals[i % 6]}" for i in range(60)]
    store = _fake_store(tmp_path, [("Q1", "만족도", "코드형")], SCALE, lines)
    store.load()
    out = store.query("가짜조사-2024", "Q1", stat="mean")
    assert out["results"][0]["mean"] == 2.25
    assert out["results"][0]["n"] == 40
    dist = store.query("가짜조사-2024", "Q1", exclude_codes=["9", "모름"])
    assert [c["code"] for c in dist["results"][0]["categories"]] == ["1", "2", "3"]


def test_mean_of_amounts_with_bracket_codes(tmp_path):
    """코드표는 구간인데 값은 금액인 변수는 코드표 값으로 좁히지 않는다."""
    lines = ["ID\tWT\tQ1"] + [f"{i}\t1.0\t{200 if i % 2 else 400}" for i in range(1, 41)]
    store = _fake_store(tmp_path, [("Q1", "소득", "코드형")], SCALE, lines)
    store.load()
    assert store.query("가짜조사-2024", "Q1", stat="mean")["results"][0]["mean"] == 300


def test_known_label_error_fixed_only_when_wrong():
    """예술인실태조사 2024 권역: 틀린 정의서일 때만 바로잡고, 고쳐진 정의서나 다른 연도는 그대로 둔다."""
    wrong, right = codebook.KNOWN_LABEL_ERRORS[("예술인실태조사-2024조사", "BAN02")]

    def var(codes):
        return codebook.Variable(name="BAN02", label="[통계]권역", codes=dict(codes))

    v = var(wrong)
    notes = codebook.fix_known_labels("예술인실태조사-2024조사", [v])
    assert v.codes == right and v.codes["2"] == "경상권" and len(notes) == 1
    v = var(right)
    assert codebook.fix_known_labels("예술인실태조사-2024조사", [v]) == [] and v.codes == right
    v = var(wrong)
    assert codebook.fix_known_labels("예술인실태조사-2021조사", [v]) == [] and v.codes == wrong
    assert codebook.label_fix_mark("예술인실태조사-2024조사") and codebook.label_fix_mark("예술인실태조사-2021조사") == ""
