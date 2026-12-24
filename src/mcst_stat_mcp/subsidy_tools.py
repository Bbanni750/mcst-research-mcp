"""국고보조금 도구: subsidy_budget, subsidy_projects, subsidy_data. 키는 DATA_GO_KR_API_KEY(활용신청 필요)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import subsidy
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .extbase import to_number

BY = {"year": "year", "ministry": "JRSD_NM", "field": "REALM_NM", "section": "SECT_NM", "expense": "EXTI_NM"}
FIRST = 2017
FIXED = "원자료에는 달마다 쌓인 같은 줄이 겹쳐 있어, 겹친 횟수(repeats)로 나누어 바로잡은 값입니다. 원자료를 그대로 더한 값과 다릅니다."
MOVING = "해마다 겹친 횟수가 다른 줄이 있습니다. 연중에 예산이 바뀐 사업은 바뀌기 전과 뒤의 값이 달수만큼 섞인 평균이라 어림값입니다."
THIS_YEAR = "올해 자료는 아직 쌓이는 중이라 값이 바뀔 수 있습니다."
SCOPE = "국가가 지방자치단체와 민간에 주는 국고보조금만의 예산입니다. 부처의 전체 예산이 아닙니다."
UNITS = {"T_OPD_DTLBZ_CSTS": "예산현액은 명세에 천원 단위라고 되어 있으나 실제 값은 원 단위로 확인했습니다(2026-12-24). 지난해에서 넘어온 돈이 들어 있습니다.",
         "T_OPD_ASBS_IFPBNT": "금액 단위는 천원입니다. 같은 사업이 차수(DDTLBZ_ODR)나 수행기관마다 따로 있어 그대로 더하면 겹칠 수 있습니다.",
         "T_OPD_ABZM_IFPBNT_LIST": "교부금액 단위는 천원입니다.", "T_OPD_IMPPRP_IFPBNT_LIST": "취득가액·현재가액 단위는 원입니다.", "T_OPD_PBNS": "지원예산액 단위는 원입니다."}


def subsidy_source(dataset: str, years: str) -> dict[str, Any]:
    return {
        "provider": "기획예산처(공공데이터포털)", "dataset": f"국고보조금 정보({dataset})", "years": years, "link": subsidy.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 기획예산처, 국고보조금 정보({dataset}, {years}년), 공공데이터포털 {subsidy.SITE_URL}", "license_note": "이용허락범위 제한 없음(공공데이터포털 표시).",
        "notice": "기획예산처와 무관한 비공식 도구입니다.",
    }


def _squash(v: Any) -> str:
    return "".join(str(v if v is not None else "").split()).lower()


def _eok(v: float) -> float:
    return round(v / 1e5, 2)  # 천원 → 억원


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def subsidy_budget(by: str = "year", start_year: int | None = None, end_year: int | None = None, ministry: str | None = "문화체육관광부", field: str | None = None, limit: int = 30) -> dict[str, Any]:
        """국고보조금 예산을 연도·부처·분야별로 합한다(기획예산처, 2017년부터, 단위 억원).

        - by: year(연도) | ministry(부처) | field(분야) | section(부문: 문화예술·관광·체육 등) | expense(민간경상보조·자치단체경상보조 등)
        - start_year, end_year: 사업연도. 비우면 올해(by=year이면 최근 5년). 한 번에 최대 10년
        - ministry: 부처 이름 전체(기본 '문화체육관광부'). 모든 부처를 보려면 빈 글자('')를 넣는다. by=ministry이면 무시한다
        - field: 분야 이름 전체(예 '문화및관광')
        원자료에 달마다 겹쳐 들어 있는 줄을 바로잡은 값이다. cautions를 함께 알린다. 사업별로 보려면 subsidy_projects를 쓴다.
        """

        async def run() -> dict[str, Any]:
            if by not in BY:
                raise ToolError(f"by는 {', '.join(BY)} 중 하나여야 합니다.")
            now = date.today().year
            b = int(end_year or start_year or now)
            a = int(start_year or (b - 4 if by == "year" else b))
            if not FIRST <= a <= b or b - a > 9:
                raise ToolError(f"연도는 {FIRST}년부터, 한 번에 10년까지 볼 수 있습니다.")
            who = None if by == "ministry" else (ministry or "").strip() or None
            q = {k: v for k, v in {"jrsd_nm": who, "realm_nm": (field or "").strip()}.items() if v}
            client, sums, reps, none = get_ext_client("subsidy"), defaultdict(float), {}, []
            for y in range(a, b + 1):
                got = (await client.every(subsidy.BY_MINISTRY, {"bsnsyear": str(y), **q}))["items"]
                n = await client.repeats(y) if got else 0
                if not n:
                    none.append(y)
                    continue
                reps[str(y)] = n
                for r in got:
                    sums[y if by == "year" else r.get(BY[by]) or "표시 없음"] += float(to_number(r.get("BGAMT")) or 0) / n
            order = sorted(sums) if by == "year" else sorted(sums, key=lambda k: -sums[k])
            size = _clamp(limit, 1, 200)
            years = str(a) if a == b else f"{a}~{b}"
            out: dict[str, Any] = {"by": by, "years": years, "ministry": who or "모든 부처", "field": q.get("realm_nm"), "unit": "억원", "total": _eok(sum(sums.values())),
                                   "rows": [{by: k, "budget": _eok(sums[k])} for k in order[:size]], "repeats": reps, "cautions": [SCOPE, FIXED] + ([THIS_YEAR, MOVING] if b >= now else [])}
            notes = []
            if none:
                notes.append(f"자료가 없는 해: {', '.join(map(str, none))}." + (" 부처·분야 이름은 정확히 같아야 합니다(예 '문화체육관광부', '문화및관광'). 이름이 바뀐 부처는 그해 이름으로 찾아야 할 수 있습니다(예 문화재청 → 국가유산청)." if q else ""))
            if len(order) > size:
                notes.append(f"{len(order)}개 중 많은 순서로 {size}개만 보였습니다.")
            if a < b and by != "year":
                notes.append("여러 해를 더한 값입니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = subsidy_source("중앙부처별보조금예산현황", years)
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def subsidy_projects(year: int, ministry: str = "문화체육관광부", keyword: str | None = None, section: str | None = None, rows: int = 30, page: int = 1) -> dict[str, Any]:
        """한 부처의 국고보조사업과 예산을 큰 순서로 찾는다(내역사업 단위, 단위 억원).

        - year: 사업연도(2017년부터), ministry: 부처 이름 전체(기본 '문화체육관광부', 예 '국가유산청')
        - keyword: 내역·세부·단위사업, 프로그램 이름에 들어 있는 낱말. 띄어 쓰면 모두 들어 있는 것만(예 '지역 축제')
        - section: 부문 일부(예 '관광', '체육', '문화예술')
        - rows: 한 쪽 줄 수(기본 30, 최대 200), page: 쪽 번호
        원자료에 겹쳐 있는 줄을 바로잡은 값이다. 어느 단체가 얼마를 받았는지는 subsidy_data의 '보조사업현황'에서 본다.
        """

        async def run() -> dict[str, Any]:
            client, y = get_ext_client("subsidy"), int(year)
            got = await client.every(subsidy.BY_ITEM, {"bsnsyear": str(y), "jrsd_nm": ministry.strip()})
            n = await client.repeats(y) if got["items"] else 0
            words = [_squash(w) for w in (keyword or "").split()]
            hit = []
            for key, times in subsidy.unfold(got["items"]).items():
                r = dict(key)
                name = _squash(" ".join(str(r.get(k) or "") for k in ("DTLBZ_NM", "DTBZ_NM", "UBZ_NM", "PROGRM_NM")))
                if all(w in name for w in words) and _squash(section) in _squash(r.get("SECT_NM")):
                    hit.append((float(to_number(r.get("BGAMT")) or 0) * times / n, times, r))
            hit.sort(key=lambda h: (-h[0], str(h[2].get("DTLBZ_NM"))))
            size, pg = _clamp(rows, 1, 200), max(1, int(page))
            part = hit[(pg - 1) * size: pg * size]
            out: dict[str, Any] = {
                "year": y, "ministry": ministry, "keyword": keyword, "section": section, "matched": len(hit), "matched_budget": _eok(sum(h[0] for h in hit)), "unit": "억원", "page": pg,
                "projects": [{k: v for k, v in {"name": r.get("DTLBZ_NM"), "budget": _eok(v), "detail_project": r.get("DTBZ_NM"), "unit_project": r.get("UBZ_NM"), "program": r.get("PROGRM_NM"), "section": r.get("SECT_NM"),
                              "expense": r.get("EXTI_NM"), "account": r.get("ACCNUT_NM"), "changed_in_year": f"{n}번 중 {t}번만 있음" if t % n else None}.items() if v is not None} for v, t, r in part],
                "repeats": n, "cautions": [SCOPE, FIXED] + ([THIS_YEAR] if y >= date.today().year else []) + ([MOVING] if n and any(t % n for _, t, _ in hit) else []),
            }
            if len(got["items"]) < got["total"]:
                out["cautions"].append(f"자료가 많아 {got['total']:,}줄 중 {len(got['items']):,}줄만 읽었습니다. 합계는 실제보다 작습니다.")
            if not hit:
                out["note"] = "맞는 사업이 없습니다. 부처 이름이 정확한지 보고 낱말을 줄여 보세요." if got["items"] else f"{y}년 '{ministry}' 자료가 없습니다. 부처 이름은 정확히 같아야 하고(이름이 바뀐 부처는 그해 이름), 자료는 {FIRST}년부터 있습니다."
            elif len(hit) > pg * size:
                out["note"] = f"{len(hit):,}개 중 {len(part)}개를 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = subsidy_source("비목별보조금예산현황", str(y))
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def subsidy_data(dataset: str | None = None, year: int | None = None, params: dict[str, Any] | None = None, rows: int = 30, page: int = 1) -> dict[str, Any]:
        """국고보조금의 보조사업·수행기관, 공모사업, 보조사업자 수, 보조금으로 산 재산 등을 원자료 그대로 조회한다. dataset을 비우면 쓸 수 있는 목록과 조건을 보여 준다.

        - dataset: 보조사업현황(사업별 수행기관과 국비·지방비·자부담) | 공모사업(공고, 접수 기간, 지원 대상) | 중앙부처별보조사업자현황 | 분야부문별보조사업자현황 | 내역사업현황(예산현액) | 보조사업자정보공시목록 | 중요재산정보공시목록
        - year: 사업연도(중요재산은 취득연도)
        - params: 조건 {이름: 값}. 보조사업현황은 jrsd_nm(부처 이름 전체, 비우면 문화체육관광부), ddtlbz_nm(보조사업명 일부, 예 '축제'), exc_instt_nm(수행기관명). 공모사업은 realm_nm('문화및관광'), pssrp_instt_nm(공모기관)
        - rows: 한 쪽 줄 수(기본 30, 최대 200), page: 쪽 번호
        기관 서버가 느려 처음에는 1분 가까이 걸릴 수 있다. 예산 합계는 이 도구로 더하지 말고 subsidy_budget을 쓴다. unit_note의 단위를 지킨다.
        """

        async def run() -> dict[str, Any]:
            usable = [d for d in subsidy.operations() if d["id"] not in subsidy.BUDGET]
            if not (dataset or "").strip():
                return {"datasets": [{"dataset": d["name"], "params": {p["name"]: p["label"] for p in d["params"]}, "fields": [f["label"] for f in d["fields"]][:14]} for d in usable],
                        "note": "예산은 subsidy_budget(합계)과 subsidy_projects(사업별)로 봅니다."}
            d = subsidy.find(dataset)
            if d is None:
                raise ToolError(f"'{dataset}' 자료가 없습니다. 쓸 수 있는 자료: {', '.join(x['name'] for x in usable)}")
            if d["id"] in subsidy.BUDGET:
                raise ToolError(f"{d['name']}은 원자료에 같은 줄이 겹쳐 있어 그대로 쓰면 예산이 부풀려집니다. subsidy_budget이나 subsidy_projects를 쓰세요.")
            if not year:
                raise ToolError("year(사업연도)를 넣어 주세요.")
            names = {p["name"] for p in d["params"]}
            q = {str(k).strip().lower(): str(v).strip() for k, v in (params or {}).items() if v is not None and str(v).strip()}
            if bad := [k for k in q if k not in names]:
                raise ToolError(f"{d['name']}에 없는 조건: {', '.join(bad)}. 쓸 수 있는 조건: " + ", ".join(f"{p['name']}({p['label']})" for p in d["params"]))
            q = {**{k: str(int(year)) for k in ("bsnsyear", "fiscal_year", "acyr") if k in names}, **q}
            if d["id"] == "T_OPD_ASBS_IFPBNT":
                q.setdefault("jrsd_nm", "문화체육관광부")
            if d["id"] == "T_OPD_ABZM_IFPBNT_LIST":
                q.setdefault("ifpbnt_sys_se_nm", "일반보조시설")
            size, pg = _clamp(rows, 1, 200), max(1, int(page))
            got = await get_ext_client("subsidy").fetch(d["id"], q, pg, size)
            cut = lambda v: v[:500] + "…" if isinstance(v, str) and len(v) > 500 else v  # noqa: E731
            items = [{k: cut(v) for k, v in r.items() if k not in subsidy.HIDDEN and v not in (None, "")} for r in got["items"]]
            seen = list(dict.fromkeys(k for r in items for k in r))
            labels = {f["name"]: f["label"] for f in d["fields"]}
            out: dict[str, Any] = {"dataset": d["name"], "params": q, "matched": got["total"], "page": pg, "rows": items, "fields": {k: labels.get(k, k) for k in seen}, "cautions": []}
            if d["id"] in UNITS:
                out["unit_note"] = UNITS[d["id"]]
            odd = [k for k, v in q.items() if k.upper() in labels and any(_squash(v) not in _squash(r.get(k.upper())) for r in got["items"])]
            if odd:
                out["cautions"].append(f"기관 서버가 {', '.join(odd)} 조건을 제대로 거르지 않았습니다. matched를 조건에 맞는 건수로 쓰지 마세요.")
            if d["id"] == "T_OPD_PBNS":
                out["cautions"].append("같은 공고가 두 번 이상 들어 있는 경우가 있습니다. 신청하려면 공고 원문을 꼭 확인해야 합니다.")
            if not items:
                out["note"] = "조건에 맞는 자료가 없습니다. 부처·분야 이름은 정확히 같아야 합니다. 다른 해도 확인해 보세요."
            elif got["total"] > pg * size:
                out["note"] = f"{got['total']:,}건 중 {len(items)}건입니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = subsidy_source(d["name"], str(year))
            return out

        return await _guard(run)
