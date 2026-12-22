"""통계표 이름 검색.

API에 검색 기능이 없으므로, 정해 준 범위의 분류 트리를 getStatsClsfList로 내려가며
통계표 목록을 모은 뒤 이름을 비교한다. (캐시 7일, 호출 간격은 client가 처리)
전체 통계를 한 번에 긁지 않도록 한 번 검색의 호출 수에 상한을 둔다(규칙 8).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from .tree import KIND_CLASS, KIND_TABLE, TreeIndex, kind_of, sort_rows

MAX_CALLS = 40  # 측정: 가장 큰 국민여행조사도 옛 자료 포함 26번
OLD_RE = re.compile(r"\d{4}\s*년\s*이전")  # "2010년 이전 통계표", "2017년 이전"
_STRIP_RE = re.compile(r"[\W_]+", re.UNICODE)


class ClassificationSource(Protocol):
    async def get_classifications(self, clsf_id: str) -> list[dict[str, Any]]: ...


def normalize_text(s: str) -> str:
    """비교용: 소문자, 공백·기호 제거."""
    return _STRIP_RE.sub("", (s or "").lower())


def split_keywords(keyword: str) -> list[str]:
    return [w for w in (normalize_text(x) for x in (keyword or "").split()) if w]


def is_old_class(name: str) -> bool:
    return bool(OLD_RE.search(name or ""))


@dataclass
class CollectResult:
    calls: int = 0
    tables: list[tuple[str, str, str]] = field(default_factory=list)  # (id, name, parent_id)
    complete: bool = True
    skipped_old: list[str] = field(default_factory=list)


async def collect_tables(
    client: ClassificationSource,
    tree: TreeIndex,
    scope_id: str,
    *,
    include_old: bool = False,
    max_calls: int = MAX_CALLS,
) -> CollectResult:
    """scope_id 아래를 너비 우선으로 내려가며 통계표를 모은다."""
    res = CollectResult()
    queue = [scope_id]
    while queue:
        if res.calls >= max_calls:
            res.complete = False
            break
        nid = queue.pop(0)
        rows = sort_rows(await client.get_classifications(nid))
        res.calls += 1
        for row in rows:
            cid = row.get("statsClsfNo")
            if not cid:
                continue
            name = row.get("statsClsfNm") or ""
            kind = kind_of(row)
            if kind == KIND_CLASS and not include_old and is_old_class(name):
                res.skipped_old.append(name)
                continue
            tree.add(cid, name, nid, kind)
            if kind == KIND_CLASS:
                queue.append(cid)
            else:
                res.tables.append((cid, name, nid))
    return res


def match_tables(
    tables: list[tuple[str, str, str]], keyword: str
) -> list[tuple[str, str, str]]:
    """모든 단어를 포함하는 표만. 구절 그대로 포함하는 표를 앞에, 나머지는 원래 순서."""
    words = split_keywords(keyword)
    if not words:
        return []
    phrase = "".join(words)
    hits = []
    for i, t in enumerate(tables):
        norm = normalize_text(t[1])
        if all(w in norm for w in words):
            hits.append((0 if phrase in norm else 1, i, t))
    hits.sort(key=lambda x: (x[0], x[1]))
    seen: set[str] = set()
    out = []
    for _, _, t in hits:
        if t[0] not in seen:
            seen.add(t[0])
            out.append(t)
    return out
