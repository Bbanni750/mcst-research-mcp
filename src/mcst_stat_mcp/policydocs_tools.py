"""정책자료 도구: policy_docs. server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY(활용신청 필요)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import policydocs
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

SORTABLE = 8000  # 이만큼까지는 모두 받아 최근 순서로 놓는다
CAUTION = "국립세종도서관이 골라 모은 자료의 목록입니다. 모든 정책보고서가 들어 있지 않으므로 건수를 연구나 정책의 양으로 해석하지 않습니다. 제목과 소개만 보고 보고서의 결론을 단정하지 말고 원문을 확인해야 합니다."


def docs_source() -> dict[str, Any]:
    return {
        "provider": "문화체육관광부 국립중앙도서관 국립세종도서관(공공데이터포털)", "dataset": "국내외 정책정보", "link": policydocs.SITE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 국립세종도서관, 국내외 정책정보 데이터(정책정보포털 POINT), 공공데이터포털 {policydocs.SITE_URL}",
        "license_note": "목록은 이용허락범위 제한 없음(공공데이터포털 표시). 보고서 원문은 자료마다 이용조건(license)이 다릅니다.",
        "notice": "국립세종도서관과 무관한 비공식 도구입니다. 보고서를 인용할 때는 그 보고서의 저자·발행처·연도를 따로 적어야 합니다.",
    }


def _blob(r: dict[str, Any]) -> str:
    return " ".join(str(x) for x in (r.get("data_nm"), r.get("orgnl_data_nm"), r.get("trsl_data_nm"), r.get("data_intro_cn"), *(r.get("kywd_ary") or [])) if x).lower()


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def policy_docs(
        keyword: str | None = None, field: str | None = None, publisher: str | None = None, country: str | None = None,
        start_year: int | None = None, end_year: int | None = None, rows: int = 20, page: int = 1,
    ) -> dict[str, Any]:
        """국내외 정책보고서·정책자료를 찾는다(국립세종도서관 정책정보, 약 19만 건). 제목, 저자, 발행처, 연도, 소개, 원문 주소를 준다.

        - keyword: 찾을 낱말(예 '한류', '관광 데이터'). 제목이나 키워드에 있는 것을 찾고, 띄어 쓰면 나머지 낱말은 제목·키워드·소개에 모두 있어야 한다. 외국 자료는 'tourism'처럼 영어로도 찾아 본다
        - field: 문화체육관광(전체) | 문화예술 | 관광 | 체육 | 국가유산 | 문화체육관광일반
        - publisher: 발행처 이름 전체(예 '한국문화관광연구원', 'OECD'). 정확히 같아야 한다
        - country: '국내', '국외', 나라 이름이나 두 글자 코드(예 '일본', 'FR'), '국제기구'
        - start_year, end_year: 발행연도. 넣으면 연도 표시가 없는 자료는 빠진다
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        본문은 없으므로 내용을 추측하지 말고 original_link를 안내한다. 정부의 새 소식은 policy_news를 쓴다.
        """

        async def run() -> dict[str, Any]:
            words = (keyword or "").lower().split()
            conds: dict[str, str] = {}
            if (field or "").strip():
                conds["cond[brm_cd_ary::OBJECT_EQ]"] = policydocs.field_code(field)
            if (publisher or "").strip():
                conds["cond[ispl_ary::OBJECT_EQ]"] = publisher.strip()
            if (country or "").strip():
                conds.update(policydocs.country_cond(country))
            if start_year and end_year and int(start_year) > int(end_year):
                raise ToolError("start_year가 end_year보다 뒤입니다.")
            if start_year:
                conds["cond[pblcn_yr::GTE]"] = str(int(start_year))
            if end_year:
                conds["cond[pblcn_yr::LTE]"] = str(int(end_year))
            if not words and not conds:
                raise ToolError("keyword, field, publisher, country, 연도 가운데 하나는 넣어 주세요.")
            client, size, pg = get_ext_client("policydocs"), _clamp(rows, 1, 100), max(1, int(page))
            notes: list[str] = []
            out: dict[str, Any] = {"conditions": {"keyword": keyword, "field": field, "publisher": publisher, "country": country, "start_year": start_year, "end_year": end_year}}
            hit: list[dict[str, Any]] | None
            if words:
                key = max(words, key=len)
                found: dict[Any, dict[str, Any]] = {}
                for name in ("cond[data_nm::LIKE]", "cond[kywd_ary::OBJECT_EQ]"):
                    got = await client.search({**conds, name: key})
                    found.update({r.get("plcy_info_key"): r for r in got["items"]})
                    if got["truncated"]:
                        notes.append(f"'{key}'에 맞는 자료가 {got['total']:,}건이라 {len(got['items']):,}건만 살폈습니다. 조건을 더 넣어 주세요.")
                hit = [r for r in found.values() if all(w in _blob(r) for w in words)]
            else:
                total = (await client.page(conds, 1, 1))["total"]
                hit = (await client.search(conds))["items"] if total <= SORTABLE else None
            if hit is None:
                got = await client.page(conds, pg, size)
                part, matched = got["items"], got["total"]
                notes.append("자료가 많아 기관이 준 순서대로 보였습니다(최근 순서가 아님).")
            else:
                hit.sort(key=lambda r: (str(r.get("pblcn_yr") or ""), str(r.get("frst_reg_dt") or "")), reverse=True)
                part, matched = hit[(pg - 1) * size: pg * size], len(hit)
                out["by_year"] = dict(sorted(Counter(r.get("pblcn_yr") or "연도 표시 없음" for r in hit).items(), key=lambda x: x[0] if x[0].isdigit() else "", reverse=True))
                out["top_publishers"] = dict(Counter(p for r in hit for p in r.get("ispl_ary") or []).most_common(10))
            out.update({"matched": matched, "page": pg, "items": [policydocs.tidy(r) for r in part], "cautions": [CAUTION]})
            if not matched:
                notes.append("맞는 자료가 없습니다. 낱말을 줄이거나 조건을 빼 보세요. 발행처 이름은 정확히 같아야 합니다.")
            elif pg * size < matched:
                notes.append(f"{matched:,}건 중 {len(part)}건입니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = docs_source()
            return out

        return await _guard(run)
