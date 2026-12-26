"""게임물관리위원회 등급분류 게임물 조회(인증키 없음) 호출과 game_ratings 도구.

명세: https://www.data.go.kr/data/15120667/openapi.do (2026-12-26 실제 호출로 확인)
- 요청: https://www.grac.or.kr/WebService/GameSearchSvc.asmx/game?display=(최대 1000)&pageno=&gametitle=&entname=&startdate=yyyymmdd&enddate=
- 응답은 XML <result><tcount/><item>…. 등급으로 거르는 인자는 없어 받은 뒤에 거른다
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime
from typing import Any

import httpx2
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .ext_tools import EXT_NOTICE, READ_ONLY, _clamp, _guard, _state, set_ext_client
from .extbase import ExternalClient
from .region_tools import day

SITE_URL = "https://www.grac.or.kr"
FIELDS = {"rateno": "number", "rateddate": "rated_on", "gametitle": "title", "orgname": "rated_by", "entname": "company", "givenrate": "rating", "genre": "genre", "platform": "platform", "descriptors": "content_notes", "cancelstatus": "cancelled", "summary": "summary"}
MAX_PAGES = 10


class GameClient(ExternalClient):
    PROVIDER = "게임물관리위원회"
    BASE_URL = "https://www.grac.or.kr/WebService/GameSearchSvc.asmx/"

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            root = ET.fromstring(resp.text)
            total = int(root.findtext("tcount") or 0)
        except (ET.ParseError, ValueError):
            raise self._error("FORMAT", "게임물관리위원회의 응답을 읽을 수 없습니다. 잠시 후 다시 시도해 주세요.", operation) from None
        return {"total": total, "items": [{name: (i.findtext(tag) or "").strip() for tag, name in FIELDS.items()} for i in root.iter("item")]}

    async def games(self, params: dict[str, str]) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        total = 0
        for p in range(1, MAX_PAGES + 1):
            got = await self._request("game", {**params, "display": "1000", "pageno": str(p)}, "게임 등급분류")
            items, total = items + got["items"], got["total"]
            if len(items) >= total or not got["items"]:
                break
        return {"items": items, "total": total}


def get_game_client() -> Any:
    client = _state.clients.get("game")
    if client is None:
        client = GameClient("")
        set_ext_client("game", client)
    return client


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def game_ratings(title: str | None = None, company: str | None = None, start: str | None = None, end: str | None = None, rating: str | None = None, by: str = "list", limit: int = 30) -> dict[str, Any]:
        """게임물 등급분류 결과(게임물관리위원회)를 찾거나 센다. 인증키가 필요 없다.

        - title: 게임 이름 일부, company: 신청 회사 이름 일부
        - start, end: 등급을 받은 날(예 '2026-11', '2026'). 하나 이상의 조건이 필요하다
        - rating: 전체이용가 | 12세이용가 | 15세이용가 | 청소년이용불가 등 일부
        - by: list(목록) | rating(등급별) | genre(장르별) | platform(플랫폼별) | company(회사별) | month(달별) | rated_by(분류기관별) 건수
        - limit: 보일 줄 수(기본 30, 최대 200)
        이 기관에 등록된 등급분류 건수이며 출시된 게임 수나 매출이 아니다. 앱 장터 사업자가 스스로 등급을 매긴 게임은 빠져 있을 수 있다.
        """

        async def run() -> dict[str, Any]:
            if not any((title, company, start, end)):
                raise ToolError("title, company, start, end 중 하나 이상을 적어 주세요.")
            groups = ("list", "rating", "genre", "platform", "company", "month", "rated_by")
            if by not in groups:
                raise ToolError(f"by는 {', '.join(groups)} 중 하나입니다.")
            a, z = day(start, "start", False), day(end, "end", True) or (day(start, "start", True) if start else None)
            q = {"gametitle": (title or "").strip(), "entname": (company or "").strip(), "startdate": f"{a:%Y%m%d}" if a else "", "enddate": f"{z:%Y%m%d}" if z else ""}
            got = await get_game_client().games({k: v for k, v in q.items() if v})
            rows = [{**r, "cancelled": r["cancelled"].lower() == "true"} for r in got["items"] if not rating or "".join(rating.split()) in "".join(r["rating"].split())]
            n = _clamp(limit, 1, 200)
            out: dict[str, Any] = {"title": title, "company": company, "from": str(a) if a else None, "to": str(z) if z else None, "rating": rating, "matched": len(rows), "cancelled": sum(r["cancelled"] for r in rows)}
            if by == "list":
                out["games"] = [{k: v for k, v in r.items() if v not in ("", None)} for r in rows[:n]]
                shown = len(rows)
            else:
                c = Counter(r["rated_on"][:7] if by == "month" else r[by] or "표시 없음" for r in rows)
                shown = len(c)
                out["counts"] = [{by: k, "count": v} for k, v in (sorted(c.items()) if by == "month" else c.most_common())[:n]]
            notes = []
            if len(got["items"]) < got["total"]:
                notes.append(f"{got['total']:,}건 중 {len(got['items']):,}건만 읽었습니다. 기간을 좁혀야 빠짐이 없습니다.")
            if shown > n:
                notes.append(f"{shown}줄 중 {n}줄만 보였습니다.")
            if not rows:
                notes.append("조건에 맞는 게임이 없습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["cautions"] = ["등급분류 건수이며 출시된 게임 수가 아닙니다. 같은 게임이 플랫폼마다 따로 등급을 받거나 뒤에 취소될 수 있습니다(cancelled)."]
            out["source"] = {"provider": "게임물관리위원회", "dataset": "등급분류 게임물", "link": SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "citation": f"출처: 게임물관리위원회, 등급분류 게임물 조회, {SITE_URL}",
                             "license_note": "공공데이터포털 표시: 이용허락범위 제한 없음. 출처를 밝힙니다.", "notice": EXT_NOTICE}
            return out

        return await _guard(run)
