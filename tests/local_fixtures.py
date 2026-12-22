"""로컬 원천데이터 테스트용 가짜 MDSS 파일을 만든다(구조만 흉내 낸 가짜 값, 실제 통계 아님)."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

NEW_BASE = "1. 테스트조사_시설(2024 기준)"
OLD_BASE = "테스트조사_2019"

Q1_CODES = {1: "매우 불만족", 2: "불만족", 3: "보통", 4: "만족", 5: "매우 만족", 9: "모름"}


def respondents() -> list[dict]:
    rows = []
    for i in range(1, 41):
        rows.append({
            "ID": i,
            "WT": 1.0 + (i % 4) * 0.5,
            "SQ1": 1 if i % 2 else 2,
            "AREA": (i % 3) + 1,
            "Q1": 9 if i in (7, 14) else (i % 5) + 1,
            "AGE": 999 if i == 40 else 20 + i,
            "NOTE": "응답" if i % 2 else "확인",
        })
    return rows


def write_new_codebook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "항목정의서"
    ws.append(["테스트조사 항목정의서 (가짜)"])
    ws.append([])
    ws.append(["항목ID", "항목명", "변수명", "형태", "코드값", "코드명"])
    ws.append([1, "응답ID", "ID", "숫자형", None, None])
    ws.append([2, "가중치", "WT", "숫자형", None, None])
    ws.append([3, "성별", "SQ1", "코드형", 1, "남자"])
    ws.append([None, None, None, None, 2, "여자"])
    ws.merge_cells(start_row=6, start_column=2, end_row=7, end_column=2)
    ws.append([4, "지역", "AREA", "코드형", 1, "서울"])
    ws.append([None, None, None, None, 2, "부산"])
    ws.append([None, None, None, None, 3, "기타"])
    first = True
    for code, label in Q1_CODES.items():
        if first:
            ws.append([5, "전반적 만족도", "Q1", "코드형", code, label])
            first = False
        else:
            ws.append([None, None, None, None, code, label])
    ws.append([6, "연령", "AGE", "숫자형", 999, "무응답"])
    wb.save(path)


def write_new_data(path: Path, rows: list[dict] | None = None) -> None:
    rows = rows or respondents()
    cols = ["ID", "WT", "SQ1", "AREA", "Q1", "AGE", "NOTE"]
    lines = ["\t".join(cols)]
    lines += ["\t".join(str(r[c]) for c in cols) for r in rows]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("cp949"))


def write_old_codebook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["변수명", "문항", "보기"])
    ws.append(["V1", "여가 만족 여부", "1) 예 2) 아니오"])
    ws.append(["V2", "하루 여가시간", None])
    ws.append(["W", "최종 가중치", None])
    wb.save(path)


OLD_ROWS = [(1, 2.5, 1.0), (2, 3.0, 2.0), (1, 4.0, 1.0), (1, 1.5, 3.0), (2, 2.0, 1.0)]


def write_old_data(path: Path) -> None:
    text = "\n".join(f"{a},{b},{c}" for a, b, c in OLD_ROWS) + "\n"
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))


def build_data_dir(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    write_new_codebook(root / f"{NEW_BASE}_항목정의서.xlsx")
    write_new_data(root / f"{NEW_BASE}_데이터.txt")
    old = root / "옛자료"
    old.mkdir(exist_ok=True)
    write_old_codebook(old / f"{OLD_BASE}_항목정의서.xlsx_1622684687963.upload")
    write_old_data(old / f"{OLD_BASE}_데이터.txt_1622684786660.upload")
    write_old_codebook(root / "다른조사_2020_항목정의서.xlsx")  # 짝 없음
    (root / "desktop.ini").write_text("x", encoding="utf-8")
    return root
