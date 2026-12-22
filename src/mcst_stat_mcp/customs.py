"""관세청 품목별 국가별 수출입실적(공공데이터포털) Open API 호출 담당.

명세: https://www.data.go.kr/data/15100475/openapi.do (2026-12-22 확인)
- 요청: https://apis.data.go.kr/1220000/nitemtrade/getNitemtradeList?serviceKey=…&strtYymm=YYYYMM&endYymm=YYYYMM&cntyCd=US&hsSgn=9701
  · 기간은 한 번에 1년 이내, 국가코드 필수, 품목코드(HS 2·4·6·10자리) 선택
- 응답: XML. year('2016.01'), statCd/statCdCntnKor1(국가), hsCd/statKor(품목), expWgt/impWgt(kg), expDlr/impDlr/balPayments(달러)
- 수출은 FOB(신고미화금액), 수입은 CIF(과세가격미화금액). 매월 15일경 전월까지 고침. 이용허락범위 제한 없음.
- 실제 호출로 확인한 것(2026-12-22):
  · 첫 줄은 year='총계', hsCd='-'인 합계 줄이다. 월별 줄과 함께 더하면 두 배가 되므로 뺀다. 남은 줄의 금액 합은 이 총계와
    일치했다(품목·국가를 바꾼 8가지). 중량은 줄마다 반올림되어 총계와 몇 kg 다를 수 있다.
  · 요청한 코드보다 한 단계 아래 품목으로 나뉘어 온다(97 → 4자리, 9701 → 6자리, 970121 → 10자리)
  · 쓰이지 않는 품목코드를 넣으면 오류 없이 빈 응답이 온다. 1년이 넘으면 코드 99.
  · 이름이 비슷한 '관세청_국가별 수출입실적(GW)'은 다른 API다. 그것만 활용신청하면 코드 30이 난다.
"""

from __future__ import annotations

import re
from typing import Any

from .extbase import ExternalApiError, to_number
from .tourstat import TourStatClient

BASE_URL = "https://apis.data.go.kr/1220000/nitemtrade/"
SITE_URL = "https://www.data.go.kr/data/15100475/openapi.do"
OPERATION = "getNitemtradeList"
VALUES = {"expDlr": "export_usd", "impDlr": "import_usd", "balPayments": "balance_usd", "expWgt": "export_kg", "impWgt": "import_kg"}

NOT_APPLIED = (
    "이 인증키로는 관세청 수출입실적을 쓸 수 없습니다. 공공데이터포털에서 '관세청_품목별 국가별 수출입실적(GW)'을 "
    f"따로 활용신청했는지 확인해 주세요({SITE_URL}). 이름이 비슷한 '국가별 수출입실적'은 다른 API입니다. 키는 출입국관광통계와 같은 것을 쓰지만 활용신청은 API마다 필요합니다"
    "(승인 직후엔 1시간쯤 걸릴 수 있음)."
)

COUNTRIES = {
    "US": "미국", "CN": "중국", "JP": "일본", "VN": "베트남", "HK": "홍콩", "TW": "대만", "SG": "싱가포르", "TH": "태국",
    "ID": "인도네시아", "MY": "말레이시아", "PH": "필리핀", "IN": "인도", "MN": "몽골", "KZ": "카자흐스탄", "UZ": "우즈베키스탄",
    "AU": "호주", "NZ": "뉴질랜드", "CA": "캐나다", "MX": "멕시코", "BR": "브라질", "AR": "아르헨티나", "CL": "칠레",
    "GB": "영국", "DE": "독일", "FR": "프랑스", "IT": "이탈리아", "ES": "스페인", "NL": "네덜란드", "BE": "벨기에", "CH": "스위스",
    "AT": "오스트리아", "SE": "스웨덴", "NO": "노르웨이", "DK": "덴마크", "FI": "핀란드", "PL": "폴란드", "CZ": "체코",
    "HU": "헝가리", "PT": "포르투갈", "IE": "아일랜드", "GR": "그리스", "RU": "러시아", "UA": "우크라이나", "TR": "튀르키예",
    "AE": "아랍에미리트", "SA": "사우디아라비아", "QA": "카타르", "IL": "이스라엘", "EG": "이집트", "ZA": "남아프리카공화국",
    "MO": "마카오", "KH": "캄보디아", "LA": "라오스", "MM": "미얀마",
}
ALIASES = {"터키": "TR", "남아공": "ZA", "UAE": "AE", "타이완": "TW", "UK": "GB"}


class CustomsClient(TourStatClient):
    """공공데이터포털 게이트웨이·XML 틀은 출입국관광통계와 같아 해석을 함께 쓴다."""

    PROVIDER = "관세청 수출입실적"
    BASE_URL = BASE_URL

    def _error(self, code: str, message: str, operation: str) -> ExternalApiError:
        if code in ("20", "30"):  # 부모의 안내는 출입국관광통계 활용신청을 말하므로 바꾼다
            message = NOT_APPLIED
        return super()._error(code, message, operation)

    async def fetch(self, params: dict[str, str]) -> list[dict[str, Any]]:
        return (await self._request(OPERATION, params, OPERATION))["items"]

    async def verify_key(self) -> None:
        """가벼운 호출(미국 미술품 한 달)로 키가 통하는지 본다."""
        resp = await self._fetch(OPERATION, {"strtYymm": "202501", "endYymm": "202501", "cntyCd": "US", "hsSgn": "9701"}, "키 확인")
        self._parse("키 확인", resp)


def resolve_country(value: str) -> str:
    v = "".join(str(value or "").split())
    if v in ALIASES or v.upper() in ALIASES:
        return ALIASES.get(v) or ALIASES[v.upper()]
    if re.fullmatch(r"[A-Za-z]{2}", v):
        return v.upper()
    for code, name in COUNTRIES.items():
        if v == name:
            return code
    raise ValueError(f"'{value}' 국가를 찾지 못했습니다. 두 글자 국가코드(예: US, CN, JP)로 적어 주세요.")


def split_rows(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """(더해도 되는 월별 품목 줄, 뺀 줄이 있는지). 합계 줄과 상위 품목 줄은 이중 계산이 되므로 뺀다."""
    rows = []
    for r in items:
        m = re.fullmatch(r"(\d{4})[.\-]?(\d{2})", str(r.get("year") or "").strip())
        code = re.sub(r"\D", "", str(r.get("hsCd") or ""))
        if m and code:
            rows.append({"month": f"{m[1]}-{m[2]}", "hs_code": code, "name": (r.get("statKor") or "").strip() or None,
                         **{new: to_number(r.get(old)) for old, new in VALUES.items()}})
    codes: dict[str, set[str]] = {}
    for r in rows:
        codes.setdefault(r["month"], set()).add(r["hs_code"])
    leaf = [r for r in rows if not any(c != r["hs_code"] and c.startswith(r["hs_code"]) for c in codes[r["month"]])]
    return leaf, len(leaf) != len(items)


def total(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """줄들의 합. 숫자가 아닌 값은 뺀다."""
    out: dict[str, Any] = {}
    for f in VALUES.values():
        nums = [r[f] for r in rows if isinstance(r.get(f), (int, float))]
        out[f] = sum(nums) if nums else None
    return out
