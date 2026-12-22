"""데이터셋별 주의사항(데이터 폴더의 '주의사항.xlsx')을 읽는다(2026-12-22 사용자 요청).

사용자가 엑셀에서 직접 고칠 수 있게 파일로 두고, 적재할 때 DB에 옮겨 DB만 받은 사람에게도 보이게 한다.
열: 데이터셋 | 변수 | 주의 문구 | 근거. 데이터셋에는 '국민여행조사-*'처럼 별표를 쓸 수 있고, 변수를 비우면 데이터셋 전체에 해당한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from openpyxl import load_workbook

CAUTION_FILE = "주의사항.xlsx"
_COLUMNS = ("데이터셋", "변수", "주의 문구")


class CautionError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류(한국어)."""


@dataclass(frozen=True)
class Caution:
    pattern: str
    variables: tuple[str, ...]  # 비어 있으면 데이터셋 전체
    text: str

    def covers(self, dataset_id: str) -> bool:
        # '['는 fnmatch의 특수 문자라 이름에 있으면 글자 그대로 보게 한다
        return fnmatchcase(dataset_id.casefold(), self.pattern.casefold().replace("[", "[[]"))

    def about(self, names: set[str]) -> bool:
        """names: 이번 집계에 쓴 변수명(소문자)."""
        return not self.variables or any(v.casefold() in names for v in self.variables)

    def public(self) -> str:
        if not self.variables:
            return self.text
        more = len(self.variables) - 5
        return f"[{', '.join(self.variables[:5])}{f' 외 {more}개' if more > 0 else ''}] {self.text}"


def split_variables(text: str) -> tuple[str, ...]:
    return tuple(v for v in re.split(r"[,\s]+", text or "") if v)


def read_cautions(path: Path) -> list[Caution]:
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise CautionError(f"{CAUTION_FILE}을 열지 못했습니다({type(e).__name__}). 엑셀에서 열려 있으면 닫고 다시 시도하세요.") from None
    try:
        rows = [["" if c is None else str(c).strip() for c in row] for row in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()
    head = next((i for i, row in enumerate(rows) if all(c in row for c in _COLUMNS)), None)
    if head is None:
        raise CautionError(f"{CAUTION_FILE}에서 머리글({' | '.join(_COLUMNS)})을 찾지 못했습니다.")
    at = [rows[head].index(c) for c in _COLUMNS]
    out = []
    for row in rows[head + 1:]:
        dataset, variables, text = (row[j] if j < len(row) else "" for j in at)
        if dataset and text:
            out.append(Caution(dataset, split_variables(variables), text))
    return out
