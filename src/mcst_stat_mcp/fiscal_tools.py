"""열린재정(재정정보공개시스템) 도구: fiscal_search → fiscal_describe → fiscal_get_data.

server.py가 register(mcp)로 등록한다. 키는 OPENFISCAL_API_KEY(열린재정 Open API 인증키 하나로 모든 데이터셋).
데이터셋이 198개라 도구를 데이터셋마다 만들지 않고, 명세 목록(data/fiscal_catalog.json)으로 찾고 맞춘다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import fiscal
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

FISCAL_CITATION = "출처: 열린재정 재정정보공개시스템(기획재정부·한국재정정보원, https://www.openfiscaldata.go.kr)"
FISCAL_NOTICE = (
    "기획재정부·한국재정정보원과 무관한 비공식 도구입니다. 수치는 열린재정 Open API 응답을 옮긴 것입니다."
)
UNIT_NOTE = (
    "단위는 응답에 따로 없습니다. 항목 설명(fields)에 단위가 없으면 단정하지 말고 데이터셋 화면(source.link)에서 확인하라고 안내합니다."
)


def fiscal_source(d: dict[str, Any]) -> dict[str, Any]:
    src: dict[str, Any] = {
        "provider": "열린재정 재정정보공개시스템",
        "dataset": d.get("name"),
        "service": d.get("service"),
        "category": d.get("category"),
        "producer": d.get("org") or None,
        "source_document": d.get("source_doc") or None,
        "link": d.get("page"),
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": FISCAL_CITATION + (f", 생산기관 {d['org']}" if d.get("org") else ""),
        "notice": FISCAL_NOTICE,
    }
    if d.get("license"):
        src["license_note"] = (
            f"이용조건(열린재정 표시): {d['license']}."
            + (" 값을 바꾸거나 가공한 결과를 원자료처럼 내보이지 않습니다." if "변경금지" in d["license"] else "")
        )
    return {k: v for k, v in src.items() if v is not None}


def _need(service: str) -> dict[str, Any]:
    d = fiscal.find_service(service)
    if d is None:
        hits = fiscal.search(service)[:5]
        hint = (" 비슷한 데이터셋: " + ", ".join(f"{h['service']} {h['name']}" for _, h in hits)) if hits else ""
        raise ToolError(f"'{service}' 서비스 ID를 명세 목록에서 찾지 못했습니다. fiscal_search로 찾아 주세요.{hint}")
    return d


def _param_info(d: dict[str, Any]) -> list[dict[str, Any]]:
    ex = d.get("example") or {}
    return [
        {"name": p["name"], "required": p["required"], "description": p.get("description"),
         **({"example": ex[p["name"]]} if p["name"] in ex else {})}
        for p in d.get("params") or []
    ]


def _short(text: str | None, n: int = 160) -> str | None:
    if not text:
        return None
    t = " ".join(text.split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _brief(d: dict[str, Any]) -> dict[str, Any]:
    params = d.get("params") or []
    return {
        "service": d["service"],
        "name": d.get("name"),
        "category": d.get("category"),
        "description": _short(d.get("description")),
        "required_params": [p["name"] for p in params if p.get("required")],
        # 이름이 같은 데이터셋(예: 세부사업 예산편성현황 여러 개)은 선택 인자로 구별된다
        "optional_params": {p["name"]: p.get("description") for p in params if not p.get("required")},
    }


def register(mcp: MCPServer) -> None:

    @mcp.tool(annotations=READ_ONLY)
    async def fiscal_search(keyword: str | None = None, category: str | None = None, limit: int = 15) -> dict[str, Any]:
        """열린재정(기획재정부·한국재정정보원) Open API 데이터셋 198개 가운데 맞는 것을 찾는다. 예산·결산·세입·세출·국가채무·
        지방재정·공공기관 등 재정 수치를 물으면 먼저 이 도구를 쓴다.

        - keyword: 찾을 말(예 '문화체육관광부 예산', '국가채무', '국세수입'). 단어마다 모두 들어 있는 것만, 띄어쓰기 무시
        - category: 분류로 좁히기(예 '중앙정부', '주요재정통계', '세출'). 결과의 category 값 일부를 쓰면 된다
        - limit: 최대 결과 수(기본 15, 최대 50)
        keyword와 category를 모두 비우면 분류별 데이터셋 수를 보여 준다.
        결과의 service(예 'OPFI156')를 fiscal_describe에 넣어 요청인자를 확인한 뒤 fiscal_get_data로 수치를 받는다.
        명세 목록은 인증키 없이 볼 수 있다.
        """

        async def run() -> dict[str, Any]:
            cat = fiscal.catalog()
            if not (keyword or "").strip() and not (category or "").strip():
                return {
                    "total_datasets": cat.get("count"),
                    "categories": fiscal.category_tree(),
                    "catalog_built": cat.get("built"),
                    "next_step": "keyword나 category로 다시 부르면 데이터셋 목록이 나옵니다.",
                }
            hits = fiscal.search(keyword, category)
            dropped: list[str] = []
            if not hits and keyword:
                # 부처·사업 이름(예 '문화체육관광부')은 데이터셋 이름이 아니라 요청인자 값이라 AND 검색에서 빠지게 한다
                words = keyword.split()
                dropped = [w for w in words if not fiscal.search(w, category)]
                kept = [w for w in words if w not in dropped]
                if dropped and kept:
                    hits = fiscal.search(" ".join(kept), category)
            n = _clamp(limit, 1, 50)
            out: dict[str, Any] = {
                "keyword": keyword,
                "category": category,
                "matched": len(hits),
                "datasets": [_brief(d) for _, d in hits[:n]],
                "catalog_built": cat.get("built"),
            }
            if dropped and hits:
                out["ignored_words"] = dropped
                out["note"] = (f"{', '.join(dropped)}은(는) 데이터셋 이름·설명에 없어 빼고 찾았습니다. 부처·회계·사업 이름이면 "
                               "fiscal_get_data의 요청인자(예 OFFC_NM=소관명, PGM_NM=프로그램명)로 거르세요.")
            if not hits:
                out["note"] = ("맞는 데이터셋이 없습니다. 더 짧거나 상위 개념의 말로(예 '문화예산' → '예산', '세출') "
                               "다시 찾거나 keyword를 비우고 category만 넣어 보세요.")
            elif len(hits) > n and "note" not in out:
                out["note"] = f"{len(hits)}개 중 앞 {n}개만 보였습니다. 단어를 더하거나 category로 좁히세요."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def fiscal_describe(service: str) -> dict[str, Any]:
        """열린재정 데이터셋 하나의 명세: 검색 요청인자(필수 여부·예시 값), 출력 항목, 이용조건, 일별 요청제한, 화면 링크.

        - service: fiscal_search 결과의 서비스 ID(예 'OPFI156')
        fiscal_get_data의 params에 무엇을 넣을지 여기서 확인한다. 인증키 없이 볼 수 있다.
        """

        async def run() -> dict[str, Any]:
            d = _need(service)
            return {
                "service": d["service"],
                "name": d.get("name"),
                "description": d.get("description"),
                "category": d.get("category"),
                "params": _param_info(d),
                "fields": [{"id": f["id"], "name": f.get("name") or f.get("description"),
                            "description": f.get("description")} for f in d.get("fields") or []],
                "daily_limit": d.get("daily_limit"),
                "source": fiscal_source(d),
                "unit_note": UNIT_NOTE,
                "next_step": "fiscal_get_data(service, params={인자: 값})로 수치를 받습니다. 예시 값은 열린재정 샘플 URL의 값입니다.",
            }

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def fiscal_get_data(
        service: str,
        params: dict[str, Any] | None = None,
        rows: int = 100,
        page: int = 1,
    ) -> dict[str, Any]:
        """열린재정 Open API로 데이터셋의 수치를 받는다(인증키 OPENFISCAL_API_KEY 필요).

        - service: 서비스 ID(예 'OPFI156'). 모르면 fiscal_search로 찾는다
        - params: 검색 요청인자 {이름: 값}(예 {'ACNT_YR': '2024'}). 필수 인자는 fiscal_describe에서 확인. 이름은 대소문자 무시
        - rows: 한 쪽 줄 수(기본 100, 최대 1000), page: 쪽 번호(1부터)
        결과 rows의 키는 항목 ID이고, fields에 항목 이름이 있다. 답할 때 source.citation과 이용조건(source.license_note)을 밝히고,
        단위가 fields에 없으면 단정하지 않는다. 데이터셋마다 하루 호출 한도(대개 1,000건)가 있으니 같은 조건을 되풀이하지 않는다.
        """

        async def run() -> dict[str, Any]:
            d = _need(service)
            spec = {p["name"].upper(): p for p in d.get("params") or []}
            given: dict[str, str] = {}
            unknown: list[str] = []
            for k, v in (params or {}).items():
                key = str(k).strip()
                if key in fiscal.BASE_PARAMS or key.upper() in {b.upper() for b in fiscal.BASE_PARAMS}:
                    continue  # Key·Type·pIndex·pSize는 서버가 정한다
                p = spec.get(key.upper())
                if p is None:
                    unknown.append(key)
                    continue
                if v is None or str(v).strip() == "":
                    continue
                given[p["name"]] = str(v).strip()
            if unknown:
                ok = ", ".join(f"{p['name']}({p.get('description')})" for p in d.get("params") or []) or "없음"
                raise ToolError(f"{d['service']}에 없는 요청인자: {', '.join(unknown)}. 쓸 수 있는 인자: {ok}")
            missing = [p for p in d.get("params") or [] if p.get("required") and p["name"] not in given]
            if missing:
                ex = d.get("example") or {}
                names = ", ".join(
                    f"{p['name']}({p.get('description')}" + (f", 예 {ex[p['name']]}" if p["name"] in ex else "") + ")"
                    for p in missing
                )
                raise ToolError(f"{d['service']} {d.get('name')}에 필수 요청인자가 빠졌습니다: {names}")
            size = _clamp(rows, 1, fiscal.MAX_ROWS)
            pg = max(1, int(page))
            data = await get_ext_client("openfiscal").fetch(d["service"], given, pg, size)
            items = data["rows"]
            labels = {f["id"]: (f.get("name") or f.get("description")) for f in d.get("fields") or []}
            seen: list[str] = []
            for r in items:
                seen.extend(k for k in r if k not in seen)
            out: dict[str, Any] = {
                "service": d["service"],
                "name": d.get("name"),
                "params": given,
                "total_count": data["total"],
                "page": pg,
                "rows": items,
                "fields": {k: labels.get(k, k) for k in seen},
                "unit_note": UNIT_NOTE,
                "source": fiscal_source(d),
            }
            if not items:
                out["note"] = "조건에 맞는 자료가 없습니다(INFO-200). 연도 등 값을 바꿔 보세요(fiscal_describe의 예시 값 참고)."
            elif data["total"] > pg * size:
                out["note"] = (f"전체 {data['total']}줄 중 {(pg - 1) * size + 1}~{(pg - 1) * size + len(items)}줄입니다. "
                               "page를 늘리거나 요청인자로 좁히세요.")
            return out

        return await _guard(run)
