"""find_datasets: 연결된 모든 기관의 자료를 한 번에 찾는다. 이름 목록은 catalogs.py에 있고 기관을 부르지 않는다."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import catalogs
from .ext_tools import _clamp, _guard
from .search import split_keywords

logger = logging.getLogger(__name__)
LOCAL = "원천데이터 문항"


def _item(e: dict[str, Any]) -> dict[str, Any]:
    out = {"name": e["name"], "path": e["path"] or None, "id": e["id"] or None, "tool": e["tool"], "args": e["args"] or None}
    return {k: v for k, v in out.items() if v is not None}


def register(mcp: MCPServer, annotations: ToolAnnotations, local_store: Callable[[], Any]) -> None:
    @mcp.tool(annotations=annotations)
    async def find_datasets(keyword: str | None = None, provider: str | None = None, include_old: bool = False, limit: int = 5) -> dict[str, Any]:
        """연결된 모든 기관의 자료(통계표, 재정, 인허가, 한국은행, 국회, 공연·영화, 원천데이터 문항 등 1만여 개)를 한 번에 찾는다. 어느 기관에 자료가 있는지 모를 때, 또는 여러 기관의 자료를 함께 볼 때 가장 먼저 쓴다.

        - keyword: 찾을 말(예 '축제', '반려동물 여행', '소비자물가'). 짧은 낱말 한두 개가 좋다. 비우면 기관별 자료 수
        - provider: 한 기관만 볼 때 이름 일부(예 '문화셈터', '한국은행', '국회', '열린재정', '원천데이터')
        - include_old: true면 '2010년 이전'처럼 지난 분류에 든 통계표도 본다
        - limit: 기관마다 보일 수(기본 5, 최대 50)
        결과의 tool과 args로 이어서 조회한다. 이름만 찾은 것이므로 수치는 반드시 그 도구로 받아 확인한다.
        """

        async def run() -> dict[str, Any]:
            every = catalogs.entries()
            want = "".join((provider or "").split()).lower()

            def mine(name: str) -> bool:
                return want in "".join(name.split()).lower()

            names = list(dict.fromkeys(e["provider"] for e in every)) + [LOCAL]
            names += [e["provider"] for e in catalogs.waiting() if e["provider"] not in names]
            if want and not any(mine(n) for n in names):
                raise ToolError(f"'{provider}' 기관이 없습니다. 있는 기관: {', '.join(names)}")
            if not split_keywords(keyword or ""):
                n = Counter(e["provider"] for e in every if mine(e["provider"]))
                return {"total": sum(n.values()), "providers": dict(n.most_common()), "note": "keyword를 넣으면 이름과 설명에서 찾습니다. 원천데이터는 list_local_datasets로 볼 수 있습니다."}
            most, words = _clamp(limit, 1, 50), split_keywords(keyword or "")
            hits, found, asked = catalogs.find_all(keyword or "", mine)
            old = sum(e["old"] for e in hits)
            if not include_old:
                hits = [e for e in hits if not e["old"]]
            groups: dict[str, list[dict[str, Any]]] = {}
            for e in hits:
                groups.setdefault(e["provider"], []).append(e)
            results = [{"provider": p, "matched": len(g), "datasets": [_item(e) for e in g[:most]]} for p, g in groups.items()]
            notes = []
            wait = [e for e in catalogs.rank(keyword or "", catalogs.waiting()) if mine(e["provider"])]
            if mine(LOCAL):
                try:
                    local = await asyncio.to_thread(lambda: local_store().find_variables(words, most))
                except Exception as e:  # 원천데이터가 없거나 읽지 못해도 나머지 결과는 보여 준다
                    logger.warning("원천데이터 문항을 찾지 못함: %s", type(e).__name__)
                    local = None
                    notes.append("원천데이터는 읽지 못해 찾지 않았습니다.")
                if local and local["matched"]:
                    results.append({"provider": LOCAL, **local})
            out: dict[str, Any] = {"keyword": keyword, "matched": len(hits), "results": results}
            if hits and found < asked:
                notes.append(f"낱말 {asked}개가 모두 들어 있는 자료는 없어 {found}개가 맞는 것을 보였습니다. 성별·연령별·지역별 같은 나눔은 이름에 없어도 통계표나 원천데이터 안에 있을 수 있습니다.")
            if old and not include_old:
                notes.append(f"지난 분류의 통계표 {old}개는 뺐습니다. include_old=true로 볼 수 있습니다.")
            if wait:
                out["not_connected_yet"] = [{"provider": e["provider"], "name": e["name"], "apply_at": e["apply"]} for e in wait]
                notes.append("not_connected_yet의 자료는 아직 조회할 수 없습니다. 공공데이터포털에서 활용신청한 뒤 프로그램에 연결해야 합니다.")
            if not results:
                notes.append("이름과 설명에 맞는 자료가 없습니다. 더 짧은 말이나 비슷한 말로 찾아보세요(예 '관람률' → '관람').")
            if any(p == "행정안전부 인허가" for p in groups):
                notes.append("인허가 업종은 공공데이터포털에서 업종마다 활용신청을 해야 조회됩니다. permit_types(check=true)로 확인할 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            return out

        return await _guard(run)
