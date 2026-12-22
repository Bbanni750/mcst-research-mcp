"""열린국회정보 회의록 도구: minutes_search(위원회 회의록), minutes_hearing_audit(공청회·국정감사 회의록).

server.py가 register(mcp)로 등록한다. 키는 의안과 같은 ASSEMBLY_API_KEY.

명세와 견본 호출로 확인한 것(2026-12-22):
- ncwgseseafwbuheph(위원회): DAE_NUM은 숫자만('22'), CONF_DATE 필수. CONF_DATE·COMM_NAME·SUB_NAME은 일부 글자로 찾는다
  ('2026-12', '-'도 통함). 한 줄이 회의가 아니라 **안건 하나**라서 CONFER_NUM으로 묶어야 회의가 된다.
- VCONFPHCONFLIST(공청회)·VCONFAPIGCONFLIST(국정감사): ERACO는 '제22대' 형식. 거르는 인자는 CMIT_CD뿐인데
  같은 코드에 서로 다른 위원회가 섞여 있어(22대 'AN'에 환경노동위·특위·산자위) 쓰지 않고, 받은 뒤 이름·날짜로 거른다.
- 발언 내용은 없다. 회의 목록과 회의록 PDF 링크만 준다.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import assembly
from .assembly_tools import _proposed, _text
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

COMMITTEE = "ncwgseseafwbuheph"
KINDS = {
    "공청회": ("VCONFPHCONFLIST", "공청회 회의록", "OOWY4R001216HX11518"),
    "국정감사": ("VCONFAPIGCONFLIST", "국정감사 회의록", "OOWY4R001216HX11507"),
}
COMMITTEE_PAGE = "OR137O001023MZ19321"
MAX_PAGES = 3
MAX_AGENDAS = 15
CONTENT_NOTE = "발언 내용은 이 자료에 없습니다. 회의에서 나온 말은 minutes_pdf(회의록 원문)를 열어 확인해야 하며, 추측해서 답하지 않습니다."


def minutes_source(dataset: str, page_id: str, term: int) -> dict[str, Any]:
    return {
        "provider": "열린국회정보(국회사무처)",
        "dataset": dataset,
        "term": f"제{term}대 국회",
        "link": f"{assembly.SITE_URL}/portal/data/service/selectAPIServicePage.do/{page_id}",
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 열린국회정보(국회사무처, {assembly.SITE_URL}) {dataset}",
        "license_note": "이용조건(열린국회정보 표시, 2026-12-22 확인): 공공누리 출처표시.",
        "notice": "국회·국회사무처와 무관한 비공식 도구입니다. 내용은 열린국회정보 Open API 응답을 옮긴 것입니다.",
    }


def _term_number(term: Any, when: str | None) -> int:
    """대수를 정한다. 비웠으면 날짜가 속한 대수, 날짜도 없으면 현재 국회."""
    if term not in (None, ""):
        return int(re.sub(r"\D", "", assembly.term_name(term)))
    if not when:
        return assembly.current_term()
    parts = [int(p) for p in when.split("-")]
    try:
        first = date(parts[0], parts[1] if len(parts) > 1 else 1, parts[2] if len(parts) > 2 else 1)
        last = date(parts[0], parts[1] if len(parts) > 1 else 12, parts[2] if len(parts) > 2 else 28)
    except ValueError:
        raise ToolError("date에 없는 날짜가 들어 있습니다.") from None
    a, b = assembly.current_term(first), assembly.current_term(last)
    if a != b:
        raise ToolError(f"{when}에는 제{a}대와 제{b}대 국회가 모두 있습니다. term을 정해 주세요.")
    if a < 13:
        raise ToolError("1988년 5월 이전 회의는 term(국회 대수)을 함께 정해 주세요.")
    return a


async def _fetch_all(client: Any, service: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    total = 0
    for page in range(1, MAX_PAGES + 1):
        data = await client.fetch(service, params, page, assembly.MAX_ROWS)
        rows.extend(data["rows"])
        total = data["total"]
        if not data["rows"] or len(rows) >= total:
            break
    return rows, total


def _agenda(value: str | None) -> str | None:
    """원본에 섞여 오는 '`#`' 표시를 지운다."""
    return re.sub(r"\s+", " ", (value or "").replace("`#`", "")).strip() or None


def _meetings(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """안건마다 한 줄인 응답을 회의 하나로 묶는다(순서 유지)."""
    found: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = _text(r, "CONFER_NUM") or _text(r, "CONF_ID") or _text(r, "TITLE") or ""
        m = found.setdefault(key, {
            "title": _text(r, "TITLE"), "date": _text(r, "CONF_DATE"), "committee": _text(r, "COMM_NAME"),
            "class": _text(r, "CLASS_NAME"), "agendas": [], "minutes_pdf": _text(r, "PDF_LINK_URL"),
            "summary_link": _text(r, "CONF_LINK_URL"), "video_link": _text(r, "VOD_LINK_URL"),
        })
        name = _agenda(_text(r, "SUB_NAME"))
        if name and name not in m["agendas"]:
            m["agendas"].append(name)
    for m in found.values():
        m["agendas"].sort(key=lambda s: int(n.group()) if (n := re.match(r"\d+", s)) else 10**6)
        m["agenda_count"] = len(m["agendas"])
        m["agendas"] = m["agendas"][:MAX_AGENDAS]
    return sorted(found.values(), key=lambda m: m["date"] or "", reverse=True)


def _finish(out: dict[str, Any], key: str, items: list[Any], size: int, pg: int, got: int, total: int, notes: list[str]) -> None:
    out["matched_meetings"] = len(items)
    out["page"] = pg
    out[key] = items[(pg - 1) * size: pg * size]
    if got < total:
        notes.append(f"원본 {total}줄 중 최신 {got}줄만 받아 matched_meetings는 전체 회의 수가 아닙니다. 날짜나 위원회로 좁히세요.")
    if not out[key]:
        notes.append("이 쪽에는 회의가 없습니다. page를 줄여 보세요." if items else
                     "조건에 맞는 회의가 없습니다. 더 짧은 단어로 찾거나 term(대수)·date를 바꿔 보세요. "
                     "최근 회의록은 아직 올라오지 않았을 수 있습니다.")
    elif len(items) > pg * size:
        notes.append(f"{len(items)}개 회의 중 {len(out[key])}개를 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다.")
    out["note"] = " ".join([*notes, CONTENT_NOTE])


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def minutes_search(
        agenda: str | None = None,
        committee: str | None = None,
        date: str | None = None,
        term: str | int | None = None,
        meeting_class: str | None = None,
        rows: int = 20,
        page: int = 1,
    ) -> dict[str, Any]:
        """국회 상임위원회·특별위원회 회의록을 안건·위원회·날짜로 찾는다(인증키 ASSEMBLY_API_KEY 필요, 의안과 같은 키).

        - agenda: 안건명 일부(예 '관광진흥법', '뮤지컬산업'). 띄어쓰기까지 이어진 글자로 찾으므로 짧은 한 단어가 좋다
        - committee: 위원회명 일부(예 '문화체육관광'). 소위원회도 함께 나온다
        - date: 회의 시기('2026', '2026-12', '2026-12-02')
        - term: 국회 대수(예 22). 비우면 date가 속한 대수, date도 없으면 현재 국회
        - meeting_class: 회의 종류 일부('상임위원회', '특별위원회')
        - rows: 한 쪽 회의 수(기본 20, 최대 50), page: 쪽 번호
        agenda·committee·date 중 하나는 있어야 한다. agenda로 찾으면 agendas에는 그 단어가 든 안건만 나온다.
        회의 목록과 회의록 PDF 링크만 있고 **발언 내용은 없다**. 누가 무슨 말을 했는지 추측하지 말고 minutes_pdf를 안내한다.
        공청회·국정감사 회의록만 모아 보려면 minutes_hearing_audit을 쓴다.
        """

        async def run() -> dict[str, Any]:
            when = _proposed_date(date)
            given = {"SUB_NAME": (agenda or "").strip(), "COMM_NAME": (committee or "").strip(),
                     "CLASS_NAME": (meeting_class or "").strip()}
            if not (given["SUB_NAME"] or given["COMM_NAME"] or when):
                raise ToolError("agenda(안건명), committee(위원회명), date(시기) 중 하나는 정해 주세요.")
            no = _term_number(term, when)
            # CONF_DATE는 필수인데 일부 글자로 찾으므로, 시기를 안 정했으면 모든 날짜에 있는 '-'를 넣는다.
            params = {"DAE_NUM": str(no), "CONF_DATE": when or "-", **{k: v for k, v in given.items() if v}}
            got, total = await _fetch_all(get_ext_client("assembly"), COMMITTEE, params)
            size, pg = _clamp(rows, 1, 50), max(1, int(page))
            out: dict[str, Any] = {"conditions": {
                "term": f"제{no}대", "agenda": given["SUB_NAME"] or None, "committee": given["COMM_NAME"] or None,
                "date": when, "meeting_class": given["CLASS_NAME"] or None}}
            _finish(out, "meetings", _meetings(got), size, pg, len(got), total, [])
            out["source"] = minutes_source("위원회 회의록", COMMITTEE_PAGE, no)
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def minutes_hearing_audit(
        kind: str,
        committee: str | None = None,
        date: str | None = None,
        term: str | int | None = None,
        rows: int = 30,
        page: int = 1,
    ) -> dict[str, Any]:
        """국회 공청회 또는 국정감사 회의록 목록과 PDF 링크를 찾는다(인증키 ASSEMBLY_API_KEY 필요, 의안과 같은 키).

        - kind: '공청회' 또는 '국정감사'
        - committee: 위원회명 일부(예 '문화체육관광')
        - date: 회의 시기('2026', '2026-10', '2026-10-14')
        - term: 국회 대수(예 22). 비우면 date가 속한 대수, date도 없으면 현재 국회
        - rows: 한 쪽 회의 수(기본 30, 최대 100), page: 쪽 번호
        공청회 주제, 국정감사 대상 기관, **발언 내용은 없다**. 추측하지 말고 minutes_pdf를 안내한다.
        """

        async def run() -> dict[str, Any]:
            k = "".join(str(kind or "").split())
            k = "국정감사" if k in ("국감", "국정감사") else k
            if k not in KINDS:
                raise ToolError("kind는 '공청회' 또는 '국정감사'여야 합니다.")
            service, dataset, page_id = KINDS[k]
            when, want = _proposed_date(date), "".join((committee or "").split())
            no = _term_number(term, when)
            got, total = await _fetch_all(get_ext_client("assembly"), service, {"ERACO": f"제{no}대"})
            items = [
                {"date": _text(r, "CONF_DT"), "committee": _text(r, "CMIT_NM"), "kind": _text(r, "CONF_KND"),
                 "session": _text(r, "SESS"),
                 # 국정감사의 차수는 모두 '개회식'이나 '제999차'로 와서 뜻이 없다
                 **({"meeting_no": _text(r, "DGR")} if k == "공청회" else {}),
                 "minutes_pdf": _text(r, "DOWN_URL")}
                for r in assembly.distinct(got)
                if (not when or (_text(r, "CONF_DT") or "").startswith(when))
                and (not want or want in "".join((_text(r, "CMIT_NM") or "").split()))
            ]
            items.sort(key=lambda m: m["date"] or "", reverse=True)
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            notes = ["감사를 받은 기관 이름은 이 자료에 없습니다."] if k == "국정감사" else ["공청회 주제는 이 자료에 없습니다."]
            out: dict[str, Any] = {"conditions": {"kind": k, "term": f"제{no}대", "committee": (committee or "").strip() or None,
                                                  "date": when}}
            _finish(out, "meetings", items, size, pg, len(got), total, notes)
            out["source"] = minutes_source(dataset, page_id, no)
            return out

        return await _guard(run)


def _proposed_date(value: str | None) -> str | None:
    try:
        return _proposed(value)
    except ToolError:
        raise ToolError("date는 연도·연월·날짜(예: 2026, 2026-12, 2026-12-02)여야 합니다.") from None
