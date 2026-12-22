"""출처·안내 문구와 문화셈터 화면 링크 (규칙 6, 7).

표 화면 링크 형식(2026-11-30 사이트에서 확인):
  https://stat.mcst.go.kr/portal/subject/subjectNN/{통계ID}/stat/{통계표ID}
  NN은 분야 번호. 번호가 틀려도 표는 열리지만 화면의 경로 표시가 틀리므로 맞춰 쓴다.
"""

from __future__ import annotations

from typing import Any

SITE_URL = "https://stat.mcst.go.kr"
SOURCE_TEXT = "출처: 문화체육관광부 문화셈터(https://stat.mcst.go.kr)"
# 문화셈터는 통계표별 공공누리 유형을 밝히지 않고, 공공데이터포털 등록본도 조사·등록 시점마다
# 제1유형/제4유형 등으로 다르다(2026-11-30 확인, docs/api_notes.md 8절). 그래서 유형을 단정하지 않는다.
LICENSE_NOTE = (
    "이용 조건은 문화셈터 저작권정책과 각 자료의 공공누리 표시를 따릅니다. "
    "공공누리 유형은 자료마다 다를 수 있고(예: 상업적 이용금지·변경금지), "
    "공공누리 표시가 없는 자료는 작성기관과 협의가 필요할 수 있습니다. "
    "보고서·상업적 활용 전에는 통계표 화면(link)에서 이용 조건을 확인하세요."
)
# 이 도구의 이용조건·업데이트 문의처(2026-12-22 사용자 지정). 문화셈터의 공식 문의처가 아니다.
CONTACT = "이 도구의 이용조건·업데이트 문의: 강용수 (kys@kcti.re.kr)"
NOTICE = "문화체육관광부와 무관한 비공식 도구입니다. 수치는 문화셈터 Open API 응답을 그대로 옮긴 것입니다."
UNIT_NOTE = "단위는 API 응답에 포함되지 않습니다. 통계표 이름과 항목으로 판단하세요(예: ~률·비율은 %, 시간·금액은 표 이름 참고)."

# 분야 ID → 사이트 메뉴 번호 (6개 모두 사이트에서 확인)
SUBJECT_NO = {
    "STBL-1014250": "01",  # 문화
    "STBL-1030638": "02",  # 예술
    "STBL-1014252": "03",  # 콘텐츠
    "STBL-1014253": "04",  # 관광
    "STBL-1014255": "05",  # 체육
    "STBL-1030639": "06",  # 종합
}


def table_link(category_id: str | None, stat_id: str | None, table_id: str) -> str:
    no = SUBJECT_NO.get(category_id or "")
    if no and stat_id:
        return f"{SITE_URL}/portal/subject/subject{no}/{stat_id}/stat/{table_id}"
    return SITE_URL


def build_source(
    *,
    stat_name: str | None,
    table_name: str,
    table_id: str,
    years: list[str],
    link: str,
) -> dict[str, Any]:
    return {
        "stat_name": stat_name or "통계명 미확인(search_stat_tables나 browse_stat_tree로 찾은 표면 표시됨)",
        "table_name": table_name,
        "table_id": table_id,
        "years": years,
        "link": link,
        "retrieved_via": "문화셈터 Open API (최대 7일 캐시)",
        "citation": SOURCE_TEXT,
        "license_note": LICENSE_NOTE,
        "notice": NOTICE,
    }
