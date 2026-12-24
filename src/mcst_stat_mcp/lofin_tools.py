"""지방재정365 도구: local_finance_search → local_finance_describe → local_finance_get_data. 키는 LOFIN365_API_KEY."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import lofin
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

MAX_PAGES = 12
# 기관 서버가 실제로 거르는 것을 확인한 인자. 분야코드(fld_cd)처럼 오류 없이 무시되는 인자가 있어(2026-12-24 확인) 나머지는 받은 뒤 다시 거른다.
TRUSTED = {"fyr", "wa_laf_cd", "laf_cd", "wa_laf_hg_nm", "laf_hg_nm"}
UNIT_NOTE = "단위는 응답에 따로 없습니다. 금액은 대개 원 단위로 보이지만, 항목 이름에 단위가 없으면 단정하지 말고 데이터셋 화면(source.link)에서 확인합니다."
BASIS = "예산은 '당초'와 '최종'이, 금액은 '총계'(회계끼리 주고받은 돈이 겹침)와 '순계'가 다릅니다. 항목 이름을 보고 어느 기준인지 밝혀야 합니다."


def lofin_source(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "provider": "지방재정365(행정안전부)", "dataset": d["name"], "service": d["id"], "link": lofin.page_url(d),
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 지방재정365(행정안전부 지방재정통합공개시스템), {d['name']}",
        "license_note": "이용조건(지방재정365 표시): 출처표시, 상업적·비상업적 이용 가능, 변형 가능.",
        "notice": "행정안전부와 무관한 비공식 도구입니다. 수치는 지방재정365 Open API 응답을 옮긴 것입니다.",
    }


def _need(service: str) -> dict[str, Any]:
    d = lofin.find(service)
    if d is None:
        near = ", ".join(f"{h['id']} {h['name']}" for h in lofin.search(service)[:5])
        raise ToolError(f"'{service}' 데이터셋을 찾지 못했습니다. local_finance_search로 찾아 주세요." + (f" 비슷한 데이터셋: {near}" if near else ""))
    return d


def _plain(v: Any) -> str:
    return re.sub(r"[\s.\-]", "", str(v if v is not None else ""))


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def local_finance_search(keyword: str | None = None, limit: int = 15) -> dict[str, Any]:
        """지방재정365(행정안전부) 데이터셋 146개에서 맞는 것을 찾는다. 시도·시군구의 예산·결산·지방세·축제경비·재정자립도 등 지방재정을 물으면 먼저 쓴다.

        - keyword: 찾을 말(예 '행사축제', '기능별 세출예산', '재정자립도', '공공시설'). 띄어 쓴 말이 모두 들어 있는 것만. 비우면 분류별 개수
        - limit: 최대 결과 수(기본 15, 최대 50)
        문화·관광 분야 예산은 '기능별' 데이터셋(예 BEDDH)에서 분야가 '문화및관광'인 줄을 본다.
        결과의 service를 local_finance_describe에 넣어 요청인자를 확인한 뒤 local_finance_get_data로 수치를 받는다. 인증키 없이 볼 수 있다.
        """

        async def run() -> dict[str, Any]:
            cat = lofin.catalog()
            if not (keyword or "").strip():
                return {"total_datasets": len(cat["datasets"]), "categories": dict(Counter(d["category"].split(">")[0] for d in cat["datasets"]).most_common()), "catalog_built": cat["built"]}
            hits, n = lofin.search(keyword), _clamp(limit, 1, 50)
            out: dict[str, Any] = {"keyword": keyword, "matched": len(hits), "datasets": [
                {"service": d["id"], "name": d["name"], "category": d["category"], "years": lofin.years(d), "description": d["desc"][:150],
                 "required_params": [a["name"] for a in d["args"] if a["required"]], "fields": list(d["columns"].values())[:12]} for d in hits[:n]]}
            if not hits:
                out["note"] = "맞는 데이터셋이 없습니다. 더 짧은 말로 찾아보세요(예 '문화예산' → '기능별 세출예산')."
            elif len(hits) > n:
                out["note"] = f"{len(hits)}개 중 앞 {n}개만 보였습니다."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def local_finance_describe(service: str) -> dict[str, Any]:
        """지방재정365 데이터셋 하나의 요청인자(필수 여부), 출력 항목, 있는 연도, 화면 링크를 본다.

        - service: local_finance_search 결과의 서비스 ID(예 'BEDDH')
        """

        async def run() -> dict[str, Any]:
            d = _need(service)
            return {"service": d["id"], "name": d["name"], "category": d["category"], "description": d["desc"], "years": lofin.years(d), "params": d["args"], "fields": d["columns"],
                    "unit_note": UNIT_NOTE, "basis_note": BASIS, "source": lofin_source(d), "next_step": "local_finance_get_data(service, params={'fyr': 연도}, where={항목: 값})로 수치를 받습니다."}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def local_finance_get_data(service: str, params: dict[str, Any] | None = None, where: dict[str, Any] | None = None, rows: int = 100, page: int = 1) -> dict[str, Any]:
        """지방재정365에서 시도·시군구의 재정 수치를 받는다(인증키 LOFIN365_API_KEY).

        - service: 서비스 ID(예 'BEDDH'=기능별 단체별 세출예산, 'YCEHF'=행사·축제경비편성내역)
        - params: 요청인자 {이름: 값}. 대개 fyr(회계연도)이 필수(예 {'fyr': '2026'}). local_finance_describe에서 확인
        - where: 받은 뒤에 거를 조건 {항목 ID: 글자}(예 {'fld_nm': '문화및관광'}, {'wa_laf_hg_nm': '전남'}). 그 글자가 들어 있는 줄만 남긴다
        - rows: 한 쪽 줄 수(기본 100, 최대 1000), page: 쪽 번호. where를 쓰면 모든 쪽을 읽어 거른다(최대 12,000줄)
        fields에 항목 이름이 있다. 당초예산·최종예산, 총계·순계 가운데 어느 기준인지 밝히고, unit_note를 지킨다.
        """

        async def run() -> dict[str, Any]:
            d = _need(service)
            spec = {a["name"].lower(): a for a in d["args"]}
            given = {str(k).strip().lower(): str(v).strip() for k, v in (params or {}).items() if v is not None and str(v).strip()}
            given = {k: v for k, v in given.items() if k not in ("key", "type", "pindex", "psize")}
            usable = ", ".join(f"{a['name']}({a['label']}{', 필수' if a['required'] else ''})" for a in d["args"])
            if bad := [k for k in given if k not in spec]:
                raise ToolError(f"{d['id']}에 없는 요청인자: {', '.join(bad)}. 쓸 수 있는 인자: {usable}. 그 밖의 항목은 where로 거르세요.")
            if missing := [a["name"] for a in d["args"] if a["required"] and a["name"].lower() not in given]:
                raise ToolError(f"{d['id']} {d['name']}에 필수 요청인자가 빠졌습니다: {', '.join(missing)}. 쓸 수 있는 인자: {usable}")
            cond = {str(k).strip(): str(v).strip() for k, v in (where or {}).items() if str(v).strip()}
            if bad := [k for k in cond if k not in d["columns"]]:
                raise ToolError(f"where에 없는 항목: {', '.join(bad)}. 있는 항목: " + ", ".join(f"{k}({v})" for k, v in d["columns"].items()))
            q = {spec[k]["name"]: v for k, v in given.items()}
            client, notes, cau = get_ext_client("lofin"), [], [BASIS]
            asked = dict(cond)
            for k, v in q.items():
                if k.lower() in TRUSTED:
                    continue
                if k in d["columns"]:
                    cond.setdefault(k, v)
                else:
                    cau.append(f"{k}={v} 조건을 기관 서버가 실제로 걸렀는지 결과만으로는 확인할 수 없습니다. 값이 맞는지 살펴보세요.")
            size, pg = _clamp(rows, 1, lofin.MAX_ROWS), max(1, int(page))
            if cond:
                items, p, total = [], 1, None
                while p <= MAX_PAGES:
                    got = await client.fetch(d["id"], q, p, lofin.MAX_ROWS)
                    total = got["total"]
                    items += got["rows"]
                    if len(items) >= total or not got["rows"]:
                        break
                    p += 1
                if len(items) < (total or 0):
                    notes.append(f"전체 {total:,}줄 중 {len(items):,}줄만 읽고 걸렀습니다. params로 더 좁혀야 빠짐이 없습니다.")
                hit = [r for r in items if all(_plain(v) in _plain(r.get(k)) for k, v in cond.items())]
                matched, part = len(hit), hit[(pg - 1) * size: pg * size]
            else:
                got = await client.fetch(d["id"], q, pg, size)
                matched, part = got["total"], got["rows"]
            seen = list(dict.fromkeys(k for r in part for k in r))
            out: dict[str, Any] = {"service": d["id"], "name": d["name"], "params": q, "where": asked or None, "matched": matched, "page": pg, "rows": part,
                                   "fields": {k: d["columns"].get(k, k) for k in seen}, "unit_note": UNIT_NOTE, "cautions": cau}
            if not part:
                notes.append(f"조건에 맞는 자료가 없습니다. 이 데이터셋에 있는 연도: {lofin.years(d)}")
            elif matched > pg * size:
                notes.append(f"{matched:,}줄 중 {len(part)}줄입니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = lofin_source(d)
            return out

        return await _guard(run)
