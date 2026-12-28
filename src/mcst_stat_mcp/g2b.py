"""조달청 나라장터 공공데이터개방표준서비스(공공데이터포털) Open API 호출 담당: 입찰공고, 개찰·낙찰, 계약.

명세: https://www.data.go.kr/data/15058815/openapi.do (2026-12-28 확인)
- 이용허락범위 제한 없음, 개발계정 하루 10,000건
- 실제 호출로 확인한 것(2026-12-28):
  · 공고·계약은 한 번에 하루치만 조회된다(2026-12-16부터). 넘으면 코드 07. 이름·기관으로 거르는 조건이 없어 하루치를 받아 여기서 고른다
  · numOfRows는 999까지다. 1000 이상을 넣으면 오류 없이 10줄만 온다
  · 평일 하루에 공고 1,400~2,100건, 계약 약 12,000건
  · 낙찰은 업무구분(1 물품, 3 공사, 5 용역)이 필수이고, 개찰 시각을 분까지 좁힐 수 있다. 참가 업체마다 한 줄이라 11시 용역 개찰은 7만 줄이 넘는다. 공고번호 조건은 무시된다.
    번호 순서로 정렬되어 있지 않지만 한 공고의 줄은 이어져 있다
  · 오류 틀이 {"nkoneps.com.response.ResponseError": {"header": …}}로 다르다
- 응답에 담당자 이름·전화·전자우편, 업체 대표자 이름·사업자번호·주소가 들어 있다. KEEP에 적은 칸만 남기고 받자마자 버린다.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date, timedelta
from typing import Any

import httpx2

from .extbase import MemoryCache, to_number
from .gokr import JsonClient

BASE_URL = "https://apis.data.go.kr/1230000/ao/PubDataOpnStdService/"
SITE_URL = "https://www.data.go.kr/data/15058815/openapi.do"
BID, RESULT, CONTRACT = "getDataSetOpnStdBidPblancInfo", "getDataSetOpnStdScsbidInfo", "getDataSetOpnStdCntrctInfo"
PAGE, KINDS = 999, {"물품": "1", "공사": "3", "용역": "5"}
KEEP: dict[str, dict[str, str]] = {
    BID: {"bidNtceNo": "no", "bidNtceOrd": "ord", "bidNtceNm": "name", "bidNtceSttusNm": "status", "bidNtceDate": "date", "bsnsDivNm": "kind", "cntrctCnclsSttusNm": "price_type", "cntrctCnclsMthdNm": "method",
          "bidwinrDcsnMthdNm": "decision", "ntceInsttNm": "notice_org", "dmndInsttNm": "org", "bidClseDate": "close_date", "bidClseTm": "close_time", "opengDate": "open_date", "opengTm": "open_time",
          "asignBdgtAmt": "budget", "presmptPrce": "estimate", "rgnLmtYn": "region_limited", "prtcptPsblRgnNm": "regions", "bidNtceUrl": "link"},
    CONTRACT: {"cntrctNo": "no", "cntrctOrd": "ord", "cntrctNm": "name", "bsnsDivNm": "kind", "cntrctCnclsSttusNm": "price_type", "cntrctCnclsMthdNm": "method", "lngtrmCtnuDivNm": "term", "cntrctCnclsDate": "date",
               "cntrctAmt": "amount", "ttalCntrctAmt": "total_amount", "prvtcntrctRsn": "reason", "cntrctInsttDivNm": "org_type", "cntrctInsttNm": "contract_org", "dmndInsttNm": "org", "rprsntCorpNm": "company",
               "bidNtceNo": "bid_no", "cntrctInfoUrl": "link"},
    RESULT: {"bidNtceNo": "no", "bidNtceOrd": "ord", "bidNtceNm": "name", "bsnsDivNm": "kind", "dmndInsttNm": "org", "opengDate": "open_date", "opengTm": "open_time", "opengRsltDivNm": "result", "opengRank": "rank",
             "bidprcCorpNm": "company", "bidprcAmt": "bid", "bidprcRt": "rate", "sucsfYn": "won", "dqlfctnRsn": "note", "sucsfLwstlmtRt": "lowest_rate", "rsrvtnPrce": "reserve_price", "bssAmt": "base_amount",
             "fnlSucsfAmt": "final_amount", "fnlSucsfRt": "final_rate", "fnlSucsfDate": "final_date", "fnlSucsfCorpNm": "final_company"},
}
NUMBERS = {"budget", "estimate", "amount", "total_amount", "bid", "rate", "rank", "lowest_rate", "reserve_price", "base_amount", "final_amount", "final_rate"}

# ---- 문화·체육·관광 기관 고르기 ----
# 공고 이름의 낱말로 고르면 '교통안전시설물'이 '전시'로 잡힌다. 그래서 발주(수요)기관 이름으로 고른다.
MINISTRY = ("문화체육관광부", "국가유산청", "문화재청")
NATIONAL = (  # 문화체육관광부·국가유산청이 맡는 공공기관과 관련 법정·공익 단체. 공식 목록이 아니라 이 도구가 이름으로 고른 것이다
    "국가유산진흥원", "한국문화재재단", "국외소재문화유산재단", "국외소재문화재재단", "한국콘텐츠진흥원", "한국언론진흥재단", "한국관광공사", "국민체육진흥공단", "한국문화예술위원회", "영화진흥위원회", "게임물관리위원회",
    "영상물등급위원회", "한국저작권위원회", "한국저작권보호원", "한국출판문화산업진흥원", "한국문학번역원", "예술경영지원센터", "한국문화예술교육진흥원", "한국공예디자인문화진흥원", "한국문화관광연구원", "한국문화정보원",
    "국립박물관문화재단", "국립오페라단", "국립발레단", "국립합창단", "국립심포니오케스트라", "서울예술단", "국립극단", "국립정동극장", "한국체육산업개발", "한국스포츠레저", "대한체육회", "대한장애인체육회",
    "한국도핑방지위원회", "태권도진흥재단", "그랜드코리아레저", "한국영상자료원", "세종학당재단", "한국예술인복지재단", "국악방송", "지역문화진흥원", "한국장애인문화예술원", "스포츠윤리센터", "언론중재위원회",
    "국립아시아문화전당재단", "한국문화진흥", "전통공연예술진흥재단", "한국문화원연합회", "국제방송교류재단", "한국스포츠과학원", "한국국제문화교류진흥원", "스포츠안전재단",
)
LOCAL = re.compile(r"문화재단|문화관광재단|문화예술재단|예술문화재단|문화예술진흥|문화진흥재단|문화산업진흥|정보문화산업|콘텐츠진흥원|콘텐츠기업지원센터|관광공사|관광재단|관광개발공사|관광진흥원|관광협회|체육회|체육진흥회|스포츠재단|영상위원회|문화도시센터")
NOT_LOCAL = re.compile(r"교육청|학교|대학|병원|복지재단|청소년|농업|에너지")
AREAS = (("체육", re.compile(r"체육|스포츠|올림픽|태권도|도핑")), ("콘텐츠", re.compile(r"콘텐츠|영화|영상|게임|저작권|출판|언론|정보문화|방송교류")),
         ("국가유산", re.compile(r"국가유산|문화재청|문화유산|한국문화재재단|문화재재단$")), ("문화", re.compile(r"문화관광재단|문화관광연구원")), ("관광", re.compile(r"관광|그랜드코리아레저")))


def squash(name: str | None) -> str:
    return re.sub(r"재단법인|사단법인|주식회사|\(재\)|\(사\)|\(주\)|㈜|[\s·ㆍ.]", "", name or "")


def culture_group(name: str | None) -> tuple[str, str] | None:
    """발주기관 이름 → (부처·소속기관 | 산하·관련기관 | 지역기관, 분야). 문화·체육·관광 기관이 아니면 None"""
    raw = (name or "").strip()
    s = squash(raw)
    if raw.startswith(MINISTRY):
        rest = squash(raw.split(" ", 1)[1]) if " " in raw else ""
        area = "국가유산" if not raw.startswith("문화체육관광부") else next((a for a, p in AREAS if p.search(rest)), "문화")
        return "부처·소속기관", area
    if s == "예술의전당" or any(n in s for n in NATIONAL):  # 지역에도 '○○예술의전당'이 있다
        group = "지역기관" if re.fullmatch(r"대한(장애인)?체육회.+체육회", s) else "산하·관련기관"  # '대한체육회 전라남도체육회'
    elif LOCAL.search(s) and not NOT_LOCAL.search(s):
        group = "지역기관"
    else:
        return None
    return group, next((a for a, p in AREAS if p.search(s)), "문화")


def latest(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """같은 번호의 정정·변경은 차수가 가장 높은 것만 남긴다."""
    best: dict[str, dict[str, Any]] = {}
    for r in rows:
        old = best.get(r["no"])
        if old is None or str(r.get("ord") or "") >= str(old.get("ord") or ""):
            best[r["no"]] = r
    return list(best.values())


def is_new(contract: dict[str, Any]) -> bool:
    """처음 맺은 계약인지. 차수가 01 이상이면 전에 맺은 계약을 바꾼 것이고, 바꾼 날에 전체 금액이 다시 올라온다."""
    return not str(contract.get("ord") or "").strip("0")


def deadline(bid: dict[str, Any]) -> str | None:
    """마감 일시 'YYYY-MM-DD HH:MM'. 기관이 적지 않았으면 개찰 일시로 대신한다."""
    for d, t in (("close_date", "close_time"), ("open_date", "open_time")):
        if bid.get(d):
            return f"{bid[d]} {bid.get(t) or '23:59'}"
    return None


class G2bClient(JsonClient):
    PROVIDER = "나라장터"
    BASE_URL = BASE_URL
    NOT_APPLIED = f"이 인증키로는 나라장터 자료를 쓸 수 없습니다. 공공데이터포털에서 '조달청_나라장터 공공데이터개방표준서비스'를 활용신청했는지 확인해 주세요({SITE_URL}). 승인 직후에는 1시간쯤 걸릴 수 있습니다."

    def __init__(self, api_key: str, **kw: Any) -> None:
        super().__init__(api_key, **{"min_interval": 0.1, **kw})
        self._lock = asyncio.Semaphore(4)  # type: ignore[assignment]  # 하루치가 13쪽까지라 네 쪽씩 함께 받는다
        self._cache = MemoryCache(self._cache.ttl_seconds, self._monotonic, max_entries=90)  # 한 쪽이 커서 조금만 둔다

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        try:
            bad = json.loads(resp.text).get("nkoneps.com.response.ResponseError")
        except (ValueError, AttributeError):
            bad = None
        if bad:
            head = bad.get("header") or {}
            raise self._error(str(head.get("resultCode")), f"API 오류: {head.get('resultMsg')}", operation)
        got, keep = super()._parse(operation, resp), KEEP.get(operation, {})
        return {"items": [{new: to_number(r.get(old)) if new in NUMBERS else (r.get(old) or None) for old, new in keep.items()} for r in got["items"]], "total": got["total"]}

    async def page(self, op: str, params: dict[str, str], n: int) -> dict[str, Any]:
        return await self._request(op, {"type": "json", **params, "pageNo": str(n), "numOfRows": str(PAGE)}, op)

    async def day(self, op: str, d: date) -> list[dict[str, Any]]:
        """하루치 공고나 계약 전체"""
        s = d.strftime("%Y%m%d")
        q = {"bidNtceBgnDt": s + "0000", "bidNtceEndDt": s + "2359"} if op == BID else {"cntrctCnclsBgnDate": s, "cntrctCnclsEndDate": s}
        first = await self.page(op, q, 1)
        rest = await asyncio.gather(*(self.page(op, q, n) for n in range(2, -(-first["total"] // PAGE) + 1)))
        return [r for p in (first, *rest) for r in p["items"]]

    async def span(self, op: str, start: date, end: date, budget: float = 50.0) -> dict[str, Any]:
        """늦은 날부터 하루씩 받는다. budget초가 지나면 멈추고, 읽지 못한 날을 left로 알린다."""
        t0, rows, left = self._monotonic(), [], []
        for i in range((end - start).days + 1):
            d = end - timedelta(i)
            if i and self._monotonic() - t0 > budget:
                left.append(d.isoformat())
            else:
                rows += await self.day(op, d)
        return {"rows": rows, "left": left}

    async def result(self, no: str, kind: str, opened: str, max_pages: int = 60, budget: float = 50.0) -> dict[str, Any]:
        """공고 하나의 개찰 결과. opened: YYYYMMDD 또는 YYYYMMDDHHMM(분까지 알면 훨씬 빠르다)"""
        q = {"bsnsDivCd": KINDS[kind], "opengBgnDt": opened if len(opened) == 12 else opened + "0000", "opengEndDt": opened if len(opened) == 12 else opened + "2359"}
        t0, hit, n, pages = self._monotonic(), [], 1, 1
        while n <= pages:
            batch = await asyncio.gather(*(self.page(RESULT, q, k) for k in range(n, min(n + 3, pages) + 1))) if n > 1 else [await self.page(RESULT, q, 1)]
            pages = -(-batch[0]["total"] // PAGE)
            for p in batch:
                found = [r for r in p["items"] if r["no"] == no]
                hit += found
                if hit and (not found or p["items"][-1]["no"] != no):  # 한 공고의 줄은 이어져 있어, 끝나면 그만 읽는다
                    return {"rows": hit, "complete": True}
            n += len(batch)
            if n <= pages and (n > max_pages or self._monotonic() - t0 > budget):
                return {"rows": hit, "complete": False, "read": n - 1, "pages": pages}
        return {"rows": hit, "complete": True}

    async def verify_key(self) -> None:
        self._parse("키 확인", await self._fetch(BID, {"type": "json", "bidNtceBgnDt": "202612250000", "bidNtceEndDt": "202612252359", "pageNo": "1", "numOfRows": "1"}, "키 확인"))
