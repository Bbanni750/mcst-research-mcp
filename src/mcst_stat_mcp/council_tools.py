"""지방의회 도구: council_minutes_search, council_minutes_read, council_bill_search. 키는 CLIK_API_KEY."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from typing import Any
from urllib.parse import unquote_plus

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import council as C
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client, parse_date
from .gokr import drop_empty

SCAN_PAGES = 10  # 위원회 이름으로 고를 때 읽는 쪽(한 쪽 100건)
LAG = "의회마다 회의록이 올라오는 데 걸리는 시간이 달라, 최근 회의는 아직 없을 수 있습니다. '[임시]' 회의록은 나중에 고쳐질 수 있습니다. 같은 회의가 두 번 올라온 경우가 있어 회의 수로 세면 안 됩니다."
MATCH = "건수는 기관 검색이 센 회의록 수이며 낱말이 나온 횟수가 아닙니다. 낱말을 나눠 찾은 것이 섞일 수 있으니 council_minutes_read로 실제 발언을 확인하세요."
SPLIT = "발언자는 의회마다 다른 회의록 모양을 이 도구가 나눈 것입니다. 인용하기 전에 원문을 확인하세요. 의원이 아닌 사람은 직책만 보여 줍니다."
UNSPLIT = "이 회의록은 발언자를 나누지 못해 글만 보여 줍니다. 누가 한 말인지 짐작해서 답하지 마세요."
OLD = "광주광역시의회와 전라남도의회 자료는 2026년 6월까지입니다. 그 뒤는 '전남광주통합특별시의회'로 찾으세요."
BILL = "처리 결과가 비었거나 '분류불가'인 의안이 있습니다. 부결이나 계류로 짐작하지 말고 의회에서 확인하세요."


def council_source(dataset: str, link: str | None = None, period: str | None = None) -> dict[str, Any]:
    return drop_empty({
        "provider": "국회도서관 지방의정포털(CLIK)", "dataset": dataset, "period": period, "link": link or C.SITE_URL, "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 국회도서관 지방의정포털, {dataset}, {C.SITE_URL}", "license_note": "국회도서관에 문의해 확인(2026년 12월): Open API는 누구나 쓸 수 있고, 센 값과 짧은 문장은 출처를 밝히고 실을 수 있습니다. 열린국회정보 Open API 이용약관과 지방의정포털 이용약관을 지켜야 합니다. 회의록 전문을 옮겨 싣는 것은 확인한 범위가 아니므로 포털에 따로 물어보세요. 한 사람의 발언만 모아 엮는 것은 저작권법 제24조의 자유이용에서 빠집니다.",
        "notice": "국회도서관·지방의회와 무관한 비공식 도구입니다.",
    })


def _council(name: str | None) -> tuple[str, str] | None:
    if not (name or "").strip():
        return None
    found = C.find_councils(name)  # type: ignore[arg-type]
    if len(found) == 1:
        return found[0]
    if not found:
        raise ToolError(f"'{name}'에 맞는 지방의회를 찾지 못했습니다. '경기도의회', '화성시의회'처럼 적어 주세요.")
    raise ToolError(f"'{name}'에 맞는 의회가 {len(found)}곳입니다. 하나를 골라 주세요: {', '.join(n for _, n in found[:15])}{' 등' if len(found) > 15 else ''}")


def _dates(start: str | None, end: str | None) -> tuple[date | None, date | None]:
    a, b = parse_date(start, "start_date"), parse_date(end, "end_date")
    if a and b and a > b:
        raise ToolError("start_date가 end_date보다 늦습니다.")
    return a, b


def _period(a: date | None, b: date | None) -> str:
    return f"{a or '처음'}~{b or '최근'}" if a or b else "전체 기간"


def _squash(s: Any) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def clip(text: str, words: list[str], limit: int) -> str:
    """길면 찾는 낱말 앞뒤만 남긴다. 줄인 자리는 …로 표시한다."""
    if len(text) <= limit:
        return text
    spots = [m.start() for w in words if (m := re.search(r"\s*".join(map(re.escape, w)), text, re.I))]
    a = max(0, min(spots) - limit // 3) if spots else 0
    b = min(len(text), a + limit)
    a = max(0, b - limit)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def council_minutes_search(keyword: str | None = None, council: str | None = None, committee: str | None = None, start_date: str | None = None, end_date: str | None = None,
                                     agenda_only: bool = False, rows: int = 20, page: int = 1) -> dict[str, Any]:
        """지방의회(광역·기초) 회의록을 낱말·의회·위원회·날짜로 찾는다(국회도서관 지방의정포털). 최근 회의부터 보여 준다.

        - keyword: 회의록에 나온 낱말(예 '문화재단'), agenda_only: True면 안건에서만 찾는다
        - council: 의회 이름(예 '서울', '경기도의회', '화성시의회', '전남광주'). 비우면 전국. keyword와 council 가운데 하나는 넣어야 한다
        - committee: 회의 이름 일부(예 '문화', '본회의', '행정사무감사')
        - start_date, end_date: 회의한 날(예 '2026-01-01')
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        결과의 id를 council_minutes_read에 넣으면 발언을 읽을 수 있다. 국회 회의록은 minutes_search를 쓴다. cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            who, (a, b), word = _council(council), _dates(start_date, end_date), (keyword or "").strip()
            if not word and not who:
                raise ToolError("keyword(찾는 낱말)와 council(의회 이름) 가운데 하나는 넣어 주세요.")
            if agenda_only and not word:
                raise ToolError("agenda_only는 keyword와 함께 쓰세요.")
            client = get_ext_client("clik")
            q = {"searchType": "MTR_SJ" if agenda_only else "ALL", "searchKeyword": word, "rasmblyId": who[0] if who else ""}
            lo, hi = await client.minutes_span(q, a, b)
            size, pg, want = _clamp(rows, 1, 100), max(1, int(page)), _squash(committee)
            q["sort"] = "MTG_DE/DESC"
            out: dict[str, Any] = {"council": who[1] if who else "전국", "period": _period(a, b), "found": hi - lo}
            cautions = [LAG, *([MATCH] if word else []), *([OLD] if who and who[0] in C.MERGED else [])]

            async def take(i: int, j: int) -> list[dict[str, Any]]:
                got: list[dict[str, Any]] = []
                for p in range(i - i % C.MAX_ROWS, j, C.MAX_ROWS):  # 100건 단위로 받아 캐시를 다시 쓴다
                    r = (await client.find("minutes", q, p, C.MAX_ROWS))["rows"]
                    got += r[max(0, i - p): j - p]
                return got

            if want:
                read = min(hi, lo + SCAN_PAGES * C.MAX_ROWS)
                hit = [r for r in await take(lo, read) if want in _squash(r.get("MTGNM"))]
                out |= {"matched": len(hit), "complete": read >= hi, "meetings_by_name": dict(Counter(str(r.get("MTGNM")) for r in hit).most_common(10))}
                if read < hi:
                    cautions.append(f"{hi - lo:,}건 중 최근 {read - lo:,}건에서만 위원회 이름을 골랐습니다. matched는 전체 수가 아닙니다. 의회나 기간을 좁히세요.")
                part, total = hit[(pg - 1) * size: pg * size], len(hit)
            else:
                i = lo + (pg - 1) * size
                part, total = await take(i, min(hi, i + size)) if i < hi else [], hi - lo
            out |= {"page": pg, "minutes": [drop_empty({"id": r.get("DOCID"), "date": C.day_text(r.get("MTG_DE")), "council": r.get("RASMBLY_NM"), "meeting": r.get("MTGNM"), "session": f"제{r['RASMBLY_SESN']}회" if r.get("RASMBLY_SESN") else None,
                                                        "sitting": f"제{r['MINTS_ODR']}차" if r.get("MINTS_ODR") not in (None, "", "0") else None}) for r in part], "cautions": cautions}
            if not total:
                out["note"] = "맞는 회의록이 없습니다. 낱말을 줄이거나 기간을 넓혀 보세요." + (" 의회마다 위원회 이름이 다르니 committee를 비우고 이름을 먼저 확인해 보세요." if want else "")
            elif total > pg * size:
                out["note"] = f"{total:,}건 중 {len(part)}건입니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = council_source("지방의회 회의록", period=_period(a, b))
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def council_minutes_read(minutes_id: str, keyword: str | None = None, speaker: str | None = None, context: int = 1, rows: int = 10, page: int = 1) -> dict[str, Any]:
        """지방의회 회의록 하나에서 발언을 읽는다(국회도서관 지방의정포털). 낱말을 넣으면 그 낱말이 나온 발언과 앞뒤 발언만 보여 준다.

        - minutes_id: council_minutes_search 결과의 id
        - keyword: 찾는 낱말. 띄어 쓰면 한 발언에 모두 들어 있는 것만. 비우면 처음부터 차례로
        - speaker: 발언자 이름이나 직책 일부(예 '위원장', '문화체육관광국장')
        - context: 찾은 발언의 앞뒤로 함께 보여 줄 발언 수(기본 1, 최대 3)
        - rows: 한 쪽에 보여 줄 발언 수(기본 10, 최대 30), page: 쪽 번호
        hit이 true인 것이 찾은 발언이고 나머지는 앞뒤 발언이다. …는 글을 줄인 자리다. 보여 준 글에 없는 말을 지어내지 않는다. cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            doc = minutes_id.strip()
            if not re.fullmatch(r"[A-Za-z0-9]{5,40}", doc):
                raise ToolError("minutes_id는 council_minutes_search 결과의 id를 그대로 넣어 주세요.")
            d = await get_ext_client("clik").detail("minutes", doc)
            raw = str(d.get("MINTS_HTML") or "")
            if not raw:
                raise ToolError("이 회의록에는 글이 들어 있지 않습니다. id를 확인하거나 해당 의회 누리집에서 보세요.")
            talk, cautions = C.speeches(raw), [SPLIT]
            if not talk:
                talk = [{"no": n, "speaker": None, "member": None, "text": t} for n, t in enumerate(C.plain(raw).split("\n"), 1)]
                cautions = [UNSPLIT]
            words, by = [_squash(w) for w in (keyword or "").split()], _squash(speaker)
            hit = [i for i, s in enumerate(talk) if all(w in _squash(s["text"]) for w in words) and (not by or by in _squash(s["speaker"]))]
            size, pg, near = _clamp(rows, 1, 30), max(1, int(page)), _clamp(context, 0, 3) if words or by else 0
            chosen = set(hit[(pg - 1) * size: pg * size])
            show = sorted({j for i in chosen for j in range(max(0, i - near), min(len(talk), i + near + 1))})
            agenda = str(d.get("MTR_SJ") or "").strip()
            link = str(d.get("ORGINL_FILE_URL") or "")
            out = drop_empty({"id": doc, "council": d.get("RASMBLY_NM"), "meeting": d.get("MTGNM"), "date": C.day_text(d.get("MTG_DE")), "session": f"제{d['RASMBLY_SESN']}회" if d.get("RASMBLY_SESN") else None,
                              "agenda": clip(agenda, [], 600) if "조회된 안건이 없" not in agenda else None, "original_file": link if link.startswith("http") else None})
            out |= {"speeches_total": len(talk), "matched": len(hit), "page": pg}
            if words:
                out["hits_by_speaker"] = dict(Counter(talk[i]["speaker"] or "나누지 못함" for i in hit).most_common(10))
            out["speeches"] = [drop_empty({"no": talk[i]["no"], "speaker": talk[i]["speaker"], "hit": True if near and i in chosen else None, "text": clip(talk[i]["text"], words, 900 if i in chosen else 250)}) for i in show]
            out["cautions"] = cautions
            if not hit:
                out["note"] = "이 회의록에서 맞는 발언을 찾지 못했습니다. 낱말을 줄이거나 speaker를 비워 보세요. 안건 이름에만 나온 낱말일 수도 있습니다."
            elif len(hit) > pg * size:
                out["note"] = f"맞는 발언 {len(hit):,}개 중 {len(chosen)}개입니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = council_source(f"{d.get('RASMBLY_NM') or '지방의회'} {d.get('MTGNM') or '회의록'}({C.day_text(d.get('MTG_DE')) or '날짜 없음'})", link if link.startswith("http") else None)
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def council_bill_search(keyword: str | None = None, council: str | None = None, start_date: str | None = None, end_date: str | None = None, bill_id: str | None = None,
                                  rows: int = 20, page: int = 1) -> dict[str, Any]:
        """지방의회 의안(조례안·동의안·예산안·건의안 등)을 낱말·의회·제안일로 찾는다(국회도서관 지방의정포털). 최근 제안부터 보여 준다.

        - keyword: 찾는 낱말(예 '문화예술 진흥 조례'). 의안 이름뿐 아니라 제안자와 요지에서도 찾는다
        - council: 의회 이름(예 '서울', '화성시의회'). 비우면 전국. keyword와 council 가운데 하나는 넣어야 한다
        - start_date, end_date: 제안한 날
        - bill_id: 결과의 id를 넣으면 그 의안의 위원회·본회의 처리 날짜와 결과, 요지, 첨부 이름을 보여 준다(다른 조건은 무시)
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        국회 의안은 bill_search, 시행 중인 조례 본문은 법령 자료에서 찾는다. cautions를 함께 알린다.
        """

        async def run() -> dict[str, Any]:
            client, names = get_ext_client("clik"), C.councils()
            if (bill_id or "").strip():
                doc = bill_id.strip()  # type: ignore[union-attr]
                if not re.fullmatch(r"[A-Za-z0-9]{5,40}", doc):
                    raise ToolError("bill_id는 council_bill_search 결과의 id를 그대로 넣어 주세요.")
                d = await client.detail("bill", doc)
                day = lambda k: C.day_text(d.get(k))  # noqa: E731
                files = d.get("BI_FILE_NM") or []
                bill = drop_empty({
                    "id": doc, "council": names.get(str(d.get("RASMBLY_ID"))), "no": d.get("BI_NO"), "name": d.get("BI_SJ"), "kind": d.get("BI_KND_NM"), "status": d.get("CL_STD_NM"), "proposed": day("ITNC_DE"), "proposer": d.get("PROPSR"),
                    "committee": drop_empty({"referred": day("CMIT_REPORT_DE"), "presented": day("CMIT_SBMISN_DE"), "decided": day("CMIT_PROCESS_DE"), "result": d.get("CMIT_RESULT")}),
                    "plenary": drop_empty({"reported": day("PLNMT_REPORT_DE"), "presented": day("PLNMT_SBMISN_DE"), "decided": day("PLNMT_PROCESS_DE"), "result": d.get("PLNMT_RESULT")}),
                    "sent": day("TRNSF_DE"), "promulgated": day("PRMLGT_DE"), "promulgation_no": d.get("PRMLGT_NO"), "withdrawn": day("DELETE_DT"), "outline": clip(C.plain(str(d.get("BI_OUTLINE") or "")), [], 1500),
                    "files": [unquote_plus(str(f)) for f in (files if isinstance(files, list) else [files])],
                })
                return {"bill": bill, "cautions": [BILL], "source": council_source(f"지방의회 의안({bill.get('name', doc)})")}
            who, (a, b), word = _council(council), _dates(start_date, end_date), (keyword or "").strip()
            if not word and not who:
                raise ToolError("keyword(찾는 낱말)와 council(의회 이름) 가운데 하나는 넣어 주세요.")
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            got = await client.find("bill", {"searchType": "ALL", "searchKeyword": word, "rasmblyId": who[0] if who else "", "itncStartDt": a.strftime("%Y%m%d") if a else "",
                                             "itncEndDt": b.strftime("%Y%m%d") if b else "", "sort": "ITNC_DE/DESC"}, (pg - 1) * size, size)
            total = got["total"]
            out: dict[str, Any] = {
                "council": who[1] if who else "전국", "period": _period(a, b), "matched": total, "page": pg,
                "bills": [drop_empty({"id": r.get("DOCID"), "proposed": C.day_text(r.get("ITNC_DE")), "council": r.get("RASMBLY_NM") or names.get(str(r.get("RASMBLY_ID"))) or f"의회 번호 {r.get('RASMBLY_ID')}", "no": r.get("BI_NO"),
                                      "name": r.get("BI_SJ"), "kind": r.get("BI_KND_NM"), "status": r.get("CL_STD_NM"), "proposer": r.get("PROPSR")}) for r in got["rows"]],
                "cautions": [BILL, *([OLD] if who and who[0] in C.MERGED else [])],
            }
            if not total:
                out["note"] = "맞는 의안이 없습니다. 낱말을 줄이거나 기간을 넓혀 보세요."
            elif total > pg * size:
                out["note"] = f"{total:,}건 중 {len(out['bills'])}건입니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = council_source("지방의회 의안", period=_period(a, b))
            return out

        return await _guard(run)
