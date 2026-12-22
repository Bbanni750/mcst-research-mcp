"""항목정의서의 '다른 곳 참고' 코드표를 푼다(2026-12-22 국민여행·국민여가활동·국민문화예술활동조사).

코드표 칸에 코드 대신 다음처럼 적힌 변수가 있다:
- '※ D_TRA1_1_Q6와 동일'              → 다른 변수의 코드표
- '[코드북 시트 참조]_3'              → '코드참조번호' 시트의 3번 코드표
- '※ 시도 및 시군구 코드 참고'        → 시도코드(2자리) + 시군구코드(3자리) = 5자리 지역 코드
- '※ 국가 코드 시트 참고'             → '국가명 | 국가코드' 시트
- '<유형별 코드 sheet 참고> 여가공간과 동일' → 제목이 붙은 코드표 묶음 시트
알아보지 못하는 참조는 그대로 두고 추측하지 않는다.
"""

from __future__ import annotations

import re
from typing import Any, Callable

Sheets = list[tuple[str, list[list[Any]]]]
_WORDS = ("참고", "참조", "동일")
_SAME_AS = re.compile(r"([\w\-]+?)\s*(?:와|과)?\s*동일")
_NUMBERED = re.compile(r"참조\]?\s*_?\s*(\d+)\s*$")


def looks_like_ref(text: str) -> bool:
    return any(w in (text or "") for w in _WORDS)


def _squash(value: Any) -> str:
    return re.sub(r"[\s/()\[\]·_\-※<>]", "", str(value or "")).casefold()


def _questions(text: Any) -> set[str]:
    """'문1-2.만족도\\n문4.경험' → {'1-2', '4'}"""
    return set(re.findall(r"문\s*(\d+(?:-\d+)*)", str(text or "")))


class RefTables:
    """항목정의서 한 파일 안의 참고용 코드표들."""

    def __init__(self, sheets: Sheets, norm_code: Callable[[Any], str | None]) -> None:
        self._norm = norm_code
        self.region: dict[str, str] = {}
        self.country: dict[str, str] = {}
        self.numbered: dict[str, dict[str, str]] = {}
        self.topics: dict[str, set[str]] = {}  # 코드참조번호 → 그 표를 쓴다고 적힌 문항 번호들
        self.titled: dict[str, dict[str, str]] = {}
        for title, rows in sheets:
            if not rows:
                continue
            heads = [_squash(c) for c in rows[0]]
            if "시도코드" in heads and "시도명" in heads:
                self._read_region(rows[1:], heads)
            elif "국가명" in heads and "국가코드" in heads:
                name_at, code_at = heads.index("국가명"), heads.index("국가코드")
                self._pairs(rows[1:], code_at, name_at, self.country)
            elif "코드참조번호" in heads and len(heads) >= 4:
                self._read_numbered(rows[1:])
            elif "유형별코드" in _squash(title):
                self._read_titled(rows)

    def _pairs(self, rows: list[list[Any]], code_at: int, name_at: int, out: dict[str, str]) -> None:
        for row in rows:
            code = self._norm(row[code_at]) if code_at < len(row) else None
            name = str(row[name_at] or "").strip() if name_at < len(row) else ""
            if code is not None and name:
                out[code] = name

    def _read_region(self, rows: list[list[Any]], heads: list[str]) -> None:
        sido_at, name_at = heads.index("시도코드"), heads.index("시도명")
        others = [i for i, h in enumerate(heads) if h.startswith("시군구")]
        for row in rows:
            sido = self._norm(row[sido_at])
            sido_name = str(row[name_at] or "").strip()
            if not (sido and sido.isdigit() and sido_name):
                continue
            # 머리글('시/군/구명', '시/군/구 코드')과 내용이 서로 바뀐 파일이 있어 숫자인 쪽을 코드로 본다.
            cells = [str(row[i]).strip() for i in others if i < len(row) and row[i] not in (None, "")]
            codes = [c for c in (self._norm(x) for x in cells) if c and c.isdigit()]
            names = [x for x in cells if not (self._norm(x) or "").isdigit()]
            if codes and names:
                self.region[f"{sido}{int(codes[0]):03d}"] = f"{sido_name} {names[0]}"
            elif not cells:
                self.region.setdefault(sido, sido_name)
                self.region.setdefault(f"{sido}000", sido_name)

    def _read_numbered(self, rows: list[list[Any]]) -> None:
        current: dict[str, str] | None = None
        for row in rows:
            number = self._norm(row[0])
            if number:
                current = self.numbered.setdefault(number, {})
                self.topics[number] = _questions(row[1])
            code = self._norm(row[2])
            if current is not None and code is not None:
                current[code] = str(row[3] or "").strip()

    def _read_titled(self, rows: list[list[Any]]) -> None:
        current: dict[str, str] | None = None
        for row in rows:
            cells = [c for c in row if c not in (None, "")]
            if len(cells) == 1:
                current = self.titled.setdefault(_squash(cells[0]), {})
            elif len(cells) == 2 and current is not None:
                code = self._norm(cells[0])
                if code is not None:
                    current[code] = str(cells[1]).strip()

    def resolve(self, ref: str, by_var: dict[str, dict[str, str]], label: str = "") -> dict[str, str]:
        """참조 문구가 가리키는 코드표. 모르면 빈 dict. by_var: 변수명(소문자) → 코드표."""
        m = _SAME_AS.search(ref)
        if m and m.group(1).casefold() in by_var:
            return by_var[m.group(1).casefold()]
        m = _NUMBERED.search(ref)
        if m:
            number, asked = m.group(1), _questions(label)
            if asked and not asked & self.topics.get(number, set()):
                # 참조 번호가 틀린 경우(국민여가활동조사 2016 문30): 이 문항을 적어 둔 표가 하나뿐이면 그 표를 쓴다.
                named = [n for n, topic in self.topics.items() if asked & topic]
                number = named[0] if len(named) == 1 else number
            return self.numbered.get(number, {})
        flat = _squash(ref)
        if "시군구" in flat:
            return self.region
        if "국가" in flat:
            return self.country
        if "유형별코드" in flat:
            target = flat.split("참고", 1)[-1].split("동일")[0].rstrip("와과")
            hits = [codes for title, codes in self.titled.items()
                    if target and (title in target or target in title or title == target.replace("활동", ""))]
            return hits[0] if len(hits) == 1 else {}
        return {}
