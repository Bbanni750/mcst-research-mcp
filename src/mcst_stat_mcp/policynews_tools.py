"""정책브리핑 정책뉴스 도구: policy_news. server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import policynews
from .ext_tools import READ_ONLY, _clamp, _guard, date_range, dotted, get_ext_client

MAX_DAYS = 62


def news_source(start: date, end: date) -> dict[str, Any]:
    return {
        "provider": "문화체육관광부 정책브리핑(공공데이터포털)",
        "dataset": "정책뉴스",
        "period": f"{dotted(start)}~{dotted(end)}",
        "link": policynews.SITE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": "출처: 대한민국 정책브리핑(www.korea.kr)",
        "license_note": "공공누리 제1유형(출처표시). 사진 등 제3자 저작물은 따로 확인해야 합니다.",
        "notice": "문화체육관광부와 무관한 비공식 도구입니다. 정부가 낸 소식이므로 평가나 반대 의견은 들어 있지 않을 수 있습니다.",
    }


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def policy_news(
        keyword: str | None = None,
        ministry: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        rows: int = 20,
        page: int = 1,
        full_text: bool = False,
    ) -> dict[str, Any]:
        """정책브리핑의 정책뉴스를 기간·부처·낱말로 찾는다(제목, 부제, 부처, 본문 앞부분, 원문 링크).

        - keyword: 제목·부제·본문에 들어 있는 낱말. 띄어 쓰면 모두 들어 있는 것만 찾는다(예 '관광 지역')
        - ministry: 부처 이름 일부(예 '문화체육관광부', '국가유산청')
        - start_date, end_date: 기간(예 '2026-12-01'). 비우면 최근 7일, 한 번에 최대 62일. API가 사흘씩만 주어 나눠 부르므로 길수록 느리다
        - rows: 한 쪽 줄 수(기본 20, 최대 50), page: 쪽 번호
        - full_text: true면 본문 전체를 준다(rows는 5까지)
        정부가 낸 소식이라 정책의 효과를 증명하는 자료로 쓰지 않는다. 답할 때 부처, 날짜, 링크와 source.citation을 밝힌다.
        """

        async def run() -> dict[str, Any]:
            today = date.today()
            s, e = date_range(start_date, end_date, default_start=today - timedelta(days=6), default_end=today, max_days=MAX_DAYS)
            if s > today:
                raise ToolError("start_date가 오늘보다 뒤입니다.")
            e = min(e, today)
            news = await get_ext_client("policynews").between(s, e)
            words = (keyword or "").split()
            hit = [n for n in news if (not ministry or ministry.strip() in n["ministry"]) and all(w in f"{n['title']} {n['subtitle']} {n['body']}" for w in words)]
            size, pg = _clamp(rows, 1, 5 if full_text else 50), max(1, int(page))
            part = hit[(pg - 1) * size: pg * size]
            out: dict[str, Any] = {
                "conditions": {"keyword": keyword, "ministry": ministry, "period": f"{s}~{e}"},
                "searched": len(news), "matched": len(hit), "page": pg,
                "items": [{k: v for k, v in {
                    "title": n["title"], "subtitle": n["subtitle"], "ministry": n["ministry"], "approved": n["approved"], "link": n["link"],
                    ("body" if full_text else "excerpt"): n["body"] if full_text else n["body"][:220] + ("…" if len(n["body"]) > 220 else ""),
                }.items() if v} for n in part],
                "ministries": dict(Counter(n["ministry"] or "부처 표시 없음" for n in hit).most_common(15)),
            }
            if not hit:
                out["note"] = "조건에 맞는 소식이 없습니다. 낱말을 줄이거나 기간을 넓혀 보세요."
            elif pg * size < len(hit):
                out["note"] = f"{len(hit)}건 중 {len(part)}건을 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = news_source(s, e)
            return out

        return await _guard(run)
