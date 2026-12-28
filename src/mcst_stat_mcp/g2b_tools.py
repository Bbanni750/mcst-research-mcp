"""나라장터 도구: bid_search, bid_result, contract_search. 키는 DATA_GO_KR_API_KEY(활용신청 필요)."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import g2b
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client, parse_date
from .gokr import drop_empty

KINDS = ("물품", "용역", "공사", "외자")
ORG_NOTE = "문화·체육·관광 기관은 발주(수요)기관의 이름으로 이 도구가 고른 것이며 공식 목록이 아닙니다. 시청·구청이 직접 발주한 문화 사업은 들어 있지 않습니다."
SCOPE = "나라장터에 올라온 건만 있습니다. 나라장터를 거치지 않은 계약은 빠져 있어 기관의 전체 지출로 볼 수 없습니다."
UNIT_PRICE = "단가계약의 추정가격은 물건 하나의 값일 수 있어, 다른 건과 더하거나 견주면 안 됩니다."
BUDGET = "배정예산(budget)이 비어 있는 공고가 많습니다. 빈칸은 0원이 아니라 표시가 없다는 뜻입니다. 정정·취소가 잦으니 신청 전에 link의 원문을 확인해야 합니다."
NO_CLOSE = "closes가 없는 공고는 기관이 마감 일시를 적지 않은 것입니다(협상에 의한 계약에 많음). 개찰 일시(opens)로 마감 여부를 짐작했으니 원문에서 마감을 확인하세요."
CHANGED = "차수가 01 이상인 건은 전에 맺은 계약을 바꾼 것이며, 바꾼 날에 전체 금액이 다시 올라옵니다. 새로 맺은 계약만 더하려면 new_only=True로 다시 부르세요."
MULTI = "amount는 이번 계약(차수)의 금액이고 total_amount는 여러 해에 걸친 전체 금액입니다. 둘을 섞어 더하지 마세요."


def g2b_source(dataset: str, period: str) -> dict[str, Any]:
    return {
        "provider": "조달청(공공데이터포털)", "dataset": f"나라장터 공공데이터개방표준서비스({dataset})", "period": period, "link": g2b.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 조달청, 나라장터 공공데이터개방표준서비스({dataset}), 공공데이터포털 {g2b.SITE_URL}", "license_note": "이용허락범위 제한 없음(공공데이터포털 표시).",
        "notice": "조달청과 무관한 비공식 도구입니다.",
    }


def _period(start: str | None, end: str | None, days: int, most: int) -> tuple[date, date]:
    b = parse_date(end, "end_date") or (date.today() if start is None else None)
    a = parse_date(start, "start_date") or (b - timedelta(days - 1) if b else None)
    b = b or min(a + timedelta(days - 1), date.today())  # type: ignore[operator]
    if a > b:  # type: ignore[operator]
        raise ToolError("start_date가 end_date보다 늦습니다.")
    if (b - a).days + 1 > most:  # type: ignore[operator]
        raise ToolError(f"기관이 하루치씩만 주어 한 번에 {most}일까지 볼 수 있습니다. 기간을 나눠 부르세요.")
    return a, b  # type: ignore[return-value]


def _kind(kind: str | None, usable: tuple[str, ...] = KINDS) -> str | None:
    k = (kind or "").strip()
    if k and k not in usable:
        raise ToolError(f"kind는 {', '.join(usable)} 중 하나여야 합니다.")
    return k or None


def _match(r: dict[str, Any], words: list[str], org: str, orgs: tuple[str, ...]) -> bool:
    name = g2b.squash(r.get("name")).lower()
    return all(w in name for w in words) and (not org or any(org in g2b.squash(r.get(k)).lower() for k in orgs))


def _left(got: dict[str, Any]) -> list[str]:
    return [f"시간이 오래 걸려 {', '.join(sorted(got['left']))} 자료는 읽지 못했습니다. 그 날짜만 다시 부르세요."] if got["left"] else []


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def bid_search(keyword: str | None = None, organization: str | None = None, start_date: str | None = None, end_date: str | None = None, kind: str | None = None, culture_only: bool = False,
                         open_only: bool = False, include_cancelled: bool = False, rows: int = 20, page: int = 1) -> dict[str, Any]:
        """나라장터 입찰공고를 낱말·발주기관·기간으로 찾는다(조달청). 마감이 가까운 순서로 보여 준다.

        - keyword: 공고 이름에 들어 있는 낱말. 띄어 쓰면 모두 들어 있는 것만(예 '축제 대행')
        - organization: 발주기관 이름 일부(예 '국립중앙박물관', '한국관광공사')
        - start_date, end_date: 공고가 올라온 날(예 '2026-12-21'). 비우면 최근 7일. 한 번에 최대 14일
        - kind: 물품 | 용역 | 공사 | 외자
        - culture_only: True면 문화체육관광부·국가유산청과 소속·산하기관, 지역 문화재단·관광공사·체육회의 공고만
        - open_only: True면 아직 마감되지 않은 공고만, include_cancelled: True면 취소된 공고도
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        낙찰 결과는 bid_result, 맺은 계약은 contract_search로 본다. 금액 단위는 원이다. cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            a, b = _period(start_date, end_date, 7, 14)
            k, words, org = _kind(kind), [g2b.squash(w).lower() for w in (keyword or "").split()], g2b.squash(organization).lower()
            got = await get_ext_client("g2b").span(g2b.BID, a, b)
            now, hit, cancelled = datetime.now().strftime("%Y-%m-%d %H:%M"), [], 0
            for r in g2b.latest(got["rows"]):
                group = g2b.culture_group(r["org"]) or g2b.culture_group(r["notice_org"])
                if (k and r["kind"] != k) or (culture_only and not group) or not _match(r, words, org, ("org", "notice_org")):
                    continue
                if r["status"] == "취소공고" and not include_cancelled:
                    cancelled += 1
                    continue
                closes = g2b.deadline(r)
                if open_only and (closes is None or closes < now or r["status"] == "취소공고"):
                    continue
                hit.append((closes is None or closes < now, closes or "", r, group))
            hit.sort(key=lambda h: (h[0], h[1] if not h[0] else "", h[2]["no"]))
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            part = hit[(pg - 1) * size: pg * size]
            out: dict[str, Any] = {
                "period": f"{a}~{b}", "matched": len(hit), "still_open": sum(not h[0] for h in hit), "by_kind": dict(Counter(h[2]["kind"] for h in hit)), "unit": "원", "page": pg,
                "bids": [drop_empty({"no": f"{r['no']}-{r['ord']}", "name": r["name"], "status": r["status"], "kind": r["kind"], "organization": r["org"], "notice_organization": r["notice_org"] if r["notice_org"] != r["org"] else None,
                                     "culture_group": "/".join(g) if g else None, "posted": r["date"], "closes": c if r["close_date"] else None, "closed": done, "opens": " ".join(x for x in (r["open_date"], r["open_time"]) if x), "budget": r["budget"] or None,
                                     "estimated_price": r["estimate"] or None, "price_type": r["price_type"], "contract_method": r["method"], "award_method": r["decision"], "regions": r["regions"], "link": r["link"]}) for done, c, r, g in part],
                "cautions": [BUDGET, *([NO_CLOSE] if any(not h[2]["close_date"] for h in part) else []), *([UNIT_PRICE] if any("단가" in str(h[2]["price_type"]) for h in part) else []), *([ORG_NOTE] if culture_only else []), *_left(got)],
            }
            if cancelled:
                out["cancelled_hidden"] = cancelled
            if not hit:
                out["note"] = "맞는 공고가 없습니다. 낱말을 줄이거나 기간을 넓혀 보세요. 올라온 날 기준이라 마감이 남은 공고도 오래전에 올라왔을 수 있습니다."
            elif len(hit) > pg * size:
                out["note"] = f"{len(hit):,}건 중 {len(part)}건입니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = g2b_source("입찰공고정보", f"{a}~{b}")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def bid_result(notice_no: str, kind: str, open_date: str, open_time: str | None = None, rows: int = 10) -> dict[str, Any]:
        """입찰공고 하나의 개찰·낙찰 결과를 본다(조달청 나라장터). 낙찰 업체, 낙찰 금액, 참가 업체 수와 상위 순위.

        - notice_no: 입찰공고번호(예 'R26BK01915254'). bid_search 결과의 no에서 앞부분
        - kind: 물품 | 용역 | 공사
        - open_date: 개찰일(예 '2026-12-22'), open_time: 개찰 시각(예 '11:00'). bid_search의 opens에 있다. 시각을 함께 넣어야 빠르다
        - rows: 보여 줄 순위 수(기본 10, 최대 50)
        기관이 공고번호로 찾는 기능을 주지 않아 같은 시각에 개찰한 자료를 차례로 읽는다. complete가 false면 다 읽지 못한 것이므로 결과가 없다고 말하지 않는다.
        """

        async def run() -> dict[str, Any]:
            k, d = _kind(kind, tuple(g2b.KINDS)), parse_date(open_date, "open_date")
            no, clock = notice_no.strip().split("-")[0], "".join(c for c in (open_time or "") if c.isdigit())
            if not k or d is None or not no:
                raise ToolError("notice_no, kind(물품·용역·공사), open_date를 모두 넣어 주세요.")
            if clock and (len(clock) != 4 or clock[:2] > "23" or clock[2:] > "59"):
                raise ToolError("open_time은 '11:00'처럼 적어 주세요.")
            got = await get_ext_client("g2b").result(no, k, d.strftime("%Y%m%d") + clock)
            L = [r for r in got["rows"] if str(r["ord"]) == max(str(x["ord"]) for x in got["rows"])]
            out: dict[str, Any] = {"notice_no": no, "opened": f"{d} {open_time or ''}".strip(), "complete": got["complete"], "unit": "원"}
            if L:
                won = [r for r in L if r["won"] == "Y"]
                w, ranked = (won[0] if won else None), sorted((r for r in L if r["rank"]), key=lambda r: r["rank"])
                out |= drop_empty({"name": L[0]["name"], "organization": L[0]["org"], "result": ", ".join(f"{a} {n}줄" for a, n in Counter(r["result"] for r in L).items()), "bidders": sum(bool(r["company"]) for r in L),
                                   "reserve_price": L[0]["reserve_price"], "base_amount": L[0]["base_amount"], "lowest_rate_pct": L[0]["lowest_rate"]})
                out["winner"] = drop_empty({"company": w["final_company"] or w["company"], "amount": w["final_amount"] or w["bid"], "rate_pct": w["final_rate"] or w["rate"], "decided": w["final_date"]}) if w else None
                out["ranking"] = [drop_empty({"rank": r["rank"], "company": r["company"], "bid": r["bid"], "rate_pct": r["rate"], "note": r["note"] if r["note"] != "정상" else None}) for r in ranked[:_clamp(rows, 1, 50)]]
                if not w:
                    out["note"] = "아직 낙찰자가 정해지지 않았거나 유찰된 공고입니다. 1순위가 곧 낙찰자는 아닙니다."
            elif got["complete"]:
                out["note"] = "이 개찰일·시각에서 그 공고를 찾지 못했습니다. 개찰이 미뤄졌거나 시각이 다를 수 있으니 open_time을 비우거나 다른 날짜로 다시 찾아보세요."
            if not got["complete"]:
                out["cautions"] = [f"같은 때 개찰한 자료가 많아 {got['pages']}쪽 중 {got['read']}쪽만 읽었습니다. 여기 없다고 결과가 없는 것은 아닙니다. open_time을 분까지 넣거나 공고 원문에서 확인하세요."]
            out["source"] = g2b_source("낙찰정보", f"{d} 개찰")
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def contract_search(keyword: str | None = None, organization: str | None = None, start_date: str | None = None, end_date: str | None = None, kind: str | None = None, culture_only: bool = False,
                              private_only: bool = False, new_only: bool = False, min_amount: int | None = None, notice_no: str | None = None, rows: int = 20, page: int = 1) -> dict[str, Any]:
        """나라장터에서 맺은 계약을 낱말·발주기관·금액으로 찾는다(조달청). 금액이 큰 순서. 기관별·계약 방법별 합계도 준다.

        - keyword: 계약 이름에 들어 있는 낱말. 띄어 쓰면 모두 들어 있는 것만
        - organization: 발주기관 이름 일부
        - start_date, end_date: 계약을 맺은 날. 비우면 어제 하루. 한 번에 최대 5일(하루 약 12,000건이라 하루에 10~20초 걸린다)
        - kind: 물품 | 용역 | 공사 | 외자
        - culture_only: True면 문화체육관광부·국가유산청과 소속·산하기관, 지역 문화재단·관광공사·체육회의 계약만
        - private_only: True면 수의계약만, new_only: True면 전에 맺은 계약을 바꾼 것(차수 01 이상)을 빼고 새로 맺은 것만
        - min_amount: 이 금액(원) 이상만, notice_no: 그 입찰공고로 맺은 계약만
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        수의계약은 법이 정한 사유로 경쟁 없이 맺는 계약이며, 그 자체가 문제라는 뜻이 아니다. cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            yesterday = (date.today() - timedelta(1)).isoformat()
            a, b = _period(start_date or (None if end_date else yesterday), end_date or (None if start_date else yesterday), 1, 5)
            k, words, org, bid = _kind(kind), [g2b.squash(w).lower() for w in (keyword or "").split()], g2b.squash(organization).lower(), (notice_no or "").strip().split("-")[0]
            got = await get_ext_client("g2b").span(g2b.CONTRACT, a, b)
            hit = [r for r in g2b.latest(got["rows"]) if (not k or r["kind"] == k) and (not private_only or r["method"] == "수의계약") and (not new_only or g2b.is_new(r)) and (r["amount"] or 0) >= (min_amount or 0) and (not bid or r["bid_no"] == bid)
                   and _match(r, words, org, ("org", "contract_org")) and (not culture_only or g2b.culture_group(r["org"]) or g2b.culture_group(r["contract_org"]))]
            hit.sort(key=lambda r: (-(r["amount"] or 0), r["no"]))
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            part, by_org, by_method = hit[(pg - 1) * size: pg * size], Counter(), {}
            for r in hit:
                by_org[r["org"]] += r["amount"] or 0
                m = by_method.setdefault(r["method"] or "표시 없음", {"count": 0, "amount": 0})
                m["count"], m["amount"] = m["count"] + 1, m["amount"] + (r["amount"] or 0)
            out: dict[str, Any] = {
                "period": f"{a}~{b}", "matched": len(hit), "total": sum(r["amount"] or 0 for r in hit), "unit": "원", "by_method": by_method, "top_organizations": [{"organization": o, "amount": v} for o, v in by_org.most_common(10)], "page": pg,
                "contracts": [drop_empty({"no": f"{r['no']}-{r['ord']}", "name": r["name"], "date": r["date"], "kind": r["kind"], "amount": r["amount"], "total_amount": r["total_amount"] if r["total_amount"] != r["amount"] else None,
                                          "method": r["method"], "changed": None if g2b.is_new(r) else True, "legal_basis": r["reason"], "term": r["term"], "organization": r["org"], "contract_organization": r["contract_org"] if r["contract_org"] != r["org"] else None,
                                          "organization_type": r["org_type"], "company": r["company"], "notice_no": r["bid_no"], "link": r["link"]}) for r in part],
                "cautions": [SCOPE, MULTI, *([CHANGED] if any(not g2b.is_new(r) for r in hit) else []), *([ORG_NOTE] if culture_only else []), *_left(got)],
            }
            if not hit:
                out["note"] = "맞는 계약이 없습니다. 낱말을 줄이거나 다른 날짜를 보세요."
            elif len(hit) > pg * size:
                out["note"] = f"{len(hit):,}건 중 {len(part)}건입니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = g2b_source("계약정보", f"{a}~{b}")
            return out

        return await _guard(run)
