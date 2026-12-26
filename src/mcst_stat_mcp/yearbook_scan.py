"""스캔본 『문예연감』(2006년도판까지)의 편람을 글자 인식으로 옮긴 자료의 읽기와 찾기 조건.

- 2007년 이후 편람(엑셀 원본, yearbook.duckdb)과 섞이지 않게 yearbook_scan.duckdb에 따로 둔다. 글자 인식이라 틀린 글자가 있고, 싣는 기준도 다르다.
- 자료는 옮긴 엑셀(scripts/load_yearbook_scan.py)에서 읽는다. 사람이 엑셀에서 고치고 다시 넣으면 그대로 반영된다.
- 공공누리 제2유형이라 자료는 배포본에 넣지 않는다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import yearbook as yb

COLUMNS = ("year", "field", "section", "page", "title", "venue", "region", "month", "date", "cells", "flagged", "raw_date", "flat", "venue_flat")
TYPES = {"year": "INTEGER", "page": "INTEGER", "month": "INTEGER"}
FIELDS = ("문학", "시각예술", "국악", "양악", "연극", "무용")
_TITLE = re.compile(r"공연명|행사명|연주회 제목|대회명|음반명|도서명|작품|원서명|^제목$|수상단체")
_DATE = re.compile(r"^(일자|일시|기간|월일|일정)")
_WIDE = {"경기도": "경기 인천", "경상도": "부산 대구 울산 경북 경남", "전라도": "광주 전북 전남", "충청도": "대전 세종 충북 충남", "강원도": "강원", "제주도": "제주"}


def scan_db() -> Path:
    return yb.default_db().with_name("yearbook_scan.duckdb")


def flat(s: str | None) -> str:
    """찾기용: 빈칸과 문장부호를 없애고 소문자로."""
    return re.sub(r"[\s·.,'\"‘’“”\-:;/<>〈〉()\[\]!?…~「」]+", "", s or "").lower()


def regions(section: str, names: list[str], cells: list[str], field: str) -> str | None:
    """원본에 지역이 적힌 것만. 목록 이름(지역별 전시회(서울)), 지역 칸, 국악 장소의 첫 낱말."""
    if m := re.search(r"지역별 (?:전시회\((.+)\)|춤공연-(.+))$", section):
        t = m[1] or m[2]
        t = _WIDE.get(t, t.replace("·", " "))
        return t if any(r in t for r in yb.SHORT) else None
    if "지역" in names and (v := cells[names.index("지역")].strip()):
        return v
    if field == "국악" and "장소" in names:
        w = cells[names.index("장소")].split()
        return w[0] if w and w[0] in yb.SHORT else None
    return None


def month_of(date: str, title: str) -> int | None:
    m = re.match(r"(?:200\d\.)?(1[0-2]|[1-9])(?:\.|월|$)", date) or re.search(r"\s(1[0-2]|[1-9])(?:-\d{1,2})?월\)?$", title)
    return int(m[1]) if m else None


def record(year: int, field: str, names: list[str], row: list[Any]) -> tuple[Any, ...] | None:
    """엑셀 한 줄(목록, 쪽, 자료 칸들, 확인할 칸, 처음 읽은 날짜) → DB 한 줄."""
    v = ["" if x is None else str(x).strip() for x in row] + [""] * (len(names) + 4 - len(row))
    section, page, cells = v[0], v[1], [c[1:] if c.startswith("'=") else c for c in v[2:2 + len(names)]]
    if not any(cells):
        return None
    pick = lambda p: next((c for n, c in zip(names, cells) if p.search(n)), "")  # noqa: E731
    title, date = pick(_TITLE), pick(_DATE)
    venue = next((c for n, c in zip(names, cells) if n.replace(" ", "") in ("장소", "학술장소")), "")
    flags = [x.strip() for x in re.split(r",\s*(?=(?:" + "|".join(re.escape(n) for n in names) + r")(?:,|$))", v[2 + len(names)]) if x.strip()]
    if any(f not in names for f in flags):
        raise ValueError(f"'확인할 칸'에 모르는 이름이 있습니다({field} {section} {page}쪽): {[f for f in flags if f not in names]}")
    return (year, field, section, int(float(page)) if page else None, title or None, venue or None, regions(section, names, cells, field), month_of(date, title), date or None,
            json.dumps({n: c for n, c in zip(names, cells) if c}, ensure_ascii=False), ";".join(flags), v[3 + len(names)] or None,
            "\x1f".join(flat(c) for c in cells if c), flat(venue))


def read_excel(path: Path) -> tuple[int, str, list[tuple[Any, ...]]]:
    """(해, 정확도 안내, 줄들). 시트 이름은 '분야_이름', 첫 줄은 머리글이다."""
    from openpyxl import load_workbook

    m = re.search(r"(19\d\d|200\d)년도판", path.name)
    if not m:
        raise ValueError(f"파일 이름에 '2005년도판'처럼 해가 적혀 있어야 합니다: {path.name}")
    year, note, out = int(m[1]), "", []
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            rows = ws.iter_rows(values_only=True)
            if "_" not in ws.title:
                note = note or next((str(r[0]) for r in rows if r and str(r[0] or "").startswith("정확도")), "")
                continue
            field = ws.title.split("_")[0]
            head = [str(h or "").strip() for h in next(rows)]
            if field not in FIELDS or head[:2] != ["목록", "쪽"] or "확인할 칸" not in head:
                raise ValueError(f"시트 '{ws.title}'의 머리글이 예상과 다릅니다: {head}")
            names = head[2:head.index("확인할 칸")]
            out += [t for r in rows if (t := record(year, field, names, list(r[:len(names) + 4])))]
    finally:
        wb.close()
    return year, note, out


def _alike(ch: str) -> str:
    """잘못 읽히기 쉬운 닮은 글자: 한글은 첫소리·가운뎃소리·끝소리 가운데 하나만 다른 글자, 그 밖은 아무 글자나."""
    if not "가" <= ch <= "힣":
        return "[^\x1f]"
    a, b = divmod(ord(ch) - 0xAC00, 588)
    b, c = divmod(b, 28)
    same = {(x, b, c) for x in range(19)} | {(a, x, c) for x in range(21)} | {(a, b, x) for x in range(28)}
    return "[" + "".join(sorted(chr(0xAC00 + (x * 21 + y) * 28 + z) for x, y, z in same)) + "]"


def near(word: str) -> str:
    """한 글자가 닮은 글자로 잘못 읽힌 것까지 찾는 정규식. 문회센터 ← 문화센터(인천과 부천처럼 다른 이름은 넣지 않음)"""
    return "|".join(re.escape(word[:i]) + _alike(ch) + re.escape(word[i + 1:]) for i, ch in enumerate(word))
