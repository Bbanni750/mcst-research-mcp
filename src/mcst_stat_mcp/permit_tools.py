"""지방행정 인허가 도구: permit_types → permit_stats, permit_search. server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import permits
from .extbase import ExternalApiError
from .ext_tools import READ_ONLY, _clamp, _guard, get_ext_client, parse_date, ymd

MAX_CLOSED = 6000  # 폐업 연도를 세려고 한 번에 읽는 줄 수(60쪽). 하루 한도가 업종마다 500건이다
COUNT_NOTE = (
    "인허가 대장의 줄 수입니다. 한 곳이 업종을 여러 개 가지면 업종마다 세고, 다른 시군구로 옮기거나 다시 허가받으면 새 줄이 생길 수 있어 "
    "실제 사업체 수와 다를 수 있습니다. '영업/정상'에는 신고 없이 문을 닫은 곳이 남아 있을 수 있습니다."
)
MERGED_NOTE = "광주와 전남은 원자료가 '전남광주통합특별시' 하나로 되어 있어 나눠 볼 수 없습니다."


def permit_source(t: dict[str, str]) -> dict[str, Any]:
    url = permits.apply_url(t)
    return {
        "provider": "행정안전부(공공데이터포털)",
        "dataset": f"지방행정 인허가 데이터, {t['name']}",
        "link": url,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": f"출처: 행정안전부 지방행정 인허가 데이터({t['name']}, 공공데이터포털, {url})",
        "license_note": "이용허락범위(공공데이터포털 표시): 제한 없음.",
        "data_note": "매일 갱신되며 이틀 전 기준입니다.",
        "notice": "행정안전부와 무관한 비공식 도구입니다. 합계와 비율은 이 도구가 센 값입니다.",
    }


def _row(r: dict[str, Any]) -> dict[str, Any]:
    out = {
        "name": r.get("BPLC_NM"), "status": r.get("SALS_STTS_NM"), "status_detail": r.get("DTL_SALS_STTS_NM"), "licensed": r.get("LCPMT_YMD"),
        "closed": r.get("CLSBIZ_YMD"), "address": r.get("ROAD_NM_ADDR") or r.get("LOTNO_ADDR"), "kind": r.get("CULTR_SPTS_TPBIZ_NM"),
        "detail_kind": r.get("TOUR_LDGBIZ_DTL_NM"), "area_m2": r.get("FCAR"), "seats": r.get("SEAT_CNT"), "rooms": r.get("GSRM_CNT"), "updated": r.get("DAT_UPDT_PNT"),
    }
    return {k: v for k, v in out.items() if v not in (None, "")}


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def permit_types(keyword: str | None = None, field: str | None = None, check: bool = False) -> dict[str, Any]:
        """행정안전부 지방행정 인허가 데이터의 업종 195종을 찾는다(공연장, 박물관·미술관, 관광숙박업, 게임제작업, 출판사, 체력단련장 등).

        - keyword: 업종 이름 일부(예 '영화', '여행', '숙박')
        - field: 분야. 문화(관광·영화·게임·음악 포함) | 생활(체육시설 포함) | 식품 | 건강 | 동물 | 자원환경 | 기타(출판사·인쇄사 포함)
        - check: true면 지금 인증키로 쓸 수 있는지 업종마다 시험해 usable로 알려 준다(한 번에 60종까지)
        업종마다 공공데이터포털에서 따로 활용신청해야 한다(자동승인, 무료). 안 된 업종은 apply_link로 안내한다.
        """

        async def run() -> dict[str, Any]:
            k = permits._key(keyword or "")
            rows = [t for t in permits.types() if (not field or t["field"] == field.strip()) and (not k or k in permits._key(t["name"]))]
            if not rows:
                raise ToolError("맞는 업종이 없습니다. keyword를 줄이거나 field를 문화, 생활, 식품, 건강, 동물, 자원환경, 기타 중에서 고르세요.")
            out = [{"name": t["name"], "field": t["field"], "apply_link": permits.apply_url(t)} for t in rows]
            res: dict[str, Any] = {"count": len(out), "types": out, "note": "업종마다 따로 활용신청이 필요합니다. 인증키는 하나(DATA_GO_KR_API_KEY)를 같이 씁니다."}
            if check:
                if len(rows) > 60:
                    raise ToolError(f"check는 한 번에 60종까지입니다(지금 {len(rows)}종). keyword나 field로 좁혀 주세요.")
                client = get_ext_client("permits")
                for t, o in zip(rows, out):
                    try:
                        await client.fetch(t, permits.region_cond("세종") if permits.needs_region(t) else {})
                        o["usable"] = True
                    except ExternalApiError as e:
                        o["usable"] = False if e.code in ("20", "30") else None
                        if o["usable"] is None:
                            o["problem"] = e.message
                res["usable_count"] = sum(o["usable"] is True for o in out)
            return res

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def permit_stats(
        business_type: str,
        by: str = "status",
        region: str | None = None,
        status: str | None = None,
        start_year: int | None = None,
        end_year: int | None = None,
    ) -> dict[str, Any]:
        """지방행정 인허가 데이터로 업종의 건수를 센다: 영업 상태별, 시도별, 새로 인허가된 해별, 폐업한 해별.

        - business_type: 업종 이름(예 '공연장', '관광숙박업', '노래연습장업'). permit_types로 찾는다
        - by: status(영업 상태별) | region(시도별) | licensed_year(인허가 연도별 새 인허가) | closed_year(폐업 연도별)
        - region: 시도 이름으로 좁히기(예 '서울'). by=region에는 쓰지 않는다
        - status: 영업 | 휴업 | 폐업 | 취소 | 제외 | 전체. by=region의 기본은 영업, licensed_year의 기본은 전체
        - start_year, end_year: licensed_year·closed_year의 범위(기본 최근 10년, 최대 40년)
        결과의 cautions를 수치와 함께 알린다. 인허가 건수를 사업체 수나 매출의 변화로 바꿔 말하지 않는다.
        """

        async def run() -> dict[str, Any]:
            t = permits.resolve_type(business_type)
            reg, today = permits.resolve_region(region), date.today()
            client = get_ext_client("permits")
            cautions, notes = [COUNT_NOTE], []
            if reg == "전남광주":
                cautions.append(MERGED_NOTE)
            st = permits.resolve_status(status)
            if by == "region" and not status:
                st = "01"
            cond = {"SALS_STTS_CD::EQ": st} if st else {}
            y1 = int(end_year or today.year)
            y0 = int(start_year or y1 - 9)
            if by in ("licensed_year", "closed_year") and not (1900 <= y0 <= y1 <= today.year and y1 - y0 < 40):
                raise ToolError("연도 범위는 올해까지, 한 번에 최대 40년입니다.")
            if by == "status":
                if status:
                    raise ToolError("by='status'에는 status를 넣지 않습니다.")
                total = await client.count(t, region=reg)
                rows = [{"status": n, "count": await client.count(t, {"SALS_STTS_CD::EQ": c}, reg)} for c, n in permits.STATUS.items()]
            elif by == "region":
                if reg:
                    raise ToolError("by='region'에는 region을 넣지 않습니다.")
                rows = [{"region": r, "count": await client.count(t, cond, r)} for r in permits.REGIONS]
                total = sum(r["count"] for r in rows) if permits.needs_region(t) else await client.count(t, cond)
                rows.sort(key=lambda r: -r["count"])
                cautions.append(MERGED_NOTE)
            elif by == "licensed_year":
                rows = [{"year": y, "count": await client.count(t, {**cond, "LCPMT_YMD::GTE": f"{y}0101", "LCPMT_YMD::LT": f"{y+1}0101"}, reg)} for y in range(y0, y1 + 1)]
                total = sum(r["count"] for r in rows)
            elif by == "closed_year":
                if status:
                    raise ToolError("by='closed_year'는 폐업한 곳만 셉니다. status를 비워 주세요.")
                cond, st = {"SALS_STTS_CD::EQ": "03"}, "03"
                all_closed = await client.count(t, cond, reg)
                if all_closed > MAX_CLOSED:
                    raise ToolError(f"폐업한 곳이 {all_closed:,}곳이라 한 번에 셀 수 없습니다(최대 {MAX_CLOSED:,}곳). region으로 좁혀 주세요.")
                years: Counter[str] = Counter()
                seen = 0
                for r in ([reg] if reg else list(permits.REGIONS) if permits.needs_region(t) else [None]):
                    page = 1
                    while True:
                        got = await client.fetch(t, {**cond, **(permits.region_cond(r) if r else {})}, page, permits.PAGE_SIZE)
                        for x in got["items"]:
                            years[str(x.get("CLSBIZ_YMD") or "")[:4]] += 1
                        seen += len(got["items"])
                        if page * permits.PAGE_SIZE >= got["total"] or not got["items"]:
                            break
                        page += 1
                rows = [{"year": y, "count": years.get(str(y), 0)} for y in range(y0, y1 + 1)]
                total = sum(r["count"] for r in rows)
                if seen != all_closed:
                    notes.append(f"폐업 {all_closed:,}건 중 {seen:,}건만 읽혔습니다. 자료가 바뀌는 중일 수 있으니 다시 조회해 확인하세요.")
                notes.append(f"폐업 {all_closed:,}건 중 폐업일이 비어 있는 {years.get('', 0):,}건은 어느 해에도 넣지 않았습니다. 취소·말소된 곳은 세지 않았습니다.")
            else:
                raise ToolError("by는 status, region, licensed_year, closed_year 중 하나여야 합니다.")
            gap = total - sum(r["count"] for r in rows)
            if gap:
                notes.append(f"전체 {total:,}건과 나눈 합이 {gap:,}건 다릅니다. 분류값이 비어 있거나 다른 값인 줄입니다.")
            if by in ("licensed_year", "closed_year") and y1 == today.year:
                notes.append(f"{y1}년은 아직 끝나지 않은 해이고 자료는 이틀 전 기준입니다.")
            out: dict[str, Any] = {
                "business_type": t["name"], "field": t["field"], "by": by, "region": reg or "전국",
                "status": "전체" if st is None else permits.STATUS[st], "total": total, "rows": rows, "cautions": cautions,
            }
            if notes:
                out["note"] = " ".join(notes)
            out["source"] = permit_source(t)
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def permit_search(
        business_type: str,
        name: str | None = None,
        region: str | None = None,
        address: str | None = None,
        status: str | None = "영업",
        licensed_from: str | None = None,
        licensed_to: str | None = None,
        rows: int = 20,
        page: int = 1,
    ) -> dict[str, Any]:
        """지방행정 인허가 데이터에서 개별 시설·업소를 찾는다(이름, 상태, 인허가일, 폐업일, 주소).

        - business_type: 업종 이름(예 '공연장', '박물관 및 미술관'). permit_types로 찾는다
        - name: 사업장 이름 일부
        - region: 시도 이름(예 '강원'). 음식점처럼 자료가 큰 업종은 꼭 넣어야 한다
        - address: 도로명주소에 들어 있는 글자(예 '종로구'). 도로명주소가 빈 곳은 빠진다
        - status: 영업(기본) | 휴업 | 폐업 | 취소 | 제외 | 전체
        - licensed_from, licensed_to: 인허가일 범위(예 '2026-01-01')
        - rows: 한 쪽 줄 수(기본 20, 최대 100), page: 쪽 번호
        matched는 조건에 맞는 전체 건수다. 건수만 필요하면 permit_stats를 쓴다. 전화번호는 돌려주지 않는다.
        """

        async def run() -> dict[str, Any]:
            t = permits.resolve_type(business_type)
            reg = permits.resolve_region(region)
            if permits.needs_region(t) and not reg:
                raise ToolError(f"'{t['name']}'은 자료가 커서 region(시도)을 꼭 넣어야 합니다.")
            st = permits.resolve_status(status)
            conds: dict[str, str] = permits.region_cond(reg) if reg else {}
            if st:
                conds["SALS_STTS_CD::EQ"] = st
            if (name or "").strip():
                conds["BPLC_NM::LIKE"] = name.strip()
            if (address or "").strip():
                conds["ROAD_NM_ADDR::LIKE"] = address.strip()
            a, b = parse_date(licensed_from, "licensed_from"), parse_date(licensed_to, "licensed_to")
            if a:
                conds["LCPMT_YMD::GTE"] = ymd(a)
            if b:
                conds["LCPMT_YMD::LT"] = ymd(date.fromordinal(b.toordinal() + 1))
            size, pg = _clamp(rows, 1, 100), max(1, int(page))
            got = await get_ext_client("permits").fetch(t, conds, pg, size)
            items = got["items"] if (pg - 1) * size < got["total"] else []
            out: dict[str, Any] = {
                "business_type": t["name"], "region": reg or "전국", "status": "전체" if st is None else permits.STATUS[st],
                "matched": got["total"], "page": pg, "items": [_row(r) for r in items], "cautions": [COUNT_NOTE],
            }
            if not items:
                out["note"] = "조건에 맞는 곳이 없습니다. 이름을 줄이거나 status를 '전체'로 바꿔 보세요."
            elif pg * size < got["total"]:
                out["note"] = f"{got['total']:,}건 중 {len(items)}건을 보였습니다. page={pg + 1}로 이어서 볼 수 있습니다."
            out["source"] = permit_source(t)
            return out

        return await _guard(run)
