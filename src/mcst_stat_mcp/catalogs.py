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
    ("예술경영지원센터 KOPIS", "공연 통계", "공연건수 상연횟수 티켓판매액 매출 연간 월간 일간 지역별 장르별 공연시설별 가격대별 관객", "kopis_stats"),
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
    ("국회도서관 지방의정포털", "지방의회 회의록과 발언", "시의회 도의회 구의회 군의회 상임위 행정사무감사 문화위원회 의원 발언", "council_minutes_search"),
    ("국회도서관 지방의정포털", "지방의회 의안", "조례안 동의안 출연 예산안 건의안 시의회 도의회 구의회 군의회 가결", "council_bill_search"),
    ("문화체육관광부 정책브리핑", "정부 정책뉴스", "보도 발표 부처 소식", "policy_news"),
    ("국립세종도서관", "국내외 정책보고서", "정책정보 연구보고서 발간물 해외", "policy_docs"),
    ("금융위원회", "기업 기본정보", "회사 법인 업종 종업원 대표자", "company_search"),
    ("금융위원회", "기업 재무정보", "매출액 영업이익 순이익 자산 부채 엔터테인먼트 게임사", "company_finance"),
    ("조달청 나라장터", "입찰공고", "용역 물품 공사 발주 사업 공고 마감 조달 제안요청 위탁 대행", "bid_search"),
    ("조달청 나라장터", "개찰·낙찰 결과", "낙찰자 낙찰금액 낙찰률 입찰 참가 순위 조달", "bid_result"),
    ("조달청 나라장터", "계약", "수의계약 경쟁입찰 계약금액 업체 발주기관 조달 용역 공사 물품", "contract_search"),
    ("국토교통부", "시군구 사이 대중교통 이동", "교통카드 최빈교통이용경로 출발지 도착지 이동량", "transit_routes"),
    ("한국관광공사 데이터랩", "시도·시군구 방문자 수", "지역 관광객 외지인 외국인 현지인 이동통신 날짜별 요일별", "tour_region_visitors"),
    ("한국관광공사 데이터랩", "지역별 관광 수요 강도", "체류 숙박 소비 지수 시군구", "tour_region_index"),
    ("한국관광공사 데이터랩", "지역별 관광 자원 수요", "SNS 언급량 소비액 내비게이션 검색량 문화자원 지수 시군구", "tour_region_index"),
    ("한국관광공사 데이터랩", "지역별 관광 다양성", "연령별 방문객 외국인 국적 지수 시군구", "tour_region_index"),
    ("한국관광공사 데이터랩", "관광지 집중률 예측", "혼잡 붐빔 30일 관광지", "tour_spot_crowding"),
    ("한국관광공사 데이터랩", "연관 관광지", "함께 찾는 관광지 음식점 숙박 내비게이션 티맵 이동", "tour_related_spots"),
    ("문화체육관광부 총람", "전국문화기반시설총람", "박물관 미술관 도서관 문예회관 문화원 문화의집 생활문화센터 문학관 문화재단 이용자 직원 예산 시설 수", "culture_facilities"),
    ("국립중앙도서관", "전국 도서관 목록", "작은도서관 공공도서관 학교도서관 대학도서관 전문도서관 이름 누리집 개관 휴관일", "library_search"),
    ("국립중앙도서관", "서지 정보 건수", "도서 전자책 전자저널 멀티미디어 비도서 책 기록 수", "library_records"),
    ("국민체육진흥공단", "국민체육진흥기금 지원실적과 예산", "체육기금 생활체육 전문체육 스포츠강좌이용권 기관별 사업별", "sports_fund"),
    ("한국천문연구원", "공휴일과 쉬는 날 수", "휴일 연휴 대체공휴일 설날 추석 명절 임시공휴일 달력", "holidays"),
    ("기상청", "지난 날씨(종관기상관측 일자료)", "기온 비 강수량 눈 폭염 한파 일조 날짜별 월별 지역", "weather_history"),
    ("행정안전부", "성별·연령별 주민등록 인구", "시도 시군구 읍면동 인구수 나이 고령 노인 청년 어린이 월별", "population_by_age"),
    ("국민연금공단", "국민연금 가입 사업장", "회사 기업 직원 수 가입자 고용 입사 퇴사 채용 업종 월별", "pension_workplaces"),
    ("한국공항공사", "공항 시간대별 탑승객", "김포 김해 제주 국내선 국제선 이용객 항공 여객", "airport_passengers"),
    ("예술경영지원센터 KOPIS", "공연 축제 목록", "페스티벌 축제 연극제 음악제", "kopis_search_festivals"),
    ("영화진흥위원회 KOBIS", "영화인", "감독 배우 제작진 작품 필모그래피", "kobis_search_people"),
    ("영화진흥위원회 KOBIS", "영화사", "제작사 배급사 수입사 대표자", "kobis_search_companies"),
    ("게임물관리위원회", "게임 등급분류", "게임물 이용등급 장르 플랫폼 게임사 청소년이용불가", "game_ratings"),
    ("국토교통부", "읍면동 대중교통 이용인원", "교통카드 버스 지하철 이용자유형", "transit_passengers"),
    ("한국문화예술위원회 문예연감", "공연·전시·문학 단행본 건수와 기록", "2007~2024 예술활동 장르별 지역별 창작초연 개인전 단체전 소설 시", "yearbook_stats"),
    ("한국문화예술위원회 문예연감", "예술상·행사·학술행사·번역도서 기록", "2015~2024 문학 시각예술 공연예술", "yearbook_search"),
    ("한국문화예술위원회 문예연감", "2005년도판 편람 기록(스캔본을 글자 인식으로 옮긴 자료)", "2005 공연 전시 시집 소설 단행본 문학상 국악 양악 연주회 콩쿠르 음반 연극 뮤지컬 아동극 연극제 무용 발레 옛 자료", "yearbook_scan_search"),
)

# 아직 연결하지 않은 자료: 공공데이터포털에서 활용신청하면 바로 승인된다 (기관, 자료 이름, 찾는 말, 포털 번호)
WAITING: tuple[tuple[str, str, str, str], ...] = (
    ("한국관광공사", "지역 중심 관광지", "관광지 내비게이션 시군구 허브", "15128559"),
    ("국민체육진흥공단", "전국체육시설 정보", "체육시설 수영장 체육관 위치 안전", "15113986"),
    ("국민체육진흥공단", "국민체력100 체력 측정 결과", "체력 연령 측정값 건강", "15108938"),
    ("국민체육진흥공단", "국민체력100 체력인증센터 측정건수", "체력 센터", "15114286"),
    ("국민체육진흥공단", "스포츠강좌이용권 등록시설", "바우처 체육시설", "15107783"),
    ("국민체육진흥공단", "장애인스포츠강좌이용권 등록시설", "바우처 장애인 체육시설", "15107874"),
    ("국민체육진흥공단", "스포츠토토 연도별 발매매출", "체육진흥투표권", "15107854"),
    ("한국스포츠정책과학원", "스포츠정책과학원 연구보고서", "체육 정책 연구", "15108070"),
    ("영상물등급위원회", "영화 등급분류", "관람등급", "15127668"),
    ("영상물등급위원회", "비디오물 등급분류", "OTT 관람등급 영상물", "15127675"),
    ("영상물등급위원회", "온라인비디오물 자체등급분류", "OTT 관람등급 영상물", "15142196"),
    ("국립중앙도서관", "전국 도서관 정보", "도서관부호 주소", "15154373"),
    ("한국관광공사", "국문 관광정보", "관광지 음식점 숙박 행사 축제 여행 주소", "15101578"),
    ("한국관광공사", "캠핑장 정보(고캠핑)", "야영장 캠핑 여행", "15101933"),
    ("한국관광공사", "무장애 여행 정보", "장애인 고령자 관광지", "15101897"),
    ("한국관광공사", "반려동물 동반여행 정보", "펫 관광지 숙소 음식점", "15135102"),
    ("한국관광공사", "웰니스관광 정보", "건강 치유 관광지", "15144030"),
    ("한국관광공사", "의료관광 정보", "병원 외국인", "15143913"),
    ("한국관광공사", "코리아둘레길 코스(두루누비)", "걷기 트래킹 길", "15101974"),
)


def waiting() -> tuple[dict[str, Any], ...]:
    return tuple({"provider": p, "name": n, "path": "", "id": i, "more": more, "apply": f"https://www.data.go.kr/data/{i}/openapi.do"} for p, n, more, i in WAITING)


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
