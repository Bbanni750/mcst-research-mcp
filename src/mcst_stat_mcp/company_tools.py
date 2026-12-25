"""기업 도구: company_search, company_finance. server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY(활용신청 두 건 필요)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import company
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client
from .gokr import drop_empty

MAX_COMPANIES = 10
STATEMENTS = {"auto": None, "consolidated": company.CONSOLIDATED, "separate": company.SEPARATE}
COVER = "재무정보가 공개된 기업만 나옵니다. 작은 회사는 없는 경우가 많아, 여기 나온 기업을 더해 문화체육관광 산업 전체의 규모로 쓰면 안 됩니다."
BLANK = "값이 없는 칸은 원자료가 비었거나 0인 경우입니다. 0원이었다는 뜻으로 읽지 말고 전자공시(dart.fss.or.kr)에서 확인해야 합니다."
MIXED = "연결재무제표(자회사 포함)와 별도재무제표(그 회사만)가 섞여 있습니다. statement가 다른 기업끼리 크기를 바로 견주면 안 됩니다."
ADVICE = "과거 실적을 보여 주는 자료이며 투자 판단의 근거로 쓰는 용도가 아닙니다."


def company_source(dataset: str, link: str, years: str | None = None) -> dict[str, Any]:
    return drop_empty({
        "provider": "금융위원회(공공데이터포털)", "dataset": dataset, "years": years, "link": link, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 금융위원회, {dataset}, 공공데이터포털 {link}", "license_note": "이용허락범위 제한 없음(공공데이터포털 표시).", "notice": "금융위원회와 무관한 비공식 도구입니다.",
    })


def _brief(c: dict[str, Any]) -> dict[str, Any]:
    return drop_empty({k: c.get(k) for k in ("crno", "name", "short_name", "market", "address", "other_names")})


def _eok(v: Any) -> float | None:
    return round(v / 1e8, 1) if isinstance(v, (int, float)) else None


def _pct(a: Any, b: Any) -> float | None:
    return round(a / b * 100, 1) if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b > 0 else None


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def company_search(name: str, limit: int = 10) -> dict[str, Any]:
        """회사 이름으로 법인등록번호와 기본 정보(시장 구분, 주소, 설립일, 직원 수, 지난 이름)를 찾는다(금융위원회 기업기본정보).

        - name: 회사 이름(예 '하이브', '하나투어'). 등기 이름이 한글이라 'CJ ENM' 같은 영문 약자는 한글 소리로 바꿔 다시 찾는다. 못 찾으면 정식 이름으로 찾는다
        - limit: 보일 회사 수(기본 10, 최대 50)
        업종으로는 찾을 수 없다(원자료의 업종 칸이 거의 비어 있음). 이름이 같은 회사가 많으니 주소와 시장 구분으로 맞는 회사인지 확인한다. 재무는 company_finance로 본다.
        """

        async def run() -> dict[str, Any]:
            if len(company.core(name)) < 2:
                raise ToolError("회사 이름을 두 글자 이상 넣어 주세요.")
            got = await get_ext_client("company").by_name(name)
            found, size = got["companies"], _clamp(limit, 1, 50)
            notes = []
            if not found:
                notes.append("맞는 회사가 없습니다. 등기된 정식 이름(한글)으로 다시 찾아보세요.")
            elif len(found) > size:
                notes.append(f"{len(found):,}곳 중 {size}곳입니다. 이름이 같은 곳과 상장사를 앞에 놓았습니다.")
            if got["truncated"]:
                notes.append("비슷한 이름이 너무 많아 일부만 살폈습니다. 이름을 더 길게 넣어 주세요.")
            return drop_empty({"name": name, "searched_as": got["searched"], "matched": len(found), "same_name": len(got["exact"]), "companies": [drop_empty(c) for c in found[:size]], "note": " ".join(notes),
                               "source": company_source("기업기본정보", company.INFO_URL)}) | {"matched": len(found)}

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def company_finance(companies: list[str], start_year: int | None = None, end_year: int | None = None, statement: str = "auto") -> dict[str, Any]:
        """기업들의 연도별 매출, 영업이익, 순이익, 자산, 부채, 부채비율을 나란히 보여 준다(금융위원회 기업 재무정보, 단위 억원).

        - companies: 회사 이름이나 13자리 법인등록번호 목록(최대 10곳, 예 ['하이브', '하나투어']). 이름이 같은 회사가 여럿이면 unresolved에 후보를 준다. 그때는 법인등록번호로 다시 부른다
        - start_year, end_year: 사업연도. 비우면 최근 5년
        - statement: auto(연결이 있으면 연결, 없으면 별도) | consolidated(연결, 자회사 포함) | separate(별도, 그 회사만)
        cautions를 함께 알리고, 어떤 재무제표인지(statement) 밝힌다. 산업 전체 규모는 문화셈터의 콘텐츠산업조사 같은 통계를 쓴다. 투자 조언에 쓰지 않는다.
        """

        async def run() -> dict[str, Any]:
            if statement not in STATEMENTS:
                raise ToolError(f"statement는 {', '.join(STATEMENTS)} 중 하나여야 합니다.")
            asked = list(dict.fromkeys(str(c).strip() for c in companies if str(c).strip()))
            if not 1 <= len(asked) <= MAX_COMPANIES:
                raise ToolError(f"companies에 회사를 1~{MAX_COMPANIES}곳 넣어 주세요.")
            b = int(end_year or date.today().year)
            a = int(start_year or b - 5)
            if a > b:
                raise ToolError("start_year가 end_year보다 뒤입니다.")
            client = get_ext_client("company")
            rows, who, unresolved, missing, done = [], [], [], [], {}
            for q in asked:
                crno, note = company.as_crno(q), None
                if crno is None:
                    if len(company.core(q)) < 2:
                        raise ToolError(f"'{q}': 회사 이름을 두 글자 이상 넣어 주세요.")
                    got = await client.by_name(q)
                    exact = got["exact"]
                    onlist = [c for c in exact if company.listed(c)]
                    if len(exact) > 1 and len(onlist) == 1:
                        note = f"이름이 같은 회사가 {len(exact)}곳이라 상장사를 골랐습니다."
                        exact = onlist
                    if len(exact) != 1:
                        unresolved.append({"asked": q, "reason": "이름이 같은 회사가 여럿입니다." if exact else "이름이 정확히 같은 회사가 없습니다.", "candidates": [_brief(c) for c in (exact or got["companies"])[:8]]})
                        continue
                    crno = exact[0]["crno"]
                if crno in done:
                    missing.append(f"'{q}'은 {done[crno]}과 같은 회사라 한 번만 보였습니다")
                    continue
                c = await client.by_crno(crno)
                name = (c or {}).get("name") or q
                done[crno] = name
                all_rows = await client.summary(crno)
                have = {r["statement"] for r in all_rows if a <= r["year"] <= b}
                kind = STATEMENTS[statement] or (company.CONSOLIDATED if company.CONSOLIDATED in have else company.SEPARATE)
                mine = [r for r in all_rows if a <= r["year"] <= b and r["statement"] == kind]
                who.append(drop_empty({"asked": q, "name": name, "crno": crno, "market": (c or {}).get("market"), "statement": kind if mine else None, "note": note}))
                if not mine:
                    spans = sorted({r["year"] for r in all_rows})
                    missing.append(f"{name}: 조건에 맞는 재무정보 없음" + (f"(있는 해 {spans[0]}~{spans[-1]}, 있는 구분 {', '.join(sorted({r['statement'] for r in all_rows}))})" if spans else ""))
                for r in mine:
                    rows.append({"company": name, "year": r["year"], "statement": kind, "closing_date": r["closing_date"], **({} if r["currency"] == "KRW" else {"currency": r["currency"]}),
                                 **{k: _eok(r[k]) for k in company.MONEY.values()}, "operating_margin_pct": _pct(r["operating_profit"], r["sales"]), "debt_ratio_pct": _pct(r["liabilities"], r["equity"])})
            cautions = [COVER, ADVICE]
            if any(v is None for r in rows for v in r.values()):
                cautions.append(BLANK)
            if len({r["statement"] for r in rows}) > 1:
                cautions.append(MIXED)
            if any("currency" in r for r in rows):
                cautions.append("currency가 적힌 줄은 원화가 아니라 그 통화의 억 단위입니다. 원화 기업과 견주면 안 됩니다.")
            if any(not str(r["closing_date"]).endswith("1231") for r in rows):
                cautions.append("결산 기준일(closing_date)이 12월 말이 아닌 줄이 있습니다. 다른 회사와 기간이 다릅니다.")
            years = f"{a}~{b}"
            out = drop_empty({"years": years, "unit": "억원", "companies": who, "rows": rows, "unresolved": unresolved, "cautions": cautions,
                              "fields": {"sales": "매출액", "operating_profit": "영업이익", "pretax_profit": "세전이익(원자료 이름은 포괄손익계산금액)", "net_profit": "당기순이익", "assets": "총자산", "liabilities": "총부채", "equity": "총자본", "capital": "자본금",
                                         "operating_margin_pct": "영업이익률(%, 이 도구가 계산)", "debt_ratio_pct": "부채비율(%, 이 도구가 계산: 총부채÷총자본)"}, "note": ". ".join(missing)})
            out["source"] = company_source("기업 재무정보(요약재무제표)", company.SITE_URL, years)
            return out

        return await _guard(run)
