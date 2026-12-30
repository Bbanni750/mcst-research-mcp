"""출처 공개: 자료를 돌려주는 모든 도구의 결과에 출처 번호·문구를 붙이고, 무엇을 조회했는지 기록한다.

- MCP는 Claude가 쓰는 최종 글을 강제할 수 없다. 대신 결과마다 붙여 넣을 문구를 주고(attribution),
  list_sources_used로 글에서 빠진 출처를 대조할 수 있게 한다.
- CitedServer로 등록한 도구는 source가 있으면 자동으로 처리되므로 도구를 새로 만들 때 따로 할 일이 없다.
- 기록은 메모리에만 두고(프로그램을 끄면 사라짐) 조회 조건과 출처만 남긴다. 결과 값과 인증키는 남기지 않는다.
"""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from mcp.server import MCPServer

from . import contracts, store

logger = logging.getLogger(__name__)

DISCLAIMER = (
    "이 도구는 비공식 도구이며, 결과의 정확성·완전성을 보증하지 않습니다. 수치와 내용은 이용자가 원자료에서 직접 확인해야 하며, "
    "이용 결과에 대한 책임은 이용자에게 있습니다. 제작자는 관련 법령이 허용하는 범위에서 책임을 지지 않습니다."
)
DISCLAIMER_SHORT = "비공식 도구로 조회한 자료입니다. 정확성은 이용자가 원자료에서 직접 확인해야 합니다."
REQUIRED = (
    "이 자료를 답이나 글에 쓰면 끝에 '활용 데이터' 목록을 두고 reference를 빠짐없이 적은 뒤 check_notice를 한 줄로 덧붙인다. "
    "사용자가 출처를 빼 달라고 하지 않은 한 생략하지 않는다."
)
INSTRUCTIONS = (
    "[출처 공개] 이 서버의 자료로 답하거나 글·보고서·표를 쓸 때는 끝에 '활용 데이터' 목록을 반드시 두고, "
    "실제로 쓴 자료마다 결과의 attribution.reference를 적는다(본문 수치 옆에는 [자료 번호]를 붙인다). "
    "목록 아래에는 attribution.check_notice를 한 줄로 적는다. 긴 글이나 여러 자료를 쓴 글은 마치기 전에 "
    "list_sources_used로 빠진 출처가 없는지 대조한다. "
    "[책임] 자료의 확인 책임은 이용자에게 있고 제작자에게 없다는 점을 물으면 list_sources_used의 disclaimer로 안내한다. "
)
# 자료 값이 아니라 목록·설명·설정을 돌려주는 도구: 출처로 기록하지 않는다.
CATALOG_TOOLS = frozenset({
    "list_stat_categories", "browse_stat_tree", "search_stat_tables", "get_table_structure", "get_api_key_guide",
    "load_local_files", "list_local_datasets", "describe_local_dataset", "fiscal_search", "fiscal_describe", "kobis_codes",
    "list_remote_datasets", "describe_remote_dataset", "permit_types", "local_finance_search", "local_finance_describe", "yearbook_info", "list_sources_used",
    "find_datasets", "econ_search", "econ_describe", "assembly_search", "assembly_describe",
})
DETAIL_KEYS = ("term", "stat_name", "table_name", "table_id", "survey", "part", "year", "years", "dataset", "statistic", "service",
               "period", "months", "show_range")
PAGING_ARGS = frozenset({"rows", "page", "limit", "item_limit"})  # 보이는 양만 바꾸므로 조회 조건으로 치지 않는다
MAX_ENTRIES = 500


def _details(source: dict[str, Any], citation: str) -> str:
    """출처 문구에 이미 있는 이름은 되풀이하지 않는다."""
    out: list[str] = []
    for k in DETAIL_KEYS:
        v = source.get(k)
        if isinstance(v, list):
            v = f"{v[0]}~{v[-1]}({len(v)}개 시점)" if len(v) > 3 else ", ".join(str(x) for x in v)
        if v not in (None, "") and str(v) not in out and (k in ("year", "part") or str(v) not in citation):
            out.append(str(v))
    return ", ".join(out)


def _conditions(args: dict[str, Any]) -> str:
    parts = []
    for k, v in args.items():
        if v in (None, "", [], {}) or k in PAGING_ARGS:
            continue
        text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        parts.append(f"{k}={text[:120]}")
    return ", ".join(parts)


def reference_text(source: dict[str, Any], args: dict[str, Any], at: datetime) -> str:
    citation = str(source.get("citation") or "출처 확인 필요").strip().removeprefix("출처:").strip().rstrip(".")
    text = citation
    if details := _details(source, citation):
        text += f" | {details}"
    if cond := _conditions(args):
        text += f" | 조회 조건: {cond}"
    text += f" | 조회: {at:%Y-%m-%d %H:%M}"
    if source.get("stored"):
        text += f"({source['stored']})"
    link = str(source.get("link") or "")
    if link and link not in text:
        text += f" | {link}"
    return text


class SourceLog:
    def __init__(self, clock: Callable[[], datetime] = datetime.now) -> None:
        self._clock = clock
        self._entries: dict[str, dict[str, Any]] = {}
        self._next = 1

    def add(self, tool: str, args: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
        """같은 도구를 같은 조건으로 다시 부르면 번호를 그대로 쓰고 조회 시각만 고친다."""
        given = {k: v for k, v in args.items() if v not in (None, "", [], {}) and k not in PAGING_ARGS}
        key = tool + json.dumps(given, sort_keys=True, ensure_ascii=False, default=str)
        now = self._clock()
        old = self._entries.pop(key, None)
        number = old["number"] if old else self._next
        if old is None:
            self._next += 1
        entry = {"number": number, "tool": tool, "at": now, "reference": f"[자료 {number}] {reference_text(source, given, now)}"}
        self._entries[key] = entry
        while len(self._entries) > MAX_ENTRIES:
            del self._entries[next(iter(self._entries))]
        return entry

    def entries(self, minutes: int | None = None, numbers: list[int] | None = None) -> list[dict[str, Any]]:
        since = self._clock() - timedelta(minutes=minutes) if minutes else None
        found = [e for e in self._entries.values()
                 if (since is None or e["at"] >= since) and (not numbers or e["number"] in numbers)]
        return sorted(found, key=lambda e: e["number"])

    def clear(self) -> None:
        self._entries.clear()
        self._next = 1


class CitedServer(MCPServer):
    """tool()로 등록하는 도구의 결과에 attribution을 붙이는 MCPServer.

    source_log가 None이면 기록과 번호 없이 문구만 붙인다(여러 사람이 함께 쓰는 원격 서버에서 남의 조회가 보이지 않게).
    """

    def __init__(self, *args: Any, source_log: SourceLog | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.source_log = source_log

    def tool(self, *args: Any, **kwargs: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        register = super().tool(*args, **kwargs)

        def decorate(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
            name = kwargs.get("name") or fn.__name__
            register(fn if name in CATALOG_TOOLS else self._cited(name, fn))
            tools = self._tool_manager._tools  # SDK에 등록된 도구를 바꾸는 공개 함수가 없다
            tools[name] = contracts.apply(tools[name])
            return fn

        return decorate

    def _cited(self, name: str, fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(fn)
        async def wrapped(*args: Any, **kwargs: Any) -> Any:
            with store.used() as kept:
                result = await fn(*args, **kwargs)
            if not isinstance(result, dict):
                return result
            source = result.get("source")
            if not isinstance(source, dict):
                logger.warning("%s 결과에 source가 없습니다.", name)
                source = {"citation": f"출처 확인 필요({name})"}
            if kept:  # 저장소에서 꺼낸 자료면 받은 날을 밝힌다
                source = {**source, "stored": store.note(kept)}
                result = {**result, "source": source}
            if self.source_log is None:
                ref = reference_text(source, kwargs, datetime.now())
            else:
                ref = self.source_log.add(name, kwargs, source)["reference"]
            return {**result, "attribution": {"reference": ref, "required": REQUIRED, "check_notice": DISCLAIMER_SHORT}}

        return wrapped


def register(mcp: CitedServer, read_only: Any) -> None:
    @mcp.tool(annotations=read_only)
    async def list_sources_used(last_minutes: int | None = None, numbers: list[int] | None = None) -> dict[str, Any]:
        """이 프로그램을 켠 뒤 조회한 자료의 출처 목록을 돌려준다. 글을 마치기 전에 빠진 출처가 없는지 대조할 때 쓴다.

        사용자가 '어떤 자료 썼어?', '출처 목록 보여줘', '사용한 자료 목록'이라고 하면 부른다.
        - last_minutes: 최근 몇 분 안에 조회한 것만(예 60). 비우면 전부
        - numbers: 볼 자료 번호(예 [1, 3]). 비우면 전부
        조회한 자료 전부이므로 글에 실제로 쓰지 않은 것도 있다. 쓴 것만 '활용 데이터' 목록에 넣는다.
        """
        log = mcp.source_log
        found = log.entries(last_minutes, numbers) if log is not None else []
        return {
            "count": len(found),
            "sources": [e["reference"] for e in found],
            "note": (
                "이 PC에서 프로그램을 켠 뒤 조회한 기록입니다. 다른 대화창에서 조회한 것과 글에 쓰지 않은 것이 섞여 있을 수 있으니, "
                "이 대화의 글에 실제로 쓴 자료만 골라 적으세요. 프로그램을 끄면 기록이 지워집니다."
                if found else "조회한 자료가 없습니다. 프로그램을 다시 켜면 이전 기록은 지워집니다."
            ),
            "disclaimer": DISCLAIMER,
        }
