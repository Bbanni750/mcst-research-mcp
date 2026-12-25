"""금융위원회 기업기본정보·기업 재무정보(공공데이터포털) Open API 호출 담당.

명세: https://www.data.go.kr/data/15043184/openapi.do (기업기본정보), https://www.data.go.kr/data/15043459/openapi.do (재무정보) (2026-12-25 확인)
- 두 자료는 활용신청이 따로다. 이용허락범위 제한 없음, 개발계정 하루 10,000건
- 실제 호출로 확인한 것(2026-12-25):
  · 재무정보는 법인등록번호(crno)로만 찾는다. 기업기본정보는 이름 일부로 찾을 수 있으나 등기 이름(한글)이어야 한다('SM'은 0건, '에스엠'은 4,620줄)
  · 기업기본정보는 한 회사가 바뀐 때마다 여러 줄이다(하이브 19줄, 옛 이름 포함). lastOpegDt가 가장 늦은 줄을 쓴다. 업종은 거의 비어 있다
  · iclsPalClcAmt는 이름이 '포괄손익계산금액'이지만 손익계산서의 법인세차감전순이익과 같은 값이었다
  · 매출액·영업이익·세전이익·자본금에 0이 들어 있으면 빈칸으로 본다(하나투어 2019년 연결 매출, CJ ENM 2017년 별도 매출이 0)
  · 외화로 낸 회사가 섞여 있다(curCd). basDt는 결산 기준일이라 12월이 아닐 수 있다
"""

from __future__ import annotations

import re
from typing import Any

from .extbase import to_number
from .gokr import JsonClient, drop_empty

BASE_URL = "https://apis.data.go.kr/1160100/service/"
INFO_URL = "https://www.data.go.kr/data/15043184/openapi.do"
SITE_URL = "https://www.data.go.kr/data/15043459/openapi.do"
OUTLINE, SUMMARY = "GetCorpBasicInfoService_V2/getCorpOutline_V2", "GetFinaStatInfoService_V2/getSummFinaStat_V2"
CONSOLIDATED, SEPARATE = "연결", "별도"
MONEY = {"enpSaleAmt": "sales", "enpBzopPft": "operating_profit", "iclsPalClcAmt": "pretax_profit", "enpCrtmNpf": "net_profit",
         "enpTastAmt": "assets", "enpTdbtAmt": "liabilities", "enpTcptAmt": "equity", "enpCptlAmt": "capital"}
LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 제트".split(), strict=True))
FORMS = re.compile(r"주식회사|유한책임회사|유한회사|합자회사|합명회사|\((?:주|유|합자|합명|사|재)\)|㈜|\s")


def core(name: str | None) -> str:
    """'(주)하이브', '주식회사 하이브' → '하이브'"""
    return FORMS.sub("", name or "").upper()


def spoken(name: str) -> str:
    """'SM엔터테인먼트' → '에스엠엔터테인먼트' (등기 이름은 한글이다)"""
    return "".join(LETTERS.get(c, c) for c in name.upper())


def as_crno(value: str) -> str | None:
    d = re.sub(r"[\s\-]", "", value)
    return d if re.fullmatch(r"\d{13}", d) else None


def merge(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """회사마다 한 줄: 가장 최근 정보와 지난 이름들"""
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if as_crno(str(r.get("crno") or "")) and set(r["crno"]) != {"0"}:
            by.setdefault(r["crno"], []).append(r)
    out = []
    for crno, rs in by.items():
        rs.sort(key=lambda r: (str(r.get("lastOpegDt") or ""), str(r.get("fstOpegDt") or "")), reverse=True)
        pick = lambda k: next((r[k] for r in rs if r.get(k) not in (None, "", "0")), None)  # noqa: E731, B023
        names = list(dict.fromkeys(r["corpNm"] for r in rs if r.get("corpNm")))
        out.append({"crno": crno, "name": names[0] if names else None, "short_name": pick("enpPbanCmpyNm"), "english_name": pick("corpEnsnNm"), "market": rs[0].get("corpRegMrktDcdNm") or pick("corpRegMrktDcdNm"),
                    "industry": pick("sicNm"), "main_business": pick("enpMainBizNm"), "address": pick("enpBsadr"), "founded": pick("enpEstbDt"), "employees": to_number(pick("enpEmpeCnt")),
                    "homepage": pick("enpHmpgUrl"), "as_of": rs[0].get("lastOpegDt"), "other_names": names[1:]})
    return out


def listed(c: dict[str, Any]) -> bool:
    return c.get("market") in ("유가", "코스닥", "코넥스")


def same_name(c: dict[str, Any], key: str) -> bool:
    return key in {core(c["name"]), core(c["short_name"]), *map(core, c["other_names"])}


class CompanyClient(JsonClient):
    PROVIDER = "금융위원회 기업정보"
    BASE_URL = BASE_URL
    NOT_APPLIED = (f"이 인증키로는 기업정보를 쓸 수 없습니다. 공공데이터포털에서 '금융위원회_기업기본정보'({INFO_URL})와 '금융위원회_기업 재무정보'({SITE_URL})를 "
                   "둘 다 활용신청했는지 확인해 주세요. 승인 직후에는 1시간쯤 걸릴 수 있습니다.")

    async def by_name(self, name: str) -> dict[str, Any]:
        """이름으로 찾기. 이름이 같은 회사, 상장사 순서로 놓는다."""
        tries = list(dict.fromkeys([FORMS.sub("", name), spoken(FORMS.sub("", name))]))
        got: dict[str, Any] = {"items": [], "truncated": False}
        used = tries[0]
        for t in tries:
            if t:
                got, used = await self.pages(OUTLINE, {"resultType": "json", "corpNm": t}, "getCorpOutline", 6), t
            if got["items"]:
                break
        found = merge(got["items"])
        keys = {core(name), core(used)}
        found.sort(key=lambda c: (not any(same_name(c, k) for k in keys), not listed(c), len(c["name"] or ""), c["name"] or ""))
        return {"companies": found, "exact": [c for c in found if any(same_name(c, k) for k in keys)], "searched": used, "truncated": got["truncated"]}

    async def by_crno(self, crno: str) -> dict[str, Any] | None:
        got = merge((await self.pages(OUTLINE, {"resultType": "json", "crno": crno}, "getCorpOutline", 2))["items"])
        return got[0] if got else None

    async def summary(self, crno: str) -> list[dict[str, Any]]:
        """연도별 요약 재무. 같은 해·같은 구분이 겹치면 결산 기준일이 늦은 것만 쓴다."""
        got = await self.pages(SUMMARY, {"resultType": "json", "crno": crno}, "getSummFinaStat", 2)
        best: dict[tuple[str, str], dict[str, Any]] = {}
        for r in got["items"]:
            kind = CONSOLIDATED if CONSOLIDATED in str(r.get("fnclDcdNm")) else SEPARATE
            k = (str(r.get("bizYear")), kind)
            if k not in best or str(r.get("basDt")) > str(best[k].get("basDt")):
                best[k] = r
        return [{"year": int(y), "statement": kind, "closing_date": r.get("basDt"), "currency": r.get("curCd") or "KRW",
                 **{new: to_number(r.get(old)) or None for old, new in MONEY.items()}} for (y, kind), r in sorted(best.items())]

    async def verify_key(self) -> None:
        q = {"resultType": "json", "pageNo": "1", "numOfRows": "1"}
        for op, extra in ((OUTLINE, {"crno": "1101113166546"}), (SUMMARY, {"bizYear": "2024"})):
            self._parse("키 확인", await self._fetch(op, {**q, **extra}, "키 확인"))


__all__ = ["CompanyClient", "as_crno", "core", "drop_empty", "listed", "merge", "spoken"]
