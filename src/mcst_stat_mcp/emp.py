"""EIS 고용행정통계(고용노동부·한국고용정보원) Open API 호출 담당. 인증키가 필요 없다.

명세: https://eis.work24.go.kr/eisps/opiv/selectOpivList.do (2026-12-18 확인)
- 요청: https://eis.work24.go.kr/opi/{joApi|ipsApi|uepsApi}.do?apiSecd={OPIA|OPIB|OPIC}&closStdrYm=YYYYMM
  &rsdAreaCd={시군구 5자리}&sxdsCd=&ageCd=&rernSecd=XML&bgnPage={쪽}&display={줄 수}
- 응답: XML(EUC-KR) <rqstApi><rqst-cnt>총건수</rqst-cnt><rqst-list><rqst>…</rqst></rqst-list></rqstApi>
  오류는 <baroone><error>코드 : 설명</error></baroone> (HTTP 200)
- 실제 호출로 확인한 것(가이드와 다른 점 포함):
  · 지역·성별·연령·기준년월 모두 필수. 비우면 NO_PARAM. 시·도 코드(11000)나 없는 코드는 0건(오류 아님)
  · 한 조합도 잘게 나뉜 여러 줄(대부분 1명 단위)로 온다 → 이 서버는 줄을 더한 **합계만** 돌려준다
    (이용지침: 개인·사업체 식별 목적 연결 금지). 강남구 남 35~39세 피보험자 한 달 ≈ 21,000줄
  · display는 10 초과 10,000 미만, bgnPage는 쪽 번호(1~1,000)
  · 출력 항목 이름이 가이드와 다름: 피보험자는 지역이 bplcAreaCd(사업장 소재지), 연령이 ageCd1,
    실업급여는 연령 ageCd2·지급액 uepsPmam, 구인·구직에는 유효구인인원 valdJoNmpr도 있음
  · 구인·구직(OPIA)의 구인인원은 사람이 아니라 일자리라서 성별 N(무관)+연령 12(무관) 한 조합에만 들어 있다.
    연령 12는 가이드 화면의 연령 목록에 없다. 남·여에는 구직·취업만 있고, N+01~11과 남·여+12는 0건
    (2026-12-22 서울 종로구·강남구, 부산 해운대구, 수원시 장안구로 확인)
  · **IP당 조회 횟수 한도가 있다(가이드에 없음).** 넘으면 HITS_EXCEEDED. 2026-12-18 시험 중 약 100번 남짓 부른 뒤 막힘,
    한도·초기화 시각 미공개 → 성별·연령을 비우면 한 번에 30~40번을 쓰므로 조심
  · 2026-12-18 기준 최신: 구인·구직 2026-11, 피보험자·실업급여 2026-10. JSON은 안 됨
- 이용지침: 출처(EIS 고용행정통계, 작성기관명) 필수, 참조일자 권장, 과도한 트래픽 금지
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Any

import httpx2

from .extbase import ExternalClient

BASE_URL = "https://eis.work24.go.kr/opi/"
SITE_URL = "https://eis.work24.go.kr"
GUIDE_URL = f"{SITE_URL}/eisps/opiv/selectOpivList.do"
PAGE_SIZE = 9999
ERROR_MESSAGES = {
    "HITS_EXCEEDED": "이 서버(IP)의 EIS Open API 조회 횟수가 한도를 넘었습니다. 한도와 풀리는 시각은 공개되어 있지 않습니다"
    "(2026-12-18 시험 중 약 100번 남짓 부른 뒤 막힘). 나중에 다시 시도하고, 성별·연령을 정해 호출 수를 줄이세요.",
    "NO_PARAM": "필수 요청값이 빠졌습니다(지역·성별·연령·기준년월).",
}
MAX_PAGES = 5


@dataclass(frozen=True)
class EmpApi:
    code: str                      # apiSecd
    path: str
    title: str
    measures: dict[str, str]       # 숫자 항목 → 이름
    sexes: dict[str, str]
    ages: dict[str, str]
    group_fields: dict[str, tuple[str, str]] = field(default_factory=dict)  # 응답 안의 나눔 기준(코드, 이름)
    area_basis: str = ""
    # 성별·연령으로 나뉘지 않는 항목(구인)과 그 항목이 들어 있는 유일한 조합 (성별, 연령, 연령 이름)
    fixed_measures: tuple[str, ...] = ()
    fixed_combo: tuple[str, str, str] | None = None

    @property
    def person_measures(self) -> list[str]:
        return [m for m in self.measures if m not in self.fixed_measures]

    def age_name(self, code: str) -> str:
        if self.fixed_combo and code == self.fixed_combo[1]:
            return self.fixed_combo[2]
        return self.ages[code]


APIS: dict[str, EmpApi] = {
    "OPIA": EmpApi(
        "OPIA", "joApi.do", "구인·구직 현황",
        {"newJoNmpr": "신규구인인원", "valdJoNmpr": "유효구인인원", "newJhntNmpr": "신규구직건수", "empmCt": "취업건수"},
        {"M": "남자", "F": "여자", "N": "무관"},
        {"01": "19세이하", "02": "20~24세", "03": "25~29세", "04": "30~34세", "05": "35~39세", "06": "40~44세",
         "07": "45~49세", "08": "50~54세", "09": "55~59세", "10": "60~64세", "11": "65세이상"},
        {"occupation": ("wnetJsfcLrclCd", "wnetJsfcLrclCdNm"), "industry": ("stdIndLrclCd", "stdIndLrclCdNm")},
        "구직·취업은 구직자 거주지 기준으로 보임(가이드에 rsdAreaCd). 구인의 지역 기준은 확인하지 못함",
        fixed_measures=("newJoNmpr", "valdJoNmpr"),
        fixed_combo=("N", "12", "무관"),
    ),
    "OPIB": EmpApi(
        "OPIB", "ipsApi.do", "고용보험 피보험자",
        {"prtyIpnb": "순수 피보험자수", "prtyAcqsNmpr": "순수 취득자수", "prtyFrftNmpr": "순수 상실자수"},
        {"1": "남자", "2": "여자", "Z": "해당없음"},
        {"01": "17세 이하", "02": "18~19세", "03": "20~24세", "04": "25~29세", "05": "30~34세", "06": "35~39세",
         "07": "40~44세", "08": "45~49세", "09": "50~54세", "10": "55~59세", "11": "60~64세", "12": "65~69세",
         "13": "70세 이상"},
        {},
        "사업장 소재지 기준(응답의 bplcAreaCd)",
    ),
    "OPIC": EmpApi(
        "OPIC", "uepsApi.do", "실업급여",
        {"uepsRqutNmpr": "수급자격신청자수", "uepsPyntNmpr1": "실업급여지급자수", "uepsPyntCt": "실업급여지급건수",
         "uepsPmam": "실업급여지급액(원으로 보임)"},
        {"1": "남자", "2": "여자", "Z": "해당없음"},
        {"01": "19세 이하", "02": "20~24세", "03": "25~29세", "04": "30~34세", "05": "35~39세", "06": "40~44세",
         "07": "45~49세", "08": "50~54세", "09": "55~59세", "10": "60~64세", "11": "65~69세", "12": "70세 이상"},
        {},
        "수급자 거주지 기준",
    ),
}


def _decode(content: bytes) -> str:
    for enc in ("cp949", "utf-8"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("cp949", errors="replace")


def _num(v: str | None) -> int:
    try:
        return int((v or "0").replace(",", "").strip() or 0)
    except ValueError:
        try:
            return int(float(v))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0


class EmpClient(ExternalClient):
    PROVIDER = "EIS 고용행정통계"
    BASE_URL = BASE_URL
    KEY_PARAM = ""  # 인증키 없음

    def __init__(self, api_key: str = "", **kw: Any) -> None:
        super().__init__(api_key, **kw)

    def _parse(self, operation: str, resp: httpx2.Response) -> dict[str, Any]:
        text = re.sub(r"^\s*<\?xml[^>]*\?>", "", _decode(resp.content)).strip()
        err = re.search(r"<error>(.*?)</error>", text, re.S)
        if err:  # 오류 응답은 끝에 '>'가 하나 더 붙어 XML로 읽히지 않는다
            msg = " ".join(err.group(1).split())
            code = msg.split(":", 1)[0].strip() or "ERROR"
            raise self._error(code, ERROR_MESSAGES.get(code) or f"고용행정통계 오류: {msg}", operation)
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            raise self._error("FORMAT", "응답이 XML 형식이 아닙니다.", operation) from None
        if root.tag == "baroone" or root.find("error") is not None:
            msg = (root.findtext("error") or "").strip()
            code = msg.split(":", 1)[0].strip() or "ERROR"
            raise self._error(code, f"고용행정통계 오류: {msg}", operation)
        api = APIS[operation]
        total = _num(root.findtext("rqst-cnt"))
        sums = dict.fromkeys(api.measures, 0)
        groups: dict[str, dict[tuple[str, str], dict[str, int]]] = {g: {} for g in api.group_fields}
        count = 0
        for q in root.iter("rqst"):
            row = {c.tag: (c.text or "").strip() for c in q}
            count += 1
            values = {m: _num(row.get(m)) for m in api.measures}
            for m, v in values.items():
                sums[m] += v
            for g, (ck, nk) in api.group_fields.items():
                key = (row.get(ck, ""), row.get(nk, ""))
                bucket = groups[g].setdefault(key, dict.fromkeys(api.measures, 0))
                for m, v in values.items():
                    bucket[m] += v
        # 메모리 캐시에 원래 줄을 두지 않고 합계만 둔다
        return {"total": total, "rows": count, "sums": sums,
                "groups": {g: [{"code": c, "name": n, **v} for (c, n), v in b.items()] for g, b in groups.items()}}

    async def summed(self, api_code: str, area: str, month: str, sex: str, age: str) -> dict[str, Any]:
        """한 조합(지역·월·성별·연령)의 모든 쪽을 받아 합친다. complete=False면 다 받지 못한 것."""
        api = APIS[api_code]
        base = {"apiSecd": api.code, "closStdrYm": month, "rsdAreaCd": area, "sxdsCd": sex, "ageCd": age,
                "rernSecd": "XML", "display": str(PAGE_SIZE)}
        out: dict[str, Any] | None = None
        got = 0
        total = 0
        for page in range(1, MAX_PAGES + 1):
            data = await self._request(api.path, {**base, "bgnPage": str(page)}, api.code)
            total = data["total"]
            got += data["rows"]
            out = _merge(out, data, api)
            if got >= total or data["rows"] == 0:
                break
        assert out is not None
        out["complete"] = got >= total
        out["total"] = total
        return out

    async def verify(self) -> None:
        resp = await self._fetch("uepsApi.do", {"apiSecd": "OPIC", "closStdrYm": "202410", "rsdAreaCd": "11110",
                                                "sxdsCd": "1", "ageCd": "04", "rernSecd": "XML", "bgnPage": "1",
                                                "display": "11"}, "OPIC")
        self._parse("OPIC", resp)


def _merge(acc: dict[str, Any] | None, data: dict[str, Any], api: EmpApi) -> dict[str, Any]:
    if acc is None:
        return {"total": data["total"], "rows": data["rows"], "sums": dict(data["sums"]),
                "groups": {g: [dict(x) for x in items] for g, items in data["groups"].items()}}
    acc["rows"] += data["rows"]
    for m, v in data["sums"].items():
        acc["sums"][m] += v
    for g, items in data["groups"].items():
        index = {(x["code"], x["name"]): x for x in acc["groups"][g]}
        for x in items:
            cur = index.get((x["code"], x["name"]))
            if cur is None:
                acc["groups"][g].append(dict(x))
            else:
                for m in api.measures:
                    cur[m] += x[m]
    return acc


# ---- 지역 코드 ----

@lru_cache(maxsize=1)
def regions() -> list[dict[str, Any]]:
    text = resources.files(__package__).joinpath("data/emp_regions.json").read_text(encoding="utf-8")
    return json.loads(text)["regions"]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


SIDO_SHORT = {
    "서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시", "인천": "인천광역시", "광주": "광주광역시",
    "대전": "대전광역시", "울산": "울산광역시", "세종": "세종특별자치시", "경기": "경기도", "강원": "강원특별자치도",
    "충북": "충청북도", "충남": "충청남도", "전북": "전북특별자치도", "전남": "전라남도", "경북": "경상북도",
    "경남": "경상남도", "제주": "제주특별자치도",
}


def find_regions(query: str, api_code: str) -> list[dict[str, Any]]:
    """코드(5자리) 또는 이름('종로구', '서울 중구', '수원시 장안구')으로 찾는다. 옛 이름('(구)…')은 정확히 쓸 때만."""
    q = (query or "").strip()
    pool = [r for r in regions() if api_code in r["apis"]]
    if q.isdigit() and len(q) == 5:
        return [r for r in pool if r["code"] == q]
    parts = q.split()
    if parts and parts[0] in SIDO_SHORT:
        parts[0] = SIDO_SHORT[parts[0]]
    key = _norm(" ".join(parts))
    exact = [r for r in pool if _norm(r["name"]) == key]
    if exact:
        return exact
    tail = [r for r in pool if _norm(r["name"]).endswith(key) and not r["name"].startswith("(구)")]
    if tail:
        return tail
    return [r for r in pool if key in _norm(r["name"]) and not r["name"].startswith("(구)")]
