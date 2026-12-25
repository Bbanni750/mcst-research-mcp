"""국립세종도서관 국내외 정책정보(공공데이터포털) Open API 호출 담당.

명세: https://www.data.go.kr/data/15179042/openapi.do (2026-12-25 확인)
- 요청: https://apis.data.go.kr/1371029/policies_v1/info_v1?serviceKey=…&returnType=JSON&cond[data_nm::LIKE]=관광
- 정책정보포털(POINT)의 정책자료 서지정보 약 19만 6천 건. 본문은 없고 원문 주소(src_url_addr)가 있다. 매일 고침. 이용허락범위 제한 없음(자료마다 이용조건은 다름)
- 실제 호출로 확인한 것(2026-12-25):
  · 자료명은 일부만 맞아도(영문 대소문자 무시), 키워드·발행처·분야코드는 정확히 같아야 걸린다. 분야는 상위 코드(0008 문화체육관광)로도 걸린다
  · 국내외코드 0=국내, 1=국외. 한 쪽 1,000줄까지 받아 봤다. 순서는 발행연도순이 아니다
  · 문화체육관광 분야 7,543건 중 526건은 발행연도가, 451건은 나라가 비어 있다
"""

from __future__ import annotations

from typing import Any

from .customs import COUNTRIES, resolve_country
from .gokr import JsonClient, drop_empty

BASE_URL = "https://apis.data.go.kr/1371029/policies_v1/"
SITE_URL = "https://www.data.go.kr/data/15179042/openapi.do"
OPERATION = "info_v1"
FIELDS = {"문화체육관광": "0008", "문화예술": "0088", "관광": "0090", "국가유산": "0115", "체육": "0117", "문화체육관광일반": "0118"}
EXTRA = {"한국": "KR", "국제기구": "ZZ", "유럽연합": "EU", "EU": "EU", "이란": "IR", "우루과이": "UY"}


def field_code(value: str) -> str:
    v = "".join(value.split())
    if v in FIELDS:
        return FIELDS[v]
    if v.isdigit() and len(v) == 4:
        return v
    raise ValueError(f"'{value}' 분야를 찾지 못했습니다. 쓸 수 있는 분야: {', '.join(FIELDS)} (다른 분야는 네 자리 분야코드)")


def country_cond(value: str) -> dict[str, str]:
    v = "".join(value.split())
    if v in ("국내", "국외", "해외"):
        return {"cond[dmst_othr_cd::EQ]": "0" if v == "국내" else "1"}
    return {"cond[ntn_cd::EQ]": EXTRA.get(v) or resolve_country(v)}


def tidy(r: dict[str, Any], intro: int = 300) -> dict[str, Any]:
    text = r.get("data_intro_cn") or ""
    return drop_empty({
        "title": r.get("data_nm"), "authors": r.get("aut_nm"), "publishers": r.get("ispl_ary"), "year": r.get("pblcn_yr"),
        "series": " ".join(x for x in (r.get("incl_mgzn_nm"), r.get("edtn_info_cn")) if x), "country": r.get("ntn_nm"), "language": r.get("lang_nm"),
        "fields": [f"{b.get('up_cd_nm')} > {b.get('cd_nm')}" for b in r.get("brm_cd_ary") or []], "keywords": r.get("kywd_ary"),
        "intro": text[:intro] + ("…" if len(text) > intro else ""), "license": r.get("utztn_alwn_type_nm"),
        "original_link": r.get("src_url_addr"), "library_link": r.get("point_url_addr"),
    })


class PolicyDocsClient(JsonClient):
    PROVIDER = "국립세종도서관 정책정보"
    BASE_URL = BASE_URL
    NOT_APPLIED = f"이 인증키로는 정책정보를 쓸 수 없습니다. 공공데이터포털에서 '국립세종도서관_국내외 정책정보 데이터'를 활용신청했는지 확인해 주세요({SITE_URL}). 승인 직후에는 1시간쯤 걸릴 수 있습니다."

    async def search(self, conds: dict[str, str], max_pages: int = 8) -> dict[str, Any]:
        return await self.pages(OPERATION, {**conds, "returnType": "JSON"}, OPERATION, max_pages)

    async def page(self, conds: dict[str, str], page: int, size: int) -> dict[str, Any]:
        return await self._request(OPERATION, {**conds, "returnType": "JSON", "pageNo": str(page), "numOfRows": str(size)}, OPERATION)

    async def verify_key(self) -> None:
        self._parse("키 확인", await self._fetch(OPERATION, {"returnType": "JSON", "pageNo": "1", "numOfRows": "1"}, "키 확인"))


__all__ = ["COUNTRIES", "PolicyDocsClient", "country_cond", "field_code", "tidy"]
