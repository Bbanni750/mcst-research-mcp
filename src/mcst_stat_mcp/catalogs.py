"""연결된 모든 자료의 이름 목록과 찾기. 데이터 파일(data/*.json)에 있는 이름만 쓰고 기관을 부르지 않는다."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from functools import lru_cache
from importlib import resources
from typing import Any

from . import ecos, lofin
from .search import is_old_class, normalize_text, split_keywords


def load(name: str) -> Any:
    return json.loads(resources.files("mcst_stat_mcp").joinpath(f"data/{name}").read_text("utf-8"))


def _score(words: list[str], name: str, mid: str, rest: str) -> tuple[int, int]:
    """(맞은 낱말 수, 점수). 이름 → 분류 → 설명 순서로 앞세운다."""
    found = points = 0
    for w in words:
        p = 4 if w in name else 2 if w in mid else 1 if w in rest else 0
        found, points = found + (p > 0), points + p
    return found, points


def rank(keyword: str, entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """낱말이 이름·분류(path)·기관(org)·설명(more)에 모두 들어 있는 것만, 이름에 맞는 것부터"""
    words = split_keywords(keyword)
    if not words:
        return []
    out = []
    for n, e in enumerate(entries):
        name = normalize_text(e["name"])
        found, points = _score(words, name, normalize_text(e.get("path", "")), normalize_text(f"{e.get('org', '')} {e.get('more', '')} {e.get('id', '')}"))
        if found == len(words):
            out.append((-points, len(name), n, e))
    return [e for *_, e in sorted(out, key=lambda z: z[:3])]


@lru_cache(maxsize=1)
def assembly_catalog() -> dict[str, Any]:
    return load("assembly_catalog.json")


# 정해진 자료만 부르는 도구: (기관, 자료 이름, 찾는 말, 부르는 방법)
FIXED: tuple[tuple[str, str, str, str], ...] = (
    ("예술경영지원센터 KOPIS", "공연 목록", "연극 뮤지컬 클래식 무용 국악 대중음악 일정 티켓", "kopis_search_performances"),
    ("예술경영지원센터 KOPIS", "공연 상세정보", "출연진 제작진 관람료 관람시간", "kopis_performance_detail"),
    ("예술경영지원센터 KOPIS", "공연시설 목록과 상세정보", "공연장 극장 객석수 좌석", "kopis_search_venues"),
    ("예술경영지원센터 KOPIS", "공연 예매 순위", "예매상황판 박스오피스 인기", "kopis_box_office"),
    ("예술경영지원센터 KOPIS", "공연 예매 통계", "티켓판매액 예매수 요일별 장르별 시간대별 가격대별 관객", "kopis_stats"),
    ("예술경영지원센터 KOPIS", "공연 통계", "공연건수 상연횟수 티켓판매액 지역별 장르별 공연시설별 가격대별 관객", "kopis_stats"),
    ("영화진흥위원회 KOBIS", "영화 일별·주간·주말 박스오피스", "관객수 매출액 스크린 상영 흥행 극장", "kobis_box_office"),
    ("영화진흥위원회 KOBIS", "영화 목록", "개봉 제작 감독 장르 국적", "kobis_search_movies"),
    ("영화진흥위원회 KOBIS", "영화 상세정보", "감독 배우 배급사 제작사 관람등급", "kobis_movie_info"),
    ("한국문화관광연구원 출입국관광통계", "방한 외래관광객과 국민 해외관광객 수", "출입국 입국자 출국자 국적별 월별 인바운드 아웃바운드", "tour_visitor_counts"),
    ("한국문화관광연구원 출입국관광통계", "방한 외래관광객·국민 해외관광객 세부", "성별 연령 목적 입국항 공항 항구 출입국", "tour_visitor_details"),
    ("한국문화관광연구원 출입국관광통계", "방한 외래관광객 평균 체재일", "체류기간 국적별 머문", "tour_avg_stay"),
    ("한국문화관광연구원 출입국관광통계", "관광수지", "관광수입 관광지출 달러 여행수지", "tour_balance"),
    ("한국문화관광연구원", "콘텐츠 분야 상품 품목 코드북", "품목번호 HS코드 음반 굿즈 응원도구 포토카드 영상물 책 게임용품", "content_trade_codes"),
    ("관세청", "콘텐츠 분야 상품 수출입", "무역 음반 굿즈 책 잡지 게임용품 캐릭터 나라별 월별", "content_goods_trade"),
    ("관세청", "품목별 국가별 수출입실적", "무역 수출액 수입액 HS코드 나라별 월별", "trade_by_country"),
    ("한국은행", "콘텐츠 분야 서비스 무역", "지식서비스 저작권 게임 음악 방송 영화 출판 수출 수입 지식재산권", "content_service_trade"),
    ("고용노동부 EIS", "시군구 구인·구직·취업", "고용 일자리 직종별 산업별 월별 지역", "emp_job_seeking"),
    ("고용노동부 EIS", "시군구 고용보험 피보험자", "고용 일자리 취득 상실 월별 지역", "emp_insured"),
    ("고용노동부 EIS", "시군구 실업급여", "고용 수급자격 지급액 월별 지역", "emp_unemployment_benefit"),
    ("국회사무처 열린국회정보", "국회 의안 찾기와 심사 경과", "법률안 발의 예산안 처리 계류 개정안 법안", "bill_search"),
    ("국회사무처 열린국회정보", "국회 위원회 회의록", "상임위 문화체육관광위원회 안건 회의", "minutes_search"),
    ("국회사무처 열린국회정보", "국회 공청회·국정감사 회의록", "국감 청문 회의", "minutes_hearing_audit"),
    ("문화체육관광부 정책브리핑", "정부 정책뉴스", "보도 발표 부처 소식", "policy_news"),
    ("국립세종도서관", "국내외 정책보고서", "정책정보 연구보고서 발간물 해외", "policy_docs"),
    ("금융위원회", "기업 기본정보", "회사 법인 업종 종업원 대표자", "company_search"),
    ("금융위원회", "기업 재무정보", "매출액 영업이익 순이익 자산 부채 엔터테인먼트 게임사", "company_finance"),
    ("국토교통부", "시군구 사이 대중교통 이동", "교통카드 최빈교통이용경로 출발지 도착지 이동량", "transit_routes"),
    ("국토교통부", "읍면동 대중교통 이용인원", "교통카드 버스 지하철 이용자유형", "transit_passengers"),
    ("한국문화예술위원회 문예연감", "공연·전시·문학 단행본 건수와 기록", "2007~2024 예술활동 장르별 지역별 창작초연 개인전 단체전 소설 시", "yearbook_stats"),
    ("한국문화예술위원회 문예연감", "예술상·행사·학술행사·번역도서 기록", "2015~2024 문학 시각예술 공연예술", "yearbook_search"),
)


@lru_cache(maxsize=1)
def entries() -> tuple[dict[str, Any], ...]:
    """모든 기관의 자료. {provider, name, path, id, tool, args, more, old}"""
    out: list[dict[str, Any]] = []

    def add(provider: str, name: str, tool: str, args: dict[str, Any], path: str = "", more: str = "", id: str = "", old: bool = False) -> None:
        out.append({"provider": provider, "name": name, "path": path, "id": id, "tool": tool, "args": args, "more": more, "old": old})

    for p, n, more, tool in FIXED:
        add(p, n, tool, {}, more=more)
    m = load("mcst_tables.json")
    old = [any(is_old_class(x) for x in p.split(" > ")[2:]) for p in m["paths"]]
    for num, n, k in m["tables"]:
        add("문화셈터 공표 통계표", n, "get_table_data", {"table_id": f"STBL-{num}"}, m["paths"][k], id=f"STBL-{num}", old=old[k])
    for d in load("fiscal_catalog.json")["datasets"]:
        add("열린재정", d["name"], "fiscal_describe", {"service": d["service"]}, d["category"].replace(">", " > "), d["description"] + " ".join(f["name"] for f in d["fields"]), d["service"])
    for d in lofin.catalog()["datasets"]:
        add("지방재정365", d["name"], "local_finance_describe", {"service": d["id"]}, d["category"].replace(">", " > "), f"{d['tags']} {d['desc']} {' '.join(d['columns'].values())}", d["id"])
    for d in load("subsidy_catalog.json")["operations"]:
        add("국고보조금 정보", d["name"], "subsidy_data", {"dataset": d["id"]}, "", " ".join(f["label"] for f in d["fields"]), d["id"])
    for d in load("permit_types.json"):
        add("행정안전부 인허가", d["name"], "permit_stats", {"business_type": d["name"]}, d["field"], "업종 업체 시설 사업장 인허가 영업 폐업 건수" + (" 반려동물" if "동물" in d["name"] else ""), d["id"])
    for d in ecos.catalog()["tables"]:
        add("한국은행 경제통계", d["name"], "econ_describe", {"table": d["id"]}, d["path"], d["org"], d["id"])
    for d in assembly_catalog()["datasets"]:
        add("열린국회정보", d["name"], "assembly_describe", {"service": d["id"]}, d["category"], f"{d['org']} {d['desc']} {' '.join(d['fields'].values())}", d["id"])
    return tuple(out)


@lru_cache(maxsize=1)
def _index() -> tuple[tuple[str, str, str], ...]:
    return tuple((normalize_text(e["name"]), normalize_text(e["path"]), normalize_text(f"{e['provider']} {e['more']} {e['id']}")) for e in entries())


# 통계표 이름에 잘 나오지 않는 나눔 기준. 통계표나 원천데이터 안에서 나눠 볼 수 있으므로, 모두 맞는 자료가 없으면 빼고 찾는다.
BREAKDOWNS = frozenset("성별 연령 연령별 나이별 나이대별 연령대별 소득별 가구소득별 학력별 지역별 시도별 시군구별 직업별 연도별 월별 추이 현황 통계 자료 데이터".split())


def find_all(keyword: str, wanted: Callable[[str], bool] = lambda _: True) -> tuple[list[dict[str, Any]], int, int]:
    """(맞는 자료, 맞은 낱말 수, 낱말 수). 모두 맞는 것이 없으면 나눔 기준을 빼고, 그래도 없으면 가장 많이 맞는 것을 준다."""
    words = split_keywords(keyword)
    got = _find(words, wanted)
    if got[1] < len(words) and (rest := [w for w in words if w not in BREAKDOWNS]) and len(rest) < len(words):
        got = _find(rest, wanted)
    return got[0], got[1], len(words)


def _find(words: list[str], wanted: Callable[[str], bool]) -> tuple[list[dict[str, Any]], int]:
    scored = []
    for n, (e, (name, mid, rest)) in enumerate(zip(entries(), _index(), strict=True)):
        if not wanted(e["provider"]):
            continue
        found, points = _score(words, name, mid, rest)
        if found:
            scored.append((found, points, len(name), n, e))
    best = max((s[0] for s in scored), default=0)
    hits = sorted((s for s in scored if s[0] == best), key=lambda s: (-s[1], s[2], s[3]))
    return [s[-1] for s in hits], best
