"""열린국회정보의 모든 자료 도구: assembly_search → assembly_describe → assembly_get_data. 키는 ASSEMBLY_API_KEY.

자료 이름·요청인자·출력값은 data/assembly_catalog.json(scripts/build_open_catalogs.py로 만듦)에 있다.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import assembly
from .catalogs import assembly_catalog, rank
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

MAX_PAGES = 10
BETTER = {assembly.BY_TERM: "의안은 bill_search", assembly.BY_NUMBER: "의안은 bill_detail", "ncwgseseafwbuheph": "위원회 회의록은 minutes_search",
          "VCONFPHCONFLIST": "공청회 회의록은 minutes_hearing_audit", "VCONFAPIGCONFLIST": "국정감사 회의록은 minutes_hearing_audit"}


def _entries() -> list[dict[str, Any]]:
    return [{**d, "path": d["category"], "more": f"{d['desc']} {' '.join(d['fields'].values())}"} for d in assembly_catalog()["datasets"]]


def open_source(d: dict[str, Any]) -> dict[str, Any]:
    return {"provider": "열린국회정보", "dataset": d["name"], "service": d["id"], "link": f"{assembly.SITE_URL}/portal/data/service/selectAPIServicePage.do/{d['page']}",
            "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "citation": f"출처: 열린국회정보({d['org']}), {d['name']}", "license_note": f"이용조건(열린국회정보 표시): {d['license']}.",
            "notice": "국회와 무관한 비공식 도구입니다. 내용은 열린국회정보 Open API 응답을 옮긴 것입니다."}


def _need(service: str) -> dict[str, Any]:
    k = str(service or "").strip().lower()
    if d := next((d for d in assembly_catalog()["datasets"] if d["id"].lower() == k), None):
        return d
    near = ", ".join(f"{h['id']} {h['name']}" for h in rank(service, _entries())[:5])
    raise ToolError(f"'{service}' 자료를 찾지 못했습니다. assembly_search로 찾아 주세요." + (f" 비슷한 자료: {near}" if near else ""))


# 명세에 예시가 비어 있거나 모자란 인자 (2026-12-26 실제 호출로 확인)
HINTS = {"ERACO": "예: 제22대", "CONF_ID": "회의ID. 회의록 자료(예 VCONFSUBCCONFLIST) 결과의 CONF_ID", "BILL_ID": "의안ID. ALLBILLV2 결과의 BILL_ID(PRC_로 시작)", "BILL_NO": "의안번호. bill_search 결과의 번호(예: 2200001)",
         "NAAS_CD": "국회의원코드. ALLNAMEMBER 결과의 NAAS_CD"}
TERMS = {"ERACO": lambda n: f"제{n}대", "UNIT_CD": lambda n: f"1000{n:02d}", "PROFILE_UNIT_CD": lambda n: f"1000{n:02d}", **dict.fromkeys(("AGE", "DAE_NUM", "REGDAESU", "DAESU"), str)}


def _term(name: str, value: str) -> str:
    """국회 대수는 자료마다 표기가 다르고, 틀리면 오류 없이 0건이 온다. 22, 22대, 제22대를 그 자료의 표기로 바꾼다."""
    m = re.fullmatch(r"제?\s*(\d{1,2})\s*대?", value)
    return TERMS[name](int(m[1])) if m and name in TERMS else value


def _hint(p: dict[str, Any]) -> str:
    return p["example"] or HINTS.get(p["name"], "")


def _plain(v: Any) -> str:
    return re.sub(r"[\s.\-]", "", str(v if v is not None else "")).lower()


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def assembly_search(keyword: str | None = None, limit: int = 20) -> dict[str, Any]:
        """열린국회정보의 자료 281개에서 맞는 것을 찾는다. 국회의원, 표결, 소위원회 심사, 제안이유, 청원, 국회예산정책처·입법조사처·국회도서관 보고서, 국회 예산·현황을 물으면 먼저 쓴다.

        - keyword: 찾을 말(예 '표결', '국회의원 인적사항', '제안이유', '예산정책처'). 띄어 쓴 말이 모두 들어 있는 것만. 비우면 분류별 개수
        - limit: 최대 결과 수(기본 20, 최대 100)
        의안은 bill_search, 위원회 회의록은 minutes_search가 더 알맞다. 결과의 service를 assembly_describe에 넣어 요청인자를 확인한 뒤 assembly_get_data로 받는다.
        """

        async def run() -> dict[str, Any]:
            cat = assembly_catalog()
            if not (keyword or "").strip():
                return {"total_datasets": len(cat["datasets"]), "categories": dict(Counter(d["category"] for d in cat["datasets"]).most_common()), "catalog_built": cat["built"]}
            hits, n = rank(keyword or "", _entries()), _clamp(limit, 1, 100)
            out: dict[str, Any] = {"keyword": keyword, "matched": len(hits), "datasets": [
                {"service": d["id"], "name": d["name"], "category": d["category"], "org": d["org"], "description": d["desc"][:120], "required_params": [p["name"] for p in d["params"] if p["required"]],
                 **({"better_tool": BETTER[d["id"]]} if d["id"] in BETTER else {})} for d in hits[:n]]}
            if not hits:
                out["note"] = "맞는 자료가 없습니다. 더 짧은 말로 찾아보세요."
            elif len(hits) > n:
                out["note"] = f"{len(hits)}개 중 앞 {n}개만 보였습니다."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def assembly_describe(service: str) -> dict[str, Any]:
        """열린국회정보 자료 하나의 요청인자(필수 여부와 예시), 출력 항목, 이용조건, 화면 링크를 본다.

        - service: assembly_search 결과의 service
        """

        async def run() -> dict[str, Any]:
            d = _need(service)
            return {"service": d["id"], "name": d["name"], "category": d["category"], "org": d["org"], "description": d["desc"], "update": d["update"], "params": [{**p, "example": _hint(p)} for p in d["params"]], "fields": d["fields"],
                    **({"better_tool": BETTER[d["id"]]} if d["id"] in BETTER else {}), "source": open_source(d), "next_step": "assembly_get_data(service, params={인자: 값}, where={항목: 글자})로 내용을 받습니다."}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def assembly_get_data(service: str, params: dict[str, Any] | None = None, where: dict[str, Any] | None = None, rows: int = 50, page: int = 1) -> dict[str, Any]:
        """열린국회정보 자료의 내용을 받는다(인증키 ASSEMBLY_API_KEY).

        - service: assembly_search 결과의 service
        - params: 요청인자 {이름: 값}. 필수 인자와 쓰는 법은 assembly_describe에서 확인. 국회 대수는 '22'로 적으면 그 자료의 표기로 바꿔 보낸다
        - where: 받은 뒤에 거를 조건 {항목 ID: 글자}. 그 글자가 들어 있는 줄만 남긴다. 쓰면 여러 쪽을 읽는다(최대 10,000줄)
        - rows: 한 쪽 줄 수(기본 50, 최대 1000), page: 쪽 번호
        fields에 항목 이름이 있다. 보고서 자료는 목록과 링크만 있으므로 본문 내용을 추측하지 않는다.
        """

        async def run() -> dict[str, Any]:
            d = _need(service)
            spec = {p["name"].lower(): p for p in d["params"]}
            given = {str(k).strip().lower(): str(v).strip() for k, v in (params or {}).items() if v is not None and str(v).strip()}
            given = {k: v for k, v in given.items() if k not in ("key", "type", "pindex", "psize")}
            usable = ", ".join(f"{p['name']}({p['label']}{', 필수' if p['required'] else ''})" for p in d["params"]) or "없음"
            if bad := [k for k in given if k not in spec]:
                raise ToolError(f"{d['name']}에 없는 요청인자: {', '.join(bad)}. 쓸 수 있는 인자: {usable}. 그 밖의 항목은 where로 거르세요.")
            if missing := [p for p in d["params"] if p["required"] and p["name"].lower() not in given]:
                raise ToolError(f"{d['name']}에 필수 요청인자가 빠졌습니다: " + "; ".join(f"{p['name']}({p['label']}) {_hint(p)}".strip() for p in missing) + f". 쓸 수 있는 인자: {usable}")
            fields = {k.lower(): k for k in d["fields"]}
            cond = {str(k).strip().lower(): str(v).strip() for k, v in (where or {}).items() if str(v).strip()}
            if bad := [k for k in cond if k not in fields]:
                raise ToolError(f"where에 없는 항목: {', '.join(bad)}. 있는 항목: " + ", ".join(f"{k}({v})" for k, v in d["fields"].items()))
            q, cond = {spec[k]["name"]: _term(spec[k]["name"], v) for k, v in given.items()}, {fields[k]: v for k, v in cond.items()}
            client, notes, cau = get_ext_client("assembly"), [], []
            size, pg = _clamp(rows, 1, assembly.MAX_ROWS), max(1, int(page))
            if cond:
                items: list[dict[str, Any]] = []
                total = 0
                for p in range(1, MAX_PAGES + 1):
                    got = await client.fetch(d["id"], q, p, assembly.MAX_ROWS)
                    total = got["total"]
                    items += got["rows"]
                    if len(items) >= total or not got["rows"]:
                        break
                if len(items) < total:
                    notes.append(f"전체 {total:,}줄 중 {len(items):,}줄만 읽고 걸렀습니다. params로 더 좁혀야 빠짐이 없습니다.")
                hit = [r for r in items if all(_plain(v) in _plain(r.get(k)) for k, v in cond.items())]
                matched, part = len(hit), hit[(pg - 1) * size: pg * size]
            else:
                got = await client.fetch(d["id"], q, pg, size)
                matched, part = got["total"], got["rows"]
            for k, v in q.items():  # 명세에 있어도 오류 없이 무시되는 인자가 있을 수 있어 결과로 확인한다
                if k in d["fields"] and any(_plain(v) not in _plain(r.get(k)) for r in part):
                    cau.append(f"{k}={v} 조건과 다른 줄이 섞여 있습니다. 기관 서버가 이 조건을 거르지 않았을 수 있으니 where={{'{k}': 글자}}로 거르세요.")
            seen = list(dict.fromkeys(k for r in part for k in r))
            out: dict[str, Any] = {"service": d["id"], "name": d["name"], "params": q, "where": cond or None, "matched": matched, "page": pg, "rows": part, "fields": {k: d["fields"].get(k, k) for k in seen}}
            if cau:
                out["cautions"] = cau
            if not part:
                notes.append("조건에 맞는 자료가 없습니다. 인자의 표기(예시)를 확인해 주세요." + (f" 필요한 인자: {usable}" if d["params"] else ""))
            elif matched > pg * size:
                notes.append(f"{matched:,}줄 중 {len(part)}줄입니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if d["id"] in BETTER:
                notes.append(f"더 알맞은 도구: {BETTER[d['id']]}.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = open_source(d)
            return out

        return await _guard(run)
