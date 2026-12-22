"""데이터셋 연도 = 기준연도 규칙과, 이름이 바뀐 옛 데이터셋 정리.

실제 MDSS 파일 이름(2026-12-12, 공연예술조사 2017~2025)을 흉내 낸 가짜 파일만 쓴다.
"""

from __future__ import annotations

import pytest
from local_fixtures import write_new_codebook, write_new_data

from mcst_stat_mcp.config import LocalSettings
from mcst_stat_mcp.local import files
from mcst_stat_mcp.local.store import LocalStore


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("공연예술조사_공연장_2024(2023기준)", ("2023", "2024", "basis")),
        ("공연예술조사_공연시설(2024 기준)", ("2024", None, "basis")),
        ("공연예술조사_공연단체_2018(2017년 기준)", ("2017", "2018", "basis")),
        ("공연예술조사_공연장_2017", ("2017", None, "name")),
        ("국민여가활동조사_2019", ("2019", None, "name")),
        ("테스트조사_시설", (None, None, "none")),
    ],
)
def test_parse_years(text, expected):
    assert files.parse_years(text) == expected


def test_describe_base_uses_basis_year():
    assert files.describe_base("공연예술조사_공연장_2024(2023기준)") == ("공연예술조사", "공연장", "2023")
    assert files.describe_base("2. 공연예술조사_공연단체(2024 기준)") == ("공연예술조사", "공연단체", "2024")


def _put_pair(folder, base):
    folder.mkdir(parents=True, exist_ok=True)
    write_new_codebook(folder / f"{base}_항목정의서.xlsx")
    write_new_data(folder / f"{base}_데이터.txt")


def test_survey_year_and_basis_year_no_longer_collide(tmp_path):
    """'2025년 조사(2024 기준)'와 '2024년 조사(2023 기준)'가 둘 다 '2024'가 되던 문제."""
    _put_pair(tmp_path / "a", "2. 공연예술조사_공연단체(2024 기준)")
    _put_pair(tmp_path / "b", "공연예술조사_공연단체_2024(2023기준)")
    _put_pair(tmp_path / "c", "공연예술조사_공연단체_2018(2017기준)")
    _put_pair(tmp_path / "d", "공연예술조사_공연단체_2017")
    pairs, _ = files.pair_files(files.scan_folder(tmp_path))
    by_id = {p.dataset_id: p for p in pairs}
    assert set(by_id) == {
        "공연예술조사-공연단체-2017", "공연예술조사-공연단체-2023", "공연예술조사-공연단체-2024",
        "공연예술조사-공연단체-2017조사",
    }
    assert by_id["공연예술조사-공연단체-2023"].survey_year == "2024"
    assert by_id["공연예술조사-공연단체-2024"].survey_year is None
    assert not by_id["공연예술조사-공연단체-2023"].notes
    # 같은 조사·구분에 '기준' 표시 파일이 있으면, 표시 없는 '2017'은 조사연도로 보고 기준연도는 비운다
    old = by_id["공연예술조사-공연단체-2017조사"]
    assert (old.year, old.survey_year, old.year_basis) == (None, "2017", "survey")
    assert any("조사연도" in n for n in old.notes)


def test_name_year_kept_when_series_has_no_basis_marks(tmp_path):
    _put_pair(tmp_path / "a", "국민여가활동조사_2019")
    _put_pair(tmp_path / "b", "국민여가활동조사_2022")
    pairs, _ = files.pair_files(files.scan_folder(tmp_path))
    by_id = {p.dataset_id: p for p in pairs}
    assert set(by_id) == {"국민여가활동조사-2019", "국민여가활동조사-2022"}
    p = by_id["국민여가활동조사-2019"]
    assert (p.year, p.year_basis) == ("2019", "name")
    assert any("기준" in n for n in p.notes)


def test_load_reports_survey_year_and_removes_stale_datasets(tmp_path):
    data = tmp_path / "mcst-data"
    _put_pair(data / "x", "공연예술조사_공연장_2024(2023기준)")
    store = LocalStore(LocalSettings(data_dir=data, db_path=tmp_path / "db" / "local.duckdb"))
    first = store.load()
    entry = first["datasets"][0]
    assert (entry["dataset_id"], entry["year"], entry["survey_year"], entry["status"]) == (
        "공연예술조사-공연장-2023", "2023", "2024", "loaded",
    )

    # 파일을 지우고 다른 데이터셋을 넣으면, 미리보기에서는 뺄 예정만 알리고 실제 적재 때 DB에서 뺀다
    for f in (data / "x").iterdir():
        f.unlink()
    _put_pair(data / "y", "공연예술조사_공연장(2024 기준)")
    preview = store.load(dry_run=True)
    assert preview["will_remove"] == ["공연예술조사-공연장-2023"]
    assert [d["dataset_id"] for d in store.list_datasets(None)["datasets"]] == ["공연예술조사-공연장-2023"]

    done = store.load()
    assert done["removed"] == ["공연예술조사-공연장-2023"]
    assert [d["dataset_id"] for d in store.list_datasets(None)["datasets"]] == ["공연예술조사-공연장-2024"]


def test_subfolder_load_does_not_remove_other_datasets(tmp_path):
    data = tmp_path / "mcst-data"
    _put_pair(data / "x", "공연예술조사_공연장_2024(2023기준)")
    _put_pair(data / "y", "공연예술조사_공연장(2024 기준)")
    store = LocalStore(LocalSettings(data_dir=data, db_path=tmp_path / "db" / "local.duckdb"))
    store.load()
    part = store.load(subfolder="y")
    assert "removed" not in part
    assert len(store.list_datasets(None)["datasets"]) == 2


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        # 2026-12-13 실제 파일 이름(관광산업조사 2024·2025)
        ("(1-1) 관광산업조사_관광진흥법_2025(2024기준)", ("관광산업조사", "관광진흥법", "2024")),
        ("(1-2) 관광산업조사_관광산업특수분류_2025(2024기준)__셈터", ("관광산업조사", "관광산업특수분류", "2024")),
        ("관광산업조사_관광진흥법_2024(2023기준)__0708", ("관광산업조사", "관광진흥법", "2023")),
        ("1-2. 광고산업조사_2020(2019기준)", ("광고산업조사", "", "2019")),
        ("1. 공연예술조사_공연시설(2024 기준)", ("공연예술조사", "공연시설", "2024")),
    ],
)
def test_describe_base_drops_numbering_and_tags(base, expected):
    assert files.describe_base(base) == expected


def test_tagged_codebook_name_pairs_into_clean_id(tmp_path):
    folder = tmp_path / "관광산업조사(관광산업특수분류)_2025"
    folder.mkdir()
    write_new_codebook(folder / "(1-2) 관광산업조사_관광산업특수분류_2025(2024기준)_항목정의서_셈터.xlsx")
    write_new_data(folder / "2. 관광산업조사_관광산업특수분류_2025(2024기준)_데이터.txt")
    pairs, _ = files.pair_files(files.scan_folder(tmp_path))
    assert [p.dataset_id for p in pairs] == ["관광산업조사-관광산업특수분류-2024"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("콘텐츠산업조사(게임 - 제작 및 배급업체)_2023", ("콘텐츠산업조사", "게임-제작 및 배급업체", "2023")),
        ("콘텐츠산업조사(게임-PC방)_2025", ("콘텐츠산업조사", "게임-PC방", "2025")),
        ("광고산업조사(전체)_2019", ("광고산업조사", "", "2019")),
        ("공연예술조사(공연장)_2017", ("공연예술조사", "공연장", "2017")),
        ("a", None),
        ("공연예술조사_2024", None),
    ],
)
def test_parse_folder_name(name, expected):
    assert files.parse_folder_name(name) == expected


def test_folder_name_decides_survey_part_and_survey_year(tmp_path):
    """2026-12-13 콘텐츠산업조사: 해마다 다른 파일 이름을 폴더 이름 '조사명(구분)_조사연도'로 맞춘다."""
    def put(folder, cb, data):
        d = tmp_path / folder
        d.mkdir()
        write_new_codebook(d / cb)
        write_new_data(d / data)

    put("콘텐츠산업조사(게임-PC방)_2023",
        "항목정의서_2023년 콘텐츠산업조사_게임_PC방_2022년 기준.xlsx",
        "원시자료_2023년 콘텐츠산업조사(2022년 기준)(게임 - PC방).txt")
    put("콘텐츠산업조사(게임-PC방)_2025",
        "코드북_2024년 기준 콘텐츠산업조사(컴퓨터 게임방 운영업).xlsx",
        "원시자료_2024년 기준 콘텐츠산업조사(컴퓨터 게임방 운영업).txt")
    put("콘텐츠산업조사(전체)_2021", "콘텐츠산업조사_2021_항목정의서.xlsx", "콘텐츠산업조사_2021_데이터.txt")
    pairs, _ = files.pair_files(files.scan_folder(tmp_path))
    by_id = {p.dataset_id: p for p in pairs}
    assert set(by_id) == {"콘텐츠산업조사-게임-PC방-2022", "콘텐츠산업조사-게임-PC방-2024", "콘텐츠산업조사-2021조사"}
    assert by_id["콘텐츠산업조사-게임-PC방-2022"].survey_year == "2023"
    assert by_id["콘텐츠산업조사-게임-PC방-2024"].survey_year == "2025"
    old = by_id["콘텐츠산업조사-2021조사"]
    assert (old.year, old.survey_year, old.year_basis) == (None, "2021", "survey")
    assert any("폴더 이름" in n for n in old.notes)

