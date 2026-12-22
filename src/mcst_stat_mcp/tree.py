"""분류 트리 도우미: ID 정리, 분류/통계표 구분, 지나온 경로 기억.

API는 통계표 ID만으로 그 표가 속한 통계(예: 국민여가활동조사)를 알려 주지 않는다.
그래서 목록을 받을 때마다 "이 ID의 이름과 부모"를 기억해 두고,
나중에 경로(분야 > 통계 > 분류 > 통계표)와 출처의 통계명을 만드는 데 쓴다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_ID_RE = re.compile(r"^(?:STBL-)?(\d{4,10})$", re.IGNORECASE)

KIND_CLASS = "분류"
KIND_TABLE = "통계표"


class InvalidIdError(ValueError):
    pass


def normalize_id(raw: str) -> str:
    """'1014264', 'stbl-1014264', ' STBL-1014264 ' → 'STBL-1014264'"""
    m = _ID_RE.match((raw or "").strip())
    if not m:
        raise InvalidIdError(
            f"ID 형식이 올바르지 않습니다: {raw!r}. 'STBL-1014264' 또는 '1014264'처럼 입력해 주세요."
        )
    return f"STBL-{m.group(1)}"


def kind_of(row: dict[str, Any]) -> str:
    """getStatsClsfList 행: lwrClsfEn == 'Y'이면 분류, 없으면(None) 통계표."""
    return KIND_CLASS if str(row.get("lwrClsfEn") or "").upper() == "Y" else KIND_TABLE


def _sort_key(row: dict[str, Any]) -> tuple[int, str]:
    try:
        return (int(row.get("sortSeq") or 0), "")
    except (TypeError, ValueError):
        return (0, str(row.get("sortSeq")))


def sort_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=_sort_key)


@dataclass
class Node:
    id: str
    name: str
    parent_id: str | None
    kind: str  # "분야" | 분류 | 통계표


class TreeIndex:
    """서버가 켜져 있는 동안 발견한 노드를 기억한다."""

    def __init__(self) -> None:
        self._nodes: dict[str, Node] = {}

    def add(self, id: str, name: str, parent_id: str | None, kind: str) -> None:
        self._nodes[id] = Node(id=id, name=name, parent_id=parent_id, kind=kind)

    def get(self, id: str) -> Node | None:
        return self._nodes.get(id)

    def tables(self) -> list[Node]:
        """지금까지 발견한 통계표(발견 순서)."""
        return [n for n in self._nodes.values() if n.kind == KIND_TABLE]

    def path(self, id: str) -> list[Node]:
        """뿌리(분야)부터 id까지의 노드 목록. 모르는 구간이 있으면 아는 데까지만."""
        chain: list[Node] = []
        seen: set[str] = set()
        cur = self._nodes.get(id)
        while cur is not None and cur.id not in seen:
            chain.append(cur)
            seen.add(cur.id)
            cur = self._nodes.get(cur.parent_id) if cur.parent_id else None
        return list(reversed(chain))

    def path_text(self, id: str) -> str | None:
        nodes = self.path(id)
        return " > ".join(n.name for n in nodes) if nodes else None
