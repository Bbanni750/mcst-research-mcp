"""항목정의서(xlsx/xls)를 읽어 변수 목록과 코드표를 만든다.

항목정의서의 열 이름은 조사·연도마다 조금씩 다를 수 있어 고정하지 않는다.
첫 30행 안에서 '변수명'과 다른 역할(항목명·코드값·코드명·형태)이 함께 있는 행을 머리글로 보고,
그 아래 행을 읽는다. 병합 셀이나 빈 칸은 위 행의 변수에 이어지는 코드 행으로 본다.
MDSS Open API 항목조회 응답(항목ID·항목명·변수명·코드값·코드명)과 같은 구성을 기준으로 삼았다.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .coderefs import RefTables, looks_like_ref

HEADER_SCAN_ROWS = 30

# 정확히 같을 때의 역할 (공백·기호를 지운 소문자로 비교)
_EXACT = {
    "var": {"변수명", "변수", "변수id", "variable", "varname", "variablename", "필드명", "컬럼명", "칼럼명"},
    "label": {"항목명", "항목", "문항", "문항내용", "변수설명", "변수라벨", "변수레이블", "레이블", "라벨", "질문", "label", "description", "설명"},
    "code": {"코드값", "코드", "값", "code", "value", "범주값", "응답값"},
    "code_label": {"코드명", "코드내용", "코드설명", "값설명", "값라벨", "보기", "보기내용", "범주명", "응답범주", "valuelabel", "codelabel"},
    "type": {"형태", "유형", "데이터형", "자료형", "데이터유형", "변수유형", "타입", "type"},
    "id": {"항목id", "번호", "순번", "no", "id", "항목번호"},
}


class CodebookError(Exception):
    """항목정의서를 해석하지 못했을 때."""


@dataclass
class Variable:
    name: str
    label: str = ""
    vtype: str = ""  # 항목정의서에 적힌 형태(예: 숫자형, 코드형). 없으면 ''
    order: int = 0
    codes: dict[str, str] = field(default_factory=dict)
    ref: str = ""  # 코드 대신 적힌 참조 문구(예: '※ D_TRA1_1_Q6와 동일')
    derived: bool = False  # 코드표를 참조·공유로 붙였는지(적재할 때 실제 데이터 값과 맞는지 확인한다)
    siblings: dict[str, str] = field(default_factory=dict)  # 같은 문항의 다른 변수에 적힌 보기(적재할 때 필요하면 씀)
    shares: str = ""  # 쌓인 코드북에서 바로 뒤 변수의 코드표를 함께 쓸 때 그 변수명

    @property
    def is_coded(self) -> bool:
        if "코드" in self.vtype or "범주" in self.vtype:
            return True
        if "숫자" in self.vtype or "연속" in self.vtype:
            return False
        return bool(self.codes)


@dataclass
class Codebook:
    variables: list[Variable]
    sheet: str
    header_row: int  # 1부터 센 행 번호
    columns: dict[str, str]  # 역할 → 머리글 글자
    warnings: list[str] = field(default_factory=list)

    def by_name(self) -> dict[str, Variable]:
        return {v.name.casefold(): v for v in self.variables}


def norm_code(value: Any) -> str | None:
    """코드 값을 비교용 문자열로: 1, 1.0, '01', ' 1 ' → '1'. 빈 값은 None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        num = float(text)
    except ValueError:
        return text
    if num.is_integer() and abs(num) < 1e15:
        return str(int(num))
    return text


def _norm_header(text: Any) -> str:
    return re.sub(r"[\s\(\)\[\]\-_./·:]", "", str(text or "")).casefold()


def _role_of(cell: Any) -> str | None:
    h = _norm_header(cell)
    if not h or len(h) > 20:
        return None
    for role, names in _EXACT.items():
        if h in names:
            return role
    if any(w in h for w in ("코드", "값", "보기", "범주")) and any(w in h for w in ("명", "설명", "내용", "라벨", "레이블", "label")):
        return "code_label"
    if "코드" in h or h.endswith("값"):
        return "code"
    if any(w in h for w in ("설명", "라벨", "레이블", "문항", "항목명", "질문")):
        return "label"
    if any(w in h for w in ("변수", "variable", "필드", "컬럼", "칼럼")):
        return "var"
    if any(w in h for w in ("형태", "유형", "타입")):
        return "type"
    return None


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


_INLINE = re.compile(r"(?:^|[\s,;/·|])(\-?\d+)\s*[=:.)]\s*([^,;/|\n]+?)(?=(?:[\s,;/·|]+\-?\d+\s*[=:.)])|$)")


def parse_inline_codes(text: str) -> dict[str, str]:
    """'1=남자, 2=여자' / '1) 예 2) 아니오' 같은 한 칸짜리 코드표를 푼다. 2개 미만이면 빈 dict."""
    found = {m.group(1): m.group(2).strip() for m in _INLINE.finditer(text or "")}
    return found if len(found) >= 2 else {}


_ONE_CODE = re.compile(r"^\s*(\-?\d+)\s*[=:.)]\s*(\S.*)$")


def parse_line_codes(text: str) -> dict[str, str]:
    """줄마다 '11. 관광/휴양'처럼 코드 하나씩 적은 칸을 푼다. 한 줄이라도 다른 꼴이면 빈 dict."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    found = [_ONE_CODE.match(ln) for ln in lines]
    if not lines or not all(found):
        return {}
    return {m.group(1): m.group(2).strip() for m in found if m}


def _read_merges(path: Path, fmt: str) -> dict[str, list[tuple[int, int, int]]]:
    """시트별 세로 병합 범위 (첫 행, 끝 행, 열), 0부터. 읽지 못하면 빈 dict(병합 없이 읽는다)."""
    try:
        if fmt == "xlsx":
            from openpyxl import load_workbook

            with path.open("rb") as fh:
                wb = load_workbook(fh, data_only=True)
                return {
                    ws.title: [(r.min_row - 1, r.max_row - 1, r.min_col - 1) for r in ws.merged_cells.ranges
                               if r.max_row > r.min_row]
                    for ws in wb.worksheets
                }
        import xlrd

        book = xlrd.open_workbook(file_contents=path.read_bytes(), formatting_info=True)
        return {sh.name: [(a, b - 1, c) for a, b, c, _ in sh.merged_cells if b - a > 1] for sh in book.sheets()}
    except Exception:  # 병합 정보는 보조 자료라서 없어도 적재는 계속한다
        return {}


def _fill_merged(rows: list[list[Any]], merges: list[tuple[int, int, int]], col: int) -> list[list[Any]]:
    """한 열의 세로 병합 칸에 첫 칸의 글자를 채운다('1. 예\\n2. 아니오'나 참조 문구 하나를 여러 변수가 함께 쓰는 서식)."""
    out = list(rows)
    for top, bottom, c in merges:
        if c != col or top >= len(rows) or c >= len(rows[top]):
            continue
        value = rows[top][c]
        if not isinstance(value, str) or not value.strip():
            continue
        for i in range(top + 1, min(bottom + 1, len(rows))):
            if c < len(rows[i]) and rows[i][c] in (None, ""):
                row = list(out[i])
                row[c] = value
                out[i] = row
    return out


def _read_rows(path: Path, fmt: str) -> list[tuple[str, list[list[Any]]]]:
    # 옛 MDSS 파일은 이름이 '….xlsx_1622….upload'라서, 확장자를 검사하는 라이브러리에는 파일 객체로 넘긴다.
    if fmt == "xlsx":
        from openpyxl import load_workbook

        with path.open("rb") as fh:
            wb = load_workbook(fh, data_only=True, read_only=False)
            try:
                return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
            finally:
                wb.close()
    if fmt == "xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=path.read_bytes())
        sheets = []
        for sh in book.sheets():
            rows = [sh.row_values(i) for i in range(sh.nrows)]
            sheets.append((sh.name, rows))
        return sheets
    raise CodebookError(f"항목정의서 형식을 읽을 수 없습니다({fmt}). xlsx 또는 xls 파일이어야 합니다.")


def _code_sheet_roles(row: list[Any], roles: dict[str, int]) -> dict[str, int]:
    """'항목번호 | 값 | 항목명 | 코드 | 레이블' 머리글(광고산업조사 2025 '코드북' 시트, 2026-12-13).

    여기서 '값'은 변수명, '코드'가 코드값, '코드' 뒤의 '레이블'이 코드값 설명이다.
    변수명 열이 따로 없고 '값'과 '코드'가 함께 있을 때만 이렇게 읽는다.
    """
    if "var" in roles:
        return roles
    heads = [_norm_header(c) for c in row]
    if "값" not in heads or "코드" not in heads:
        return roles
    code_at = heads.index("코드")
    out = {k: v for k, v in roles.items() if k not in ("code", "code_label")}
    out["var"], out["code"] = heads.index("값"), code_at
    for j in range(code_at + 1, len(heads)):
        if _role_of(row[j]) in ("label", "code_label"):
            out["code_label"] = j
            break
    if out.get("label") == out.get("code_label"):
        out.pop("label")
    return out


BLOCK = "block"  # 역할 표시: 변수 목록과 코드 목록을 옆으로 나란히 적은 서식


def _block_roles(row: list[Any], roles: dict[str, int]) -> dict[str, int]:
    """'변수명 | 변수설명 | 유형(…) | 항목 | 항목설명' 머리글(국민여가활동·국민문화예술활동조사 2022, 2026-12-22).

    '항목'이 코드값, '항목설명'이 코드명이다. '유형(…)'은 데이터 형태가 아니라 문항 세부 이름이다.
    """
    heads = [_norm_header(c) for c in row]
    if not {"변수명", "변수설명", "항목", "항목설명"} <= set(heads):
        return roles
    return {
        "var": heads.index("변수명"), "label": heads.index("변수설명"),
        "code": heads.index("항목"), "code_label": heads.index("항목설명"), BLOCK: -1,
    }


NUMBERED = "numbered"  # 역할 표시: 변수명 열 없이 항목번호로 변수를 가리키는 옛 서식


def _numbered_roles(row: list[Any], roles: dict[str, int]) -> dict[str, int]:
    """'항목번호 | 항목명 | 데이터타입 | 데이터길이'처럼 변수명 열이 없는 옛 서식(예술인실태조사 2006~2015, 2026-12-18).

    데이터파일에는 머리글이 없고 열 순서가 항목번호 순서다. 항목번호를 변수명 'V번호'로 쓴다(코드 시트도 같은 번호).
    """
    if "var" in roles or "id" not in roles or "label" not in roles:
        return roles
    if _norm_header(row[roles["id"]]) != "항목번호":  # 참고표의 '번호'·'순번' 열은 건드리지 않는다
        return roles
    out = dict(roles)
    out["var"] = out.pop("id")
    out[NUMBERED] = -1
    return out


def numbered_name(text: str) -> str:
    code = norm_code(text)
    return f"V{code}" if code and code.isdigit() else text


_NUM_ITEM = re.compile(r"^\s*(\d+)(?:\.0)?\s*(?:~\s*(\d+)(?:\.0)?)?\s*$")


def number_list(text: str) -> list[int] | None:
    """'164~193, 211~213', '409, 410', '39~86\n119,120,121' → 번호 목록. 번호 목록이 아니면 None."""
    parts = [p for p in re.split(r"[,\n]+", text or "") if p.strip()]
    out: list[int] = []
    for p in parts:
        m = _NUM_ITEM.match(p)
        if not m:
            return None
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if b < a or b - a > _RANGE_MAX:
            return None
        out.extend(range(a, b + 1))
    return out or None


def expand_numbered(variables: list[Variable]) -> list[Variable]:
    """번호 서식 코드 시트에서 한 행이 여러 항목번호를 가리키면 항목마다 같은 코드표를 붙인다."""
    out: list[Variable] = []
    for v in variables:
        nums = None if re.fullmatch(r"V\d+", v.name) else number_list(v.name)
        if not nums:
            out.append(v)
            continue
        for n in nums:
            out.append(Variable(name=f"V{n}", label=v.label, vtype=v.vtype, codes=dict(v.codes), ref=v.ref))
    return out


def _fix_name_column(rows: list[list[Any]], i: int, roles: dict[str, int]) -> dict[str, int]:
    """머리글이 잘못되어 변수명 열에 한글 항목명이 들어 있으면 두 열을 바꾼다(2026-12-22).

    - '연번 | 변수명 | 변수명 | 데이터타입': 첫 '변수명'이 항목명(근로자휴가조사 2025)
    - '항목명 | 변수명'의 내용이 서로 바뀜(장애인생활체육조사 2022)
    """
    if "var" not in roles or NUMBERED in roles or BLOCK in roles:
        return roles
    var_at = roles["var"]
    other = roles.get("label")
    if other is None:
        same = [j for j, c in enumerate(rows[i]) if j != var_at and _norm_header(c) == _norm_header(rows[i][var_at])]
        if len(same) != 1:
            return roles
        other = same[0]

    def coded_names(j: int) -> float:
        cells = [t for row in rows[i + 1:] if j < len(row) and (t := _cell_text(row[j]))]
        return sum(bool(_SPLIT_NAME.match(t) and t.isascii()) for t in cells) / len(cells) if cells else 0.0

    if coded_names(other) > 0.8 and coded_names(var_at) < 0.3:
        return {**roles, "var": other, "label": var_at}
    return roles if "label" in roles else {**roles, "label": other}


def _names_by_number(rows: list[list[Any]], idx: int, roles: dict[str, int]) -> dict[str, tuple[str, str]]:
    """변수 목록 시트의 '항목번호' → (변수명, 항목명). 번호 열이 없으면 빈 dict."""
    if not {"id", "var", "label"} <= set(roles) or NUMBERED in roles:
        return {}
    out: dict[str, tuple[str, str]] = {}
    for row in rows[idx + 1:]:
        cells = [_cell_text(row[roles[r]]) if roles[r] < len(row) else "" for r in ("id", "var", "label")]
        if cells[0] and cells[1]:
            out[numbered_name(cells[0]).casefold()] = (cells[1], cells[2])
    return out


def _find_header(rows: list[list[Any]]) -> tuple[int, dict[str, int]] | None:
    best: tuple[int, dict[str, int]] | None = None
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        roles: dict[str, int] = {}
        for j, cell in enumerate(row):
            role = _role_of(cell)
            if role and role not in roles:
                roles[role] = j
        heads = [_norm_header(c) for c in row]
        if "변수" in heads and "변수명" in heads:  # '변수 | 변수명'이면 '변수명'이 항목명이다(국민생활체육조사 2021)
            roles["var"], roles["label"] = heads.index("변수"), heads.index("변수명")
        roles = _code_sheet_roles(row, roles)
        roles = _numbered_roles(row, roles)
        roles = _block_roles(row, roles)
        roles = _fix_name_column(rows, i, roles)
        if "var" in roles and len(roles) >= 2 and (best is None or len(roles) > len(best[1])):
            best = (i, roles)
    return best


def _follows(code: str | None, codes: dict[str, str]) -> bool:
    """코드 번호가 앞 코드들보다 큰 숫자로 이어지는지."""
    try:
        return code is not None and float(code) > max(float(c) for c in codes)
    except ValueError:
        return False


def _parse_blocks(rows: list[list[Any]], header_idx: int, roles: dict[str, int]) -> list[Variable]:
    """변수들(왼쪽)과 코드들(오른쪽)이 나란히 놓인 묶음을 읽는다. 한 묶음의 변수는 같은 코드표를 쓴다.

    새 묶음: 변수설명이 새로 나오는 행. 다만 '…(1순위)', '…(2순위)'처럼 숫자만 다른 설명이 이어지면 같은 묶음이다
    (이미 나온 코드가 다시 나오면 새 묶음).
    """
    variables: list[Variable] = []
    block: list[Variable] = []
    codes: dict[str, str] = {}
    stem = ref = ""
    open_names = True

    def close() -> None:
        for v in block:
            v.codes, v.ref = dict(codes), ref

    def cell(row: list[Any], j: int) -> str:
        return _cell_text(row[j]) if j < len(row) else ""

    for row in rows[header_idx + 1:]:
        name, label = cell(row, roles["var"]), cell(row, roles["label"])
        code = norm_code(row[roles["code"]]) if roles["code"] < len(row) else None
        if not name:
            open_names = False  # 변수 이름이 끝나고 코드만 이어지는 행
        if name:
            new_stem = re.sub(r"\d+", "", label)
            # 설명이 달라도 코드 번호가 앞 행에서 이어지면 같은 묶음(변수 4개와 코드 1~8이 나란히 있는 꼴)
            goes_on = open_names and bool(codes) and _follows(code, codes)
            if not block or (label and not goes_on and (new_stem != stem or code in codes)):
                close()
                block, codes, stem, ref = [], {}, new_stem, ""
                open_names = True
            variables.append(Variable(name=name, label=label or (block[0].label if block else ""), order=len(variables) + 1))
            block.append(variables[-1])
        if code is not None:
            codes[code] = cell(row, roles["code_label"])
        for j in range(roles["label"] + 1, roles["code"]):
            if looks_like_ref(cell(row, j)):
                ref = cell(row, j)
    close()
    return variables


_SPLIT_NAME = re.compile(r"^[A-Za-z]\w*$")


def expand_lists(variables: list[Variable]) -> list[Variable]:
    """'Q4, Q4_M2, Q4_M3'처럼 한 칸에 적은 여러 변수를 나눈다."""
    out: list[Variable] = []
    for v in variables:
        parts = [p.strip() for p in re.split(r"[,\n]+", v.name) if p.strip()]
        if len(parts) < 2 or not all(_SPLIT_NAME.match(p) or _range_names(p) for p in parts):
            out.append(v)
            continue
        out.extend(Variable(name=p, label=v.label, vtype=v.vtype, codes=dict(v.codes), ref=v.ref) for p in parts)
    return out


def _same_question(label: str, other: str) -> bool:
    """같은 문항에서 갈라진 변수인지: 항목명이 비었거나, 숫자 또는 ' - ' 뒤 보기 이름만 다르다."""
    def stem(text: str) -> str:
        return re.sub(r"[\d\s]", "", text)

    if not label or stem(label) == stem(other):
        return True
    return " - " in label and " - " in other and stem(label.rsplit(" - ", 1)[0]) == stem(other.rsplit(" - ", 1)[0])


def _parse_sheet(rows: list[list[Any]], header_idx: int, roles: dict[str, int]) -> tuple[list[Variable], list[str]]:
    if BLOCK in roles:
        return _parse_blocks(rows, header_idx, roles), []
    variables: list[Variable] = []
    warnings: list[str] = []
    current: Variable | None = None
    seen: dict[str, Variable] = {}

    def get(row: list[Any], role: str) -> str:
        j = roles.get(role)
        return _cell_text(row[j]) if j is not None and j < len(row) else ""

    numbered = NUMBERED in roles
    # '변수명 | 설명' 두 칸뿐이고 변수 행 아래에 코드 행('11 | 서울')이 쌓인 코드북(2018·2020 조사)
    stacked = not numbered and not {"code", "code_label", "type"} & set(roles) and "label" in roles
    run: list[Variable] = []  # 쌓인 코드북에서 코드 없이 이어진 변수들
    for row in rows[header_idx + 1:]:
        if not any(_cell_text(c) for c in row):
            continue
        name = get(row, "var")
        if name and numbered:
            name = numbered_name(name)
        if stacked and current is not None and re.fullmatch(r"-?\d+(\.\d+)?", name):
            current.codes[norm_code(name) or name] = get(row, "label")
            last = next((v.label for v in reversed(run) if v.label), "")
            for v in run[:-1]:  # 'Q2A2'·'Q2B2'·…·'Q2E2' 다음에 코드가 한 번만 나오는 서식
                if _same_question(v.label, last):
                    v.shares = current.name
            run = []
            continue
        if name:
            key = name.casefold()
            if numbered and key in seen and get(row, "label") not in ("", seen[key].label):
                # 항목번호가 잘못 적혀 다른 문항과 겹친 행(국민여가활동조사 2016 '81 | 성별'). 항목명으로 맞춘다.
                name = f"{name}?{get(row, 'label')}"
                key = name.casefold()
            if key in seen:
                current = seen[key]
            else:
                current = Variable(name=name, order=len(variables) + 1)
                variables.append(current)
                seen[key] = current
                run.append(current)
            label = get(row, "label")
            if label and not current.label:
                current.label = label
            vtype = get(row, "type")
            if vtype and not current.vtype:
                current.vtype = vtype
        if current is None:
            continue
        code = norm_code(row[roles["code"]]) if "code" in roles and roles["code"] < len(row) else None
        code_label = get(row, "code_label")
        if code is not None:
            current.codes[code] = code_label or current.codes.get(code, "")
        elif code_label:
            inline = parse_inline_codes(code_label)
            if "code" not in roles:  # 코드값 칸이 따로 없는 서식: 줄마다 '11. 관광/휴양'
                lines = parse_line_codes(code_label)
                inline = lines if len(lines) > 1 or not inline else inline
            if not inline and looks_like_ref(code_label) and not current.ref:
                current.ref = code_label
            for k, v in inline.items():
                current.codes.setdefault(norm_code(k) or k, v)

    variables = expand_ranges(expand_lists(variables))
    if numbered:
        variables = expand_numbered(variables)
    for v in variables:
        if not v.label:
            v.label = v.name
    if not variables:
        warnings.append("머리글 아래에 변수 행이 없습니다.")
    return variables, warnings


# 한 행에 여러 변수를 묶어 적은 것: 'SQ1_1 ~ SQ1_3', 'D2_4_1 TO D2_4_3' (2026-12-13 콘텐츠산업조사 게임)
_RANGE = re.compile(r"^\s*([A-Za-z][\w]*?)(\d+)\s*(?:~|\bTO\b|-)\s*\1(\d+)\s*$", re.IGNORECASE)
_RANGE_MAX = 300


_LETTER_RANGE = re.compile(r"^\s*([A-Za-z]\w*?)([A-Za-z])(_?\w*)\s*~\s*\1([A-Za-z])\3\s*$", re.IGNORECASE)


def _range_names(name: str) -> list[str] | None:
    """'Q2_1_1~Q2_1_10', 'Q13a_3~Q13e_3' → 변수명 목록. 범위가 아니면 None."""
    m = _RANGE.match(name) or _RANGE.match(re.sub(r"(~\s*[A-Za-z]+)_(?=\d)", r"\1", name))  # 'Q2_1_1~Q_2_1_10' 오타
    if m:
        start, end = int(m.group(2)), int(m.group(3))
        width = len(m.group(2)) if m.group(2).startswith("0") else 0
        if start < end and end - start < _RANGE_MAX:
            return [f"{m.group(1)}{str(i).zfill(width)}" for i in range(start, end + 1)]
        return None
    m = _LETTER_RANGE.match(name)
    if m and ord(m.group(2)) < ord(m.group(4)):
        return [f"{m.group(1)}{chr(c)}{m.group(3)}" for c in range(ord(m.group(2)), ord(m.group(4)) + 1)]
    return None


def expand_ranges(variables: list[Variable]) -> list[Variable]:
    """'SQ3_0_1 TO SQ3_0_4' 같은 범위 변수를 SQ3_0_1 … SQ3_0_4로 나눈다. 항목명·형태·코드표는 똑같이 붙인다."""
    names = {v.name.casefold() for v in variables}
    out: list[Variable] = []
    for v in variables:
        found = _range_names(v.name)
        if not found:
            out.append(v)
            continue
        for name in found:
            if name.casefold() in names:
                continue
            out.append(Variable(name=name, label=v.label, vtype=v.vtype, codes=dict(v.codes), ref=v.ref))
    for i, v in enumerate(out, 1):
        v.order = i
    return out


def _matching_var_column(
    rows: list[list[Any]], header_idx: int, roles: dict[str, int], known: set[str]
) -> dict[str, int]:
    """코드 시트의 '변수명' 칸에 실제로는 항목명이 들어 있으면(머리글과 내용이 바뀜) 변수명이 든 열을 찾아 바꾼다.

    국민여행조사 2019·2020·2022, 국민문화예술교육조사 2022는 '항목명' 열에 변수명이 있다. 국민여행조사(해외) 2018은
    변수명 열의 머리글이 '항목번호'다. 변수 목록 시트의 이름(known)과 가장 많이 맞는 열을 고른다.
    """
    if BLOCK in roles or not known:
        return roles
    body = rows[header_idx + 1:]

    def hits(j: int, numbered: bool = False) -> int:
        cells = {_cell_text(r[j]) for r in body if j < len(r)}
        if numbered:
            cells = {numbered_name(c) for c in cells}
        return sum(1 for c in cells if c and c.casefold() in known)

    now = roles["var"]
    base = hits(now, NUMBERED in roles)
    width = min(max((len(r) for r in body), default=0), 8)
    used = {roles.get("code"), roles.get("code_label"), now}
    best = max((j for j in range(width) if j not in used), key=hits, default=now)
    if hits(best) <= 2 * base or hits(best) < 3:
        return roles
    out = {k: v for k, v in roles.items() if k != NUMBERED}
    out["var"] = best
    if NUMBERED not in roles:
        out["label"] = now
    return out


_MULTI = re.compile(r"_M\d+$", re.IGNORECASE)


def _share_multi_response(variables: list[Variable]) -> None:
    """복수응답 변수 묶음(Q1, Q1_M2, Q1_M3 …)에 보기 코드를 모아 함께 붙인다.

    항목정의서는 변수마다 보기 하나씩만 적지만(Q1=1번 보기, Q1_M2=2번 보기), 데이터는 고른 보기를 앞 변수부터
    채워 넣어 Q1에도 다른 번호가 들어 있다. '_M' 이름이 아닌 묶음(Q281, Q282 …)은 확실하지 않아 siblings에만 두고,
    적재할 때 실제 값에 다른 번호가 있으면 쓴다. 같은 번호에 다른 이름이 있으면(1=예 꼴) 모으지 않는다.
    """
    def key(v: Variable) -> str:
        if _MULTI.search(v.name):
            return "m:" + _MULTI.sub("", v.name).casefold()
        return ""

    bases = {key(v)[2:] for v in variables if key(v)}
    groups: dict[str, list[Variable]] = {}
    for v in variables:
        k = key(v) or ("m:" + v.name.casefold() if v.name.casefold() in bases else "")
        if not k and len(v.codes) == 1 and "_" in v.label:
            k = "l:" + v.label.rsplit("_", 1)[0]
        if k and v.codes:
            groups.setdefault(k, []).append(v)
    for k, group in groups.items():
        if k.startswith("l:") and len(group) < 3:
            continue
        union: dict[str, str] = {}
        firsts = [next(iter(v.codes)) for v in group]
        if len(group) < 2 or len(set(firsts)) != len(group):  # 변수마다 다른 번호일 때만
            continue
        if any(union.setdefault(c, lab) != lab for v in group for c, lab in v.codes.items()):
            continue
        for v in group:
            if k.startswith("m:"):
                v.codes = {**v.codes, **union}
            else:
                v.siblings = union


_QUESTION_NAME = re.compile(r"^([A-Za-z]+)(\d+)(.*)$")


def align_question_numbers(variables: list[Variable], columns: list[str]) -> list[str]:
    """항목정의서의 문항 번호가 데이터와 한 칸 어긋난 경우를 바로잡는다. 바꾼 내용을 문장으로 돌려준다.

    - 뒤쪽 문항이 통째로 밀림(국민문화예술활동조사 2019: 정의서 Q22~Q31 = 데이터 Q23~Q32). 어느 번호부터 +1 하면
      그 뒤의 변수가 모두 데이터에 있을 때만 옮긴다.
    - 한 변수만 밀림(같은 조사 2020: 정의서 Q24 '문23. 혼인상태', 데이터에는 설명 없는 Q23이 있음).
    """
    have = {c.casefold() for c in columns}
    parts = {id(v): m for v in variables if (m := _QUESTION_NAME.match(v.name))}

    def moved(v: Variable, step: int) -> str:
        m = parts[id(v)]
        return f"{m.group(1)}{int(m.group(2)) + step}{m.group(3)}"

    missing = [v for v in variables if v.name.casefold() not in have and id(v) in parts]
    if len(missing) >= 5:
        prefix = parts[id(missing[0])].group(1)
        start = min(int(parts[id(v)].group(2)) for v in missing if parts[id(v)].group(1) == prefix)
        tail = [v for v in variables if id(v) in parts and parts[id(v)].group(1) == prefix
                and int(parts[id(v)].group(2)) >= start]
        if all(moved(v, 1).casefold() in have for v in tail):
            last = max(int(parts[id(v)].group(2)) for v in tail)
            for v in tail:
                v.name = moved(v, 1)
            return [f"항목정의서의 {prefix}{start}~{prefix}{last} 문항이 데이터에는 {prefix}{start + 1}~{prefix}{last + 1}로 "
                    "한 칸 밀려 있어 데이터의 변수명에 맞췄습니다."]
    notes = []
    known = {v.name.casefold() for v in variables}
    # 가중치 변수명만 다른 경우(근로자휴가조사 2025: 정의서 WTB2, 데이터 WTB)
    lost = [v for v in variables if "가중치" in v.label and v.name.casefold() not in have]
    spare = [c for c in columns if re.fullmatch(r"wt\w*", c, re.IGNORECASE) and c.casefold() not in known]
    if len(lost) == 1 and len(spare) == 1:
        notes.append(f"항목정의서의 가중치 변수 {lost[0].name}('{lost[0].label}')이 데이터에 없어, 설명 없는 가중치 열 {spare[0]}에 붙였습니다.")
        lost[0].name = spare[0]
    for v in variables:
        m, asked = parts.get(id(v)), re.match(r"\s*문\s*(\d+)\s*\.", v.label)
        if not m or m.group(3) or not asked or int(asked.group(1)) != int(m.group(2)) - 1:
            continue
        name = moved(v, -1)
        if name.casefold() in have and name.casefold() not in known:
            notes.append(f"항목정의서의 {v.name}('{v.label}')은 문항 번호에 맞춰 데이터의 {name}에 붙였습니다.")
            v.name = name
    return notes


# 항목정의서의 코드명이 데이터와 다른 것으로 확인된 곳: (데이터셋, 변수) → (정의서의 틀린 이름, 바른 이름)
# 예술인실태조사 2024 권역: 거주 시도(DQ2_1_1)와 맞대어 보고, 문화셈터 공표값(STBL-1028115 권역별)과도 맞춰 확인(2026-12-26).
# 2021년 조사는 정의서와 데이터가 같으므로 손대지 않는다.
KNOWN_LABEL_ERRORS: dict[tuple[str, str], tuple[dict[str, str], dict[str, str]]] = {
    ("예술인실태조사-2024조사", "BAN02"): (
        {"1": "서울", "2": "인천/경기", "3": "경상권", "4": "강원/충청권", "5": "광주/전라권"},
        {"1": "서울", "2": "경상권", "3": "광주/전라/제주", "4": "인천/경기", "5": "강원/충청권"},
    ),
}


def label_fix_mark(dataset_id: str) -> str:
    """바로잡은 데이터셋의 지문에 붙이는 표시. 이미 적재한 사람도 이 데이터셋만 다시 읽게 한다."""
    fixes = sorted((v, sorted(right.items())) for (d, v), (_, right) in KNOWN_LABEL_ERRORS.items() if d == dataset_id)
    return "f" + hashlib.sha1(repr(fixes).encode("utf-8")).hexdigest()[:6] if fixes else ""


def fix_known_labels(dataset_id: str, variables: list[Variable]) -> list[str]:
    """확인된 코드명 오류를 바로잡는다. 정의서가 나중에 고쳐졌을 수 있어, 틀린 이름과 똑같을 때만 바꾼다."""
    notes = []
    for v in variables:
        wrong, right = KNOWN_LABEL_ERRORS.get((dataset_id, v.name.upper()), ({}, {}))
        if wrong and v.codes == wrong:
            v.codes = dict(right)
            notes.append(f"항목정의서의 {v.name}('{v.label}') 코드명이 데이터와 달라 바로잡았습니다: "
                         + ", ".join(f"{k}={n}" for k, n in right.items()) + ". 원본 항목정의서와 이름이 다릅니다.")
    return notes


def _pick_main(parsed: list[tuple[Codebook, bool]]) -> Codebook:
    """변수 목록으로 쓸 시트. 이름이 '항목…'인 시트를 먼저 보고(가장 큰 시트의 절반 이상일 때), 없으면 가장 큰 시트."""
    biggest = max(parsed, key=lambda p: len(p[0].variables))[0]
    for cb, _ in parsed:
        if cb is not biggest and "항목" in cb.sheet and len(cb.variables) * 2 >= len(biggest.variables):
            return cb
    return biggest


def read_codebook(path: Path, fmt: str) -> Codebook:
    """항목정의서를 읽는다.

    변수가 가장 많이 나온 시트를 기본(변수 목록)으로 삼고, 코드값 열이 있는 다른 시트의 코드표를
    변수명으로 맞춰 합친다. 실제 MDSS 파일은 '항목정의서' 시트(변수명·변수설명·데이터형태)와
    '코드'·'코드정의서' 시트(변수명·코드·코드값 설명, 병합 셀)로 나뉜 경우가 많다(2026-12-09 확인).
    """
    try:
        sheets = _read_rows(path, fmt)
    except CodebookError:
        raise
    except Exception as e:  # 손상된 파일 등
        raise CodebookError(f"항목정의서 파일을 열지 못했습니다({type(e).__name__}).") from None

    merges = _read_merges(path, fmt)
    raw: dict[str, tuple[list[list[Any]], int, dict[str, int]]] = {}
    parsed: list[tuple[Codebook, bool]] = []  # (시트 결과, 코드 열이 있는지)
    seen_headers: list[str] = []
    for title, rows in sheets:
        found = _find_header(rows)
        if not found:
            if rows:
                seen_headers.append(f"{title}: " + ", ".join(_cell_text(c) for c in rows[0][:8] if _cell_text(c)))
            continue
        idx, roles = found
        if "code_label" in roles:
            rows = _fill_merged(rows, merges.get(title, []), roles["code_label"])
        raw[title] = (rows, idx, roles)
        variables, warnings = _parse_sheet(rows, idx, roles)
        header = rows[idx]
        cb = Codebook(
            variables=variables,
            sheet=title,
            header_row=idx + 1,
            columns={role: _cell_text(header[j]) for role, j in roles.items() if j >= 0},
            warnings=warnings,
        )
        parsed.append((cb, "code" in roles or "code_label" in roles or any(v.codes for v in variables)))

    if not parsed or not max(len(cb.variables) for cb, _ in parsed):
        hint = "; ".join(seen_headers[:3])
        raise CodebookError(
            "항목정의서에서 '변수명' 열이 있는 머리글 행을 찾지 못했습니다."
            + (f" 첫 행: {hint}" if hint else "")
        )

    best = _pick_main(parsed)
    best_has_codes = next(has for cb, has in parsed if cb is best)
    code_sheets = [cb for cb, has_codes in parsed if has_codes and cb is not best]
    by_name = best.by_name()
    label_count = Counter(v.label for v in best.variables)
    by_label = {v.label: v for v in best.variables if label_count[v.label] == 1}
    numbers = _names_by_number(*raw[best.sheet])
    merged_sheets: list[str] = []
    unknown_vars: list[str] = []
    for cs in code_sheets:
        rows, idx, roles = raw[cs.sheet]
        fixed = _matching_var_column(rows, idx, roles, set(by_name))
        if fixed is not roles:
            cs.variables, _ = _parse_sheet(rows, idx, fixed)
        added = 0
        for cv in cs.variables:
            if not cv.codes and not cv.ref and not cv.shares:
                continue
            target = by_name.get(cv.name.casefold())
            if target is None and "?" in cv.name:
                target = by_label.get(cv.label)
            if target is None and NUMBERED in roles:  # 코드 시트에 변수명 없이 항목번호만 있음(장애인생활체육조사 2020)
                named = numbers.get(cv.name.casefold())
                if named and _norm_header(named[1]) == _norm_header(cv.label):
                    target = by_name.get(named[0].casefold())
            if target is None:
                unknown_vars.append(re.sub(r"^V?(\d+)\?(.*)$", r"\1번(\2)", cv.name))
                continue
            target.ref = target.ref or cv.ref
            target.shares = target.shares or cv.shares
            for code, lab in cv.codes.items():
                if lab or code not in target.codes:
                    target.codes[code] = lab
            if not target.label or target.label == target.name:
                target.label = cv.label if cv.label and cv.label != cv.name else target.label
            added += 1
        if added:
            merged_sheets.append(cs.sheet)
            for k in ("code", "code_label"):
                if k in cs.columns and k not in best.columns:
                    best.columns[k] = cs.columns[k]

    # 참조 문구가 가리키는 코드표를 붙인다('동일'이 이어질 수 있어 두 번 본다).
    tables = RefTables(sheets, norm_code)
    for _ in range(2):
        by_var = {v.name.casefold(): v.codes for v in best.variables if v.codes}
        for v in best.variables:
            if v.ref and not v.codes:
                v.codes = dict(tables.resolve(v.ref, by_var, v.label))
                v.derived = bool(v.codes)
            elif v.shares and v.is_coded and not v.codes:  # 숫자형(횟수 등)에는 붙이지 않는다
                v.codes = dict(by_var.get(v.shares.casefold(), {}))
                v.derived = bool(v.codes)
    _share_multi_response(best.variables)

    if merged_sheets:
        best.sheet = " + ".join([best.sheet, *merged_sheets])
    if unknown_vars:
        shown = ", ".join(unknown_vars[:10]) + (" 등" if len(unknown_vars) > 10 else "")
        best.warnings.append(f"코드표에만 있고 변수 목록에 없는 변수 {len(unknown_vars)}개는 건너뛰었습니다: {shown}")
    coded_without_codes = [v.name for v in best.variables if v.is_coded and not v.codes]
    if not best_has_codes and not merged_sheets:
        best.warnings.append("코드값 열을 찾지 못해 코드표 없이 변수 목록만 읽었습니다.")
    elif coded_without_codes and len(coded_without_codes) == sum(1 for v in best.variables if v.is_coded):
        best.warnings.append("코드형 변수의 코드표를 하나도 찾지 못했습니다.")
    return best
