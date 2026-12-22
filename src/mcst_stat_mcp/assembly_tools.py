"""열린국회정보(국회사무처) 의안 도구: bill_search(찾기) → bill_detail(하나 자세히).

server.py가 register(mcp)로 등록한다. 키는 ASSEMBLY_API_KEY.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import assembly
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client

BILL_CITATION = "출처: 열린국회정보(국회사무처, https://open.assembly.go.kr) 의안정보 통합 API"
BILL_NOTICE = "국회·국회사무처와 무관한 비공식 도구입니다. 내용은 열린국회정보 Open API 응답을 옮긴 것입니다."
ALT_NOTE = (
    "'대안반영폐기'는 그 의안 자체는 폐기됐지만 내용이 위원회 대안 등에 반영됐다는 뜻이라 단순 부결·폐기와 구분합니다."
)
STATUS = {"계류": "계류의안", "계류의안": "계류의안", "처리": "처리의안", "처리의안": "처리의안"}

# (단계, {결과 이름: 응답 항목})
STEPS = (
    ("접수(제안)", {"date": "PPSL_DT"}),
    ("소관위원회", {"committee": "JRCMIT_NM", "referred": "JRCMIT_CMMT_DT", "presented": "JRCMIT_PRSNT_DT",
                "decided": "JRCMIT_PROC_DT", "result": "JRCMIT_PROC_RSLT"}),
    ("법제사법위원회 체계자구심사", {"referred": "LAW_CMMT_DT", "presented": "LAW_PRSNT_DT",
                        "decided": "LAW_PROC_DT", "result": "LAW_PROC_RSLT"}),
    ("본회의", {"presented": "RGS_PRSNT_DT", "decided": "RGS_RSLN_DT", "meeting": "RGS_CONF_NM", "result": "RGS_CONF_RSLT"}),
    ("정부이송", {"date": "GVRN_TRSF_DT"}),
    ("공포", {"date": "PROM_DT", "law_name": "PROM_LAW_NM", "number": "PROM_NO"}),
)
DOCS = {
    "committee_report_pdf": "PDF_URL1", "committee_report_hwp": "HWP_URL1",
    "legislation_review_pdf": "PDF_URL2", "legislation_review_hwp": "HWP_URL2",
}


def bill_source(link: str | None = None) -> dict[str, Any]:
    return {
        "provider": "열린국회정보(국회사무처)",
        "dataset": "의안정보 통합 API",
        "link": link or assembly.PAGE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": BILL_CITATION,
        "license_note": "이용조건(열린국회정보 표시): 공공누리 출처표시.",
        "notice": BILL_NOTICE,
    }


def _text(row: dict[str, Any], key: str) -> str | None:
    """빈칸(' ')도 없는 값으로 본다."""
    return str(row.get(key) or "").strip() or None


def _base(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "bill_no": _text(r, "BILL_NO"),
        "name": _text(r, "BILL_NM"),
        "term": _text(r, "ERACO"),
        "kind": _text(r, "BILL_KND"),
        "proposer_type": _text(r, "PPSR_KND"),
        "proposer": _text(r, "PPSR_NM"),
        "proposed": _text(r, "PPSL_DT"),
        "committee": _text(r, "JRCMIT_NM"),
        "status": _text(r, "PASSGUBN"),
        "stage": _text(r, "PROC_STAGE_CD"),
        "committee_result": _text(r, "JRCMIT_PROC_RSLT"),
        "plenary_result": _text(r, "RGS_CONF_RSLT"),
    }


def _brief(r: dict[str, Any]) -> dict[str, Any]:
    return {**_base(r), "plenary_date": _text(r, "RGS_RSLN_DT"), "promulgated": _text(r, "PROM_DT"), "link": _text(r, "LINK_URL")}


def _timeline(r: dict[str, Any]) -> list[dict[str, Any]]:
    """날짜나 결과가 있는 단계만 순서대로."""
    out: list[dict[str, Any]] = []
    for step, fields in STEPS:
        got = {name: v for name, key in fields.items() if (v := _text(r, key))}
        if got:
            out.append({"step": step, **got})
    return out


def _proposed(value: str | None) -> str | None:
    """'2026', '2026-12', '20261211' → API가 알아듣는 'YYYY[-MM[-DD]]'."""
    s = re.sub(r"[\s./-]", "", str(value or ""))
    if not s:
        return None
    if not re.fullmatch(r"\d{4}(\d{2}){0,2}", s):
        raise ToolError("proposed는 연도·연월·날짜(예: 2026, 2026-12, 2026-12-11)여야 합니다.")
    return "-".join(p for p in (s[:4], s[4:6], s[6:8]) if p)


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def bill_search(
        bill_name: str | None = None,
        committee: str | None = None,
        term: str | int | None = None,
        proposer_type: str | None = None,
        proposed: str | None = None,
        bill_kind: str | None = None,
        plenary_result: str | None = None,
        status: str | None = None,
        rows: int = 30,
        page: int = 1,
    ) -> dict[str, Any]:
        """국회 의안(법률안·예산안·결의안 등)을 찾는다. 열린국회정보 의안정보 통합 API(인증키 ASSEMBLY_API_KEY 필요).

        - bill_name: 의안명 일부(예 '관광진흥법', '예술인'). 띄어쓰기까지 이어진 글자로 찾으므로 짧은 한 단어가 좋다
        - committee: 소관위원회 일부(예 '문화체육관광'). 위원회 이름은 대수마다 다를 수 있다
        - term: 국회 대수(예 22). 비우면 현재 국회. 한 번에 한 대수만 찾는다
        - proposer_type: 제안자 구분('의원', '정부', '위원장'). 의원 이름으로는 찾을 수 없다
        - proposed: 제안 시기('2026', '2026-12', '2026-12-11')
        - bill_kind: 의안 종류(예 '법률안', '예산안')
        - plenary_result: 본회의 결과 일부. '가결'이면 원안가결·수정가결 모두, '대안반영'이면 대안반영폐기
        - status: '계류' 또는 '처리'. 조건에 맞는 의안 중 최신 1,000건 안에서 거른다
        - rows: 한 쪽 줄 수(기본 30, 최대 100), page: 쪽 번호
        의안명은 법 이름이지 내용이 아니다. 내용(제안이유)은 없으니 link의 의안정보시스템에서 확인하라고 안내한다.
        건수를 말할 때는 note를 함께 확인하고, 답할 때 source.citation을 밝힌다. 하나를 자세히 보려면 bill_detail.
        """

        async def run() -> dict[str, Any]:
            params = {
                "ERACO": assembly.term_name(term if term not in (None, "") else assembly.current_term()),
                "BILL_NM": (bill_name or "").strip(),
                "JRCMIT_NM": (committee or "").strip(),
                "PPSR_KND": (proposer_type or "").strip(),
                "PPSL_DT": _proposed(proposed) or "",
                "BILL_KND": (bill_kind or "").strip(),
                "RGS_CONF_RSLT": (plenary_result or "").strip(),
            }
            params = {k: v for k, v in params.items() if v}
            want = None
            if (status or "").strip():
                want = STATUS.get(status.strip())
                if want is None:
                    raise ToolError("status는 '계류' 또는 '처리'여야 합니다.")
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            client = get_ext_client("assembly")
            notes: list[str] = []
            if want is None:
                data = await client.fetch(assembly.BY_TERM, params, pg, size)
                found = items = assembly.distinct(data["rows"])
                matched, more = data["total"], data["total"] > pg * size
            else:
                data = await client.fetch(assembly.BY_TERM, params, 1, assembly.MAX_ROWS)
                found = assembly.distinct(data["rows"])
                hits = [r for r in found if _text(r, "PASSGUBN") == want]
                items = hits[(pg - 1) * size: pg * size]
                matched, more = len(hits), len(hits) > pg * size
                if data["total"] > len(data["rows"]):
                    notes.append(f"조건에 맞는 {data['total']}건 중 앞 {len(data['rows'])}건 안에서만 '{want}'을 골랐으므로 "
                                 "matched는 전체 건수가 아닙니다. 의안명·위원회·제안 시기로 좁히세요.")
            dup = len(data["rows"]) - len(found)
            if dup:
                notes.append(f"원본 응답에 똑같은 줄이 {dup}개 겹쳐 있어 뺐습니다."
                             + (" matched는 겹친 줄이 포함된 원본 건수라 실제보다 클 수 있습니다." if want is None else ""))
            out: dict[str, Any] = {
                "conditions": {**params, **({"status": want} if want else {})},
                "matched": matched,
                "page": pg,
                "bills": [_brief(r) for r in items],
            }
            if any("대안반영" in (b["plenary_result"] or "") + (b["committee_result"] or "") for b in out["bills"]):
                notes.append(ALT_NOTE)
            if not items:
                notes.append("이 쪽에는 의안이 없습니다. page를 줄여 보세요." if matched else
                             "조건에 맞는 의안이 없습니다. 의안명은 띄어쓰기까지 같아야 하니 더 짧은 한 단어로 찾거나"
                             "(예 '관광 진흥' → '관광'), term(대수)을 바꿔 보세요.")
            elif more:
                notes.append(f"{matched}건 중 {len(items)}건을 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다.")
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = bill_source()
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def bill_detail(bill_no: str) -> dict[str, Any]:
        """의안 하나의 심사 경과를 본다: 접수 → 소관위 → 법사위 → 본회의 → 정부이송 → 공포, 검토·심사보고서 링크.

        - bill_no: 의안번호(예 '2221637'). 모르면 bill_search로 찾는다
        timeline에는 날짜나 결과가 있는 단계만 나온다. 없는 단계는 '아직 안 했거나 자료에 없음'이며 어느 쪽인지 단정하지 않는다.
        제안이유·조문은 없으니 source.link(의안정보시스템)를 안내한다. 답할 때 source.citation을 밝힌다.
        """

        async def run() -> dict[str, Any]:
            no = str(bill_no or "").strip()
            if not re.fullmatch(r"\d{5,8}", no):
                raise ToolError("bill_no는 숫자로 된 의안번호(예: 2221637)여야 합니다. 모르면 bill_search로 찾아 주세요.")
            client = get_ext_client("assembly")
            first = assembly.distinct((await client.fetch(assembly.BY_NUMBER, {"BILL_NO": no}, 1, 5))["rows"])
            if not first:
                raise ToolError(f"의안번호 {no}인 의안을 찾지 못했습니다. bill_search로 번호를 확인해 주세요.")
            row, notes = first[0], []
            if term := _text(row, "ERACO"):  # 심사 단계·보고서 링크는 버전 2에만 있다
                more = (await client.fetch(assembly.BY_TERM, {"ERACO": term, "BILL_NO": no}, 1, 5))["rows"]
                same = next((r for r in more if r.get("BILL_ID") == row.get("BILL_ID")), None)
                if same is not None:
                    row = {**row, **same}
                else:
                    notes.append("심사 단계(stage)와 보고서 링크는 받지 못했습니다.")
            if len(first) > 1:
                notes.append(f"같은 의안번호로 서로 다른 줄이 {len(first)}개 있어 첫 줄을 보였습니다. source.link에서 확인하세요.")
            out: dict[str, Any] = {
                **_base(row),
                "session": _text(row, "PPSL_SESS"),
                "timeline": _timeline(row),
                "documents": {name: url for name, key in DOCS.items() if (url := _text(row, key))},
            }
            if "대안반영" in (out["plenary_result"] or "") + (out["committee_result"] or ""):
                notes.append(ALT_NOTE)
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = bill_source(_text(row, "LINK_URL"))
            return out

        return await _guard(run)
