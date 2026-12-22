"""getStatsInfo 응답(통계표 1개) 해석·필터.

실측 구조(docs/api_notes.md):
  artcVlList 원소 = {"년도": "2025", "ROW1": "연령별", "ROW2": "20대", "COL1": "영화관람",
                     "artcDataVl": "12.3000", "ROW1_SORT": "3", "ROW2_SORT": "2", "COL1_SORT": "1", ...}
- ROWn = 표측(행 머리) n단계, COLn = 표두(열 머리) n단계. 단계 수는 표마다 다를 수 있어 패턴으로 인식한다.
- 값이 없는 칸은 artcDataVl 키 자체가 없다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from .search import normalize_text

YEAR_KEY = "년도"
VALUE_KEY = "artcDataVl"
SAMPLE_SIZE = "표본수"
TOTAL = "전체"
MAX_CELLS = 500
PLACEHOLDER_NAMES = {"NOVAL", "없음", ""}

_ROW_RE = re.compile(r"^ROW(\d+)$")
_COL_RE = re.compile(r"^COL(\d+)$")


class TableFilterError(ValueError):
    """사용자가 준 연도·구분·항목이 표에 없을 때. 메시지에 쓸 수 있는 값을 포함한다."""


def to_number(raw: Any) -> int | float | None:
    if raw is None:
        return None
    try:
        d = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if d == d.to_integral_value():
        return int(d)
    return float(d.normalize())


def _sort_num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("inf")


def _ordered(cells: list[dict[str, Any]], key: str) -> list[str]:
    """key 값들을 key_SORT 순서(같으면 처음 나온 순서)로 중복 없이."""
    best: dict[str, tuple[float, int]] = {}
    for i, c in enumerate(cells):
        v = c.get(key)
        if v is None:
            continue
        s = _sort_num(c.get(f"{key}_SORT"))
        if v not in best or (s, i) < best[v]:
            best[v] = (s, i)
    return sorted(best, key=lambda v: best[v])


@dataclass
class ParsedTable:
    table_id: str
    name: str
    row_keys: list[str]  # ["ROW1", "ROW2", ...]
    col_keys: list[str]  # ["COL1", ...]
    header_names: dict[str, str]  # {"ROW1": "구분", "ROW2": "상세구분", "COL1": "여가활동"}
    cells: list[dict[str, Any]] = field(repr=False)

    # ---- 구조 ----
    @property
    def years(self) -> list[str]:
        return sorted({c[YEAR_KEY] for c in self.cells if c.get(YEAR_KEY)})

    @property
    def latest_year(self) -> str | None:
        ys = self.years
        return ys[-1] if ys else None

    def groups(self) -> list[str]:
        return _ordered(self.cells, self.row_keys[0]) if self.row_keys else []

    def subgroups(self, group: str) -> list[str]:
        if len(self.row_keys) < 2:
            return []
        rk1, rk2 = self.row_keys[0], self.row_keys[1]
        return _ordered([c for c in self.cells if c.get(rk1) == group], rk2)

    def items(self) -> list[str]:
        """열 머리. 여러 단계면 ' > '로 이어 붙인다."""
        if not self.col_keys:
            return []
        return _ordered([{**c, "_ITEM": self.item_of(c), "_ITEM_SORT": self._item_sort(c)} for c in self.cells], "_ITEM")

    def item_of(self, cell: dict[str, Any]) -> str:
        return " > ".join(str(cell[k]) for k in self.col_keys if cell.get(k) is not None)

    def _item_sort(self, cell: dict[str, Any]) -> float:
        return sum(_sort_num(cell.get(f"{k}_SORT")) * (1000 ** (len(self.col_keys) - i))
                   for i, k in enumerate(self.col_keys))

    def row_label(self, cell: dict[str, Any]) -> tuple[str | None, str | None]:
        """(구분, 상세구분). 3단계 이상이면 2단계부터 ' > '로 이어 붙인다."""
        g = cell.get(self.row_keys[0]) if self.row_keys else None
        rest = [str(cell[k]) for k in self.row_keys[1:] if cell.get(k) is not None]
        return g, (" > ".join(rest) if rest else None)

    def items_missing_in(self, year: str) -> list[str]:
        """해당 연도에 값이 하나도 없는 항목(조사 항목 변경 등)."""
        have: dict[str, bool] = {}
        for c in self.cells:
            if c.get(YEAR_KEY) != year:
                continue
            it = self.item_of(c)
            have[it] = have.get(it, False) or (VALUE_KEY in c)
        return [it for it in self.items() if it in have and not have[it]]


def parse_table(raw: dict[str, Any]) -> ParsedTable:
    cells = raw.get("artcVlList") or []
    keys: set[str] = set()
    for c in cells:
        keys.update(c.keys())
    row_keys = sorted((k for k in keys if _ROW_RE.match(k)), key=lambda k: int(_ROW_RE.match(k).group(1)))
    col_keys = sorted((k for k in keys if _COL_RE.match(k)), key=lambda k: int(_COL_RE.match(k).group(1)))

    header_names: dict[str, str] = {}
    for a in raw.get("artcList") or []:
        name = (a.get("artcNm") or "").strip()
        if name.upper() in PLACEHOLDER_NAMES or name in PLACEHOLDER_NAMES:
            continue
        try:
            pos = int(a.get("pstnSeq"))
        except (TypeError, ValueError):
            continue
        prefix = "COL" if a.get("artcType") == "01" else "ROW" if a.get("artcType") == "02" else None
        if prefix:
            header_names[f"{prefix}{pos}"] = name

    return ParsedTable(
        table_id=str(raw.get("statsMngNo") or ""),
        name=str(raw.get("statsNm") or ""),
        row_keys=row_keys,
        col_keys=col_keys,
        header_names=header_names,
        cells=cells,
    )


# ---- 이름 맞추기 ----

def match_one(wanted: str, choices: list[str], what: str) -> str:
    if wanted in choices:
        return wanted
    w = normalize_text(wanted)
    exact = [c for c in choices if normalize_text(c) == w]
    if len(exact) == 1:
        return exact[0]
    partial = [c for c in choices if w and w in normalize_text(c)]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise TableFilterError(f"{what} '{wanted}'에 해당하는 값이 여러 개입니다: {', '.join(partial[:20])}")
    raise TableFilterError(f"{what} '{wanted}'이(가) 이 표에 없습니다. 사용할 수 있는 값: {', '.join(choices[:60])}")


# ---- 필터 ----

@dataclass
class FilterResult:
    years: list[str]
    group: str | None
    subgroups: list[str] | None
    items: list[str]
    rows: list[dict[str, Any]]
    missing: list[dict[str, Any]]
    cells: int
    truncated: bool


def filter_table(
    t: ParsedTable,
    *,
    years: list[str] | str | None = None,
    group: str | None = TOTAL,
    subgroups: list[str] | None = None,
    items: list[str] | None = None,
    include_sample_size: bool = False,
    max_cells: int = MAX_CELLS,
) -> FilterResult:
    all_years = t.years
    if years is None or years == [] or years == "latest":
        sel_years = [t.latest_year] if t.latest_year else []
    elif years == "all" or years == ["all"]:
        sel_years = all_years
    else:
        ylist = [years] if isinstance(years, str) else list(years)
        bad = [y for y in ylist if str(y).strip() not in all_years]
        if bad:
            raise TableFilterError(f"연도 {', '.join(map(str, bad))}의 자료가 없습니다. 있는 연도: {', '.join(all_years)}")
        sel_years = sorted({str(y).strip() for y in ylist})

    groups = t.groups()
    sel_group: str | None = None
    if groups:
        sel_group = match_one(group or TOTAL, groups, "구분(group)")

    sel_subs: list[str] | None = None
    if subgroups:
        avail = t.subgroups(sel_group) if sel_group else []
        if not avail:
            raise TableFilterError(f"구분 '{sel_group}'에는 상세구분이 없습니다.")
        sel_subs = [match_one(s, avail, f"'{sel_group}'의 상세구분(subgroups)") for s in subgroups]

    all_items = t.items()
    if items:
        sel_items = [match_one(i, all_items, "항목(items)") for i in items]
    else:
        sel_items = [i for i in all_items if include_sample_size or i != SAMPLE_SIZE]
    if include_sample_size and SAMPLE_SIZE in all_items and SAMPLE_SIZE not in sel_items:
        sel_items = [SAMPLE_SIZE, *sel_items]
    item_set = set(sel_items)

    # (연도, 구분, 상세구분) → {항목: 값}
    sub_order = {s: i for i, s in enumerate(t.subgroups(sel_group) if sel_group else [])}
    table: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
    for c in t.cells:
        y = c.get(YEAR_KEY)
        if y not in sel_years:
            continue
        g, sub = t.row_label(c)
        if sel_group is not None and g != sel_group:
            continue
        if sel_subs is not None and sub not in sel_subs:
            continue
        it = t.item_of(c)
        if it not in item_set:
            continue
        table.setdefault((y, g, sub), {})[it] = to_number(c.get(VALUE_KEY))

    keys = sorted(table, key=lambda k: (k[0], sub_order.get(k[2], -1 if k[2] is None else 10**6)))
    rows, missing, cells, truncated = [], [], 0, False
    for k in keys:
        vals = {it: table[k].get(it) for it in sel_items}  # 셀이 없거나 값이 빠진 칸은 None
        if cells + len(vals) > max_cells:
            truncated = True
            break
        cells += len(vals)
        row: dict[str, Any] = {"year": k[0], "group": k[1]}
        if k[2] is not None:
            row["subgroup"] = k[2]
        row["values"] = vals
        rows.append(row)
        for it, v in vals.items():
            if v is None:
                missing.append({"year": k[0], "subgroup": k[2], "item": it})

    return FilterResult(
        years=sel_years, group=sel_group, subgroups=sel_subs, items=sel_items,
        rows=rows, missing=missing, cells=cells, truncated=truncated,
    )
