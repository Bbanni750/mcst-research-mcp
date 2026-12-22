"""출입국관광통계(한국문화관광연구원, 공공데이터포털) 도구.

server.py가 register(mcp)로 등록한다. 키는 DATA_GO_KR_API_KEY(공공데이터포털 일반 인증키).
문화셈터의 외래관광객조사·국민여행조사(표본조사)와 달리 출입국 기록을 센 집계라 값이 다르다 → 출처에 밝힌다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import tourstat as ts
from .ext_tools import EXT_NOTICE, READ_ONLY, _clamp, _guard, _labels, get_ext_client
from .extbase import ExternalApiError, numberize

TOUR_CITATION = (
    "출처: 한국문화관광연구원 출입국관광통계서비스(공공데이터포털, https://www.data.go.kr/data/15158830/openapi.do)"
)
TOUR_LICENSE = "공공누리 제1유형(출처표시): 출처를 밝히면 자유롭게 이용할 수 있습니다."
TOUR_NOTE = (
    "출입국 기록을 센 집계입니다. 문화셈터의 외래관광객조사·국민여행조사(표본조사) 수치와는 정의가 달라 값이 다릅니다."
)
MAX_MONTHS = 24
BALANCE_LAST = "2020-12"


def tour_source(service: str, months: list[str]) -> dict[str, Any]:
    src: dict[str, Any] = {
        "provider": "한국문화관광연구원 출입국관광통계서비스(공공데이터포털)",
        "service": service,
        "link": ts.SITE_URL,
        "retrieved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "citation": TOUR_CITATION,
        "license_note": TOUR_LICENSE,
        "data_note": TOUR_NOTE,
        "notice": EXT_NOTICE,
    }
    if months:
        src["months"] = f"{months[0]}~{months[-1]}" if len(months) > 1 else months[0]
    return src


# ---- 입력값 정리 ----

def parse_month(value: str | None, name: str) -> tuple[int, int] | None:
    if value is None or not str(value).strip():
        return None
    s = "".join(ch for ch in str(value) if ch.isdigit())
    if len(s) != 6 or not (1 <= int(s[4:]) <= 12):
        raise ToolError(f"{name}는 년월(예: 2026-10 또는 202610)이어야 합니다.")
    return int(s[:4]), int(s[4:])


def _shift(ym: tuple[int, int], months: int) -> tuple[int, int]:
    n = ym[0] * 12 + (ym[1] - 1) + months
    return n // 12, n % 12 + 1


def ym_text(ym: tuple[int, int]) -> str:
    return f"{ym[0]:04d}-{ym[1]:02d}"


def ym_param(ym: tuple[int, int]) -> str:
    return f"{ym[0]:04d}{ym[1]:02d}"


def default_month() -> tuple[int, int]:
    """자료는 보통 한두 달 늦게 올라온다(2026-12-16에 2026-10까지). 기본은 두 달 전."""
    t = date.today()
    return _shift((t.year, t.month), -2)


def month_range(start: str | None, end: str | None, max_months: int = MAX_MONTHS) -> list[tuple[int, int]]:
    s, e = parse_month(start, "start_month"), parse_month(end, "end_month")
    if s and not e:
        e = s
    elif e and not s:
        s = e
    elif not s and not e:
        s = e = default_month()
    assert s is not None and e is not None
    if e < s:
        raise ToolError("end_month가 start_month보다 앞입니다.")
    count = (e[0] - s[0]) * 12 + (e[1] - s[1]) + 1
    if count > max_months:
        raise ToolError(f"한 번에 최대 {max_months}개월까지 조회합니다(지금 {count}개월). 기간을 나눠 주세요.")
    return [_shift(s, i) for i in range(count)]


def _resolve(value: str | None, table: dict[str, str], aliases: dict[str, str], what: str) -> str | None:
    if value is None or not str(value).strip():
        return None
    v = str(value).strip()
    if v.upper() in table:
        return v.upper()
    if v.isdigit() and v.zfill(2) in table:
        return v.zfill(2)
    key = "".join(v.split())
    if key in aliases:
        return aliases[key]
    exact = [c for c, n in table.items() if "".join(n.split()) == key]
    if exact:
        return exact[0]
    partial = [c for c, n in table.items() if key in "".join(n.split())]
    if len(partial) == 1:
        return partial[0]
    if partial:
        names = ", ".join(f"{c}={table[c]}" for c in partial[:10])
        raise ToolError(f"'{value}'에 맞는 {what}가 여러 개입니다: {names}. 하나를 골라 주세요.")
    sample = ", ".join(f"{c}={n}" for c, n in list(table.items())[:12])
    raise ToolError(f"'{value}' {what}를 찾지 못했습니다. 코드나 이름을 쓰세요(예: {sample} …).")


def resolve_country(value: str | None) -> str | None:
    if value and str(value).strip().isdigit() and len(str(value).strip()) == 3:
        return str(value).strip()
    return _resolve(value, ts.COUNTRIES, ts.COUNTRY_ALIASES, "국가")


AGE_ALIASES = {"10대": "20", "20대": "30", "30대": "40", "40대": "50", "50대": "60", "60대": "70", "70대": "80"}
SEX_ALIASES = {"남": "M", "남자": "M", "여": "F", "여자": "F"}


def _items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        r = numberize(r, ts.NUMERIC_FIELDS)
        for k in ("natKorNm", "port", "sex", "age", "traPurp", "ed"):
            if k in r:
                r[k] = ts.clean_name(r[k])
        out.append(r)
    return out


GROUP_FIELDS = {"sex": ("sexCd", "sex"), "age": ("ageCd", "age"), "purpose": ("traPurpCd", "traPurp"),
                "port": ("portCd", "port")}


async def _month_fetch(client: Any, op: str, params: dict[str, Any], failed: list[str], ym: tuple[int, int],
                       **kw: Any) -> dict[str, Any] | None:
    """여러 달을 차례로 부를 때 한 달의 연결 실패로 전체가 실패하지 않게 한다(서버가 느려 가끔 시간 초과)."""
    try:
        return await client.fetch_all(op, params, **kw)
    except ExternalApiError as e:
        if e.code not in ("NETWORK", "TIMEOUT") and not str(e.code).startswith("HTTP_5"):
            raise
        failed.append(ym_text(ym))
        return None


def _failed_note(out: dict[str, Any], failed: list[str]) -> None:
    if failed:
        out["failed_months"] = failed
        out["note"] = (out.get("note", "") + f" {', '.join(failed)}은(는) 서버 응답이 늦어 받지 못했습니다"
                       "(합계에서 빠짐). 잠시 후 다시 부르면 받은 달은 캐시로 바로 나옵니다.").strip()


def register(mcp: MCPServer) -> None:  # noqa: C901 - 도구 정의 모음

    @mcp.tool(annotations=READ_ONLY)
    async def tour_visitor_counts(
        direction: str = "inbound",
        start_month: str | None = None,
        end_month: str | None = None,
        country: str | None = None,
        top: int = 20,
    ) -> dict[str, Any]:
        """월별 방한 외래관광객 수(국적별) 또는 국민 해외관광객 수를 한국문화관광연구원 출입국관광통계에서 가져온다.

        - direction: inbound(방한 외래관광객, 기본) | outbound(국민 해외관광객, 국적 구분 없음)
        - start_month, end_month: 년월(예 '2026-01', '2026-10'). 최대 24개월. 비우면 두 달 전 한 달
          (자료는 1~2달 늦게 올라온다, 2005년 무렵부터 있음)
        - country: inbound일 때 국적 이름이나 코드(예 '중국', '일본', '112'). 비우면 모든 국적 합계와 상위 국적
        - top: country를 비웠을 때 보여 줄 상위 국적 수(기간 합계 기준, 최대 100)
        답할 때 source.citation을 밝히고, 문화셈터 표본조사 수치와 다른 자료임(source.data_note)을 구분한다.
        """

        async def run() -> dict[str, Any]:
            d = direction.strip().lower()
            if d not in ("inbound", "outbound"):
                raise ToolError("direction은 inbound(방한) 또는 outbound(국민 해외)입니다.")
            months = month_range(start_month, end_month)
            nat = resolve_country(country) if d == "inbound" else "100"
            client = get_ext_client("datagokr")
            monthly: list[dict[str, Any]] = []
            by_country: dict[str, int] = defaultdict(int)
            failed: list[str] = []
            for ym in months:
                params = {"YM": ym_param(ym), "ED_CD": "E" if d == "inbound" else "D", "NAT_CD": nat}
                data = await _month_fetch(client, "getEdrcntTourismStatsList", params, failed, ym)
                if data is None:
                    monthly.append({"month": ym_text(ym), "visitors": None, "failed": True})
                    continue
                rows = _items(data["items"])
                total = sum(r.get("num") or 0 for r in rows if isinstance(r.get("num"), int))
                monthly.append({"month": ym_text(ym), "visitors": total if rows else None})
                if d == "inbound" and not nat:
                    for r in rows:
                        if isinstance(r.get("num"), int):
                            by_country[r.get("natKorNm") or r.get("natCd")] += r["num"]
            out: dict[str, Any] = {
                "direction": "방한 외래관광객" if d == "inbound" else "국민 해외관광객",
                "country": ts.COUNTRIES.get(nat or "", None) if d == "inbound" else None,
                "monthly": monthly,
                "period_total": sum(m["visitors"] or 0 for m in monthly),
                "source": tour_source("출입국관광통계조회", [ym_text(m) for m in months]),
            }
            if d == "inbound" and not nat:
                ranked = sorted(by_country.items(), key=lambda kv: -kv[1])
                n = _clamp(top, 1, 100)
                out["top_countries"] = [
                    {"country": k, "visitors": v,
                     "share_percent": round(v * 100 / out["period_total"], 1) if out["period_total"] else None}
                    for k, v in ranked[:n]
                ]
            if country and d == "outbound":
                out["note"] = "국민 해외관광객은 국적(행선지) 구분이 없어 country를 쓰지 않았습니다."
            missing = [m["month"] for m in monthly if m["visitors"] is None and not m.get("failed")]
            if missing:
                out["missing_months"] = missing
                out["note"] = (out.get("note", "") + f" {', '.join(missing)} 자료가 없습니다(아직 공개 전이거나 범위 밖).").strip()
            _failed_note(out, failed)
            if not nat and d == "inbound":
                out["includes"] = "국적별 합계에는 교포(999)·미상(000) 등 응답에 있는 모든 줄이 들어 있습니다."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def tour_visitor_details(
        group_by: str,
        direction: str = "inbound",
        month: str | None = None,
        country: str | None = None,
        sex: str | None = None,
        age: str | None = None,
        purpose: str | None = None,
        port: str | None = None,
    ) -> dict[str, Any]:
        """한 달의 방한 외래관광객(국적별) 또는 국민 해외관광객을 성별·연령대·방문목적·입출국항별로 나눠 본다.

        - group_by: sex(성별) | age(연령대) | purpose(목적, inbound만) | port(입·출국항)
        - direction: inbound(방한, 기본 — country 필수) | outbound(국민 해외)
        - month: 년월(예 '2026-10'). 비우면 두 달 전
        - country: inbound일 때 국적 이름이나 코드(예 '일본'). 모든 국적을 한 번에 나누면 너무 커서 받지 않는다
        - sex: 남성|여성|승무원(M/F/C), age: '20대' 또는 코드(10=0-10세, 20=11-20세, 30=21-30세 …, 80=71세 이상)
        - purpose: 관광|상용|공용|유학연수|방문|취업|회의참석|이민|기타, port: '인천공항', '부산항' 또는 코드
        연령대 코드는 '20대'를 30(21-30세)으로 바꾸는 식이라 경계가 한 살씩 다르다(응답의 age 이름을 그대로 밝힌다).
        """

        async def run() -> dict[str, Any]:
            d = direction.strip().lower()
            g = group_by.strip().lower()
            if d not in ("inbound", "outbound"):
                raise ToolError("direction은 inbound(방한) 또는 outbound(국민 해외)입니다.")
            if g not in GROUP_FIELDS or (d == "outbound" and g == "purpose"):
                raise ToolError("group_by는 sex, age, port" + (", purpose" if d == "inbound" else "") + " 중 하나입니다.")
            (ym,) = month_range(month, None, max_months=1)
            params: dict[str, Any] = {
                "YM": ym_param(ym),
                "SEX_CD": _resolve(sex, ts.SEXES, SEX_ALIASES, "성별"),
                "AGE_CD": _resolve(age, ts.AGES, AGE_ALIASES, "연령대"),
                "PORT_CD": _resolve(port, ts.PORTS, {}, "입·출국항"),
            }
            if d == "inbound":
                nat = resolve_country(country)
                if not nat:
                    raise ToolError("방한 세부 통계는 country(국적)가 필요합니다(예 '일본'). "
                                    "국적별 인원은 tour_visitor_counts를 쓰세요.")
                params["NAT_CD"] = nat
                params["TRA_PURP_CD"] = _resolve(purpose, ts.PURPOSES, {}, "목적")
                op = "getForeignTuristStatsList"
            else:
                op = "getOvseaTuristStatsList"
            data = await get_ext_client("datagokr").fetch_all(op, params)
            rows = _items(data["items"])
            code_key, name_key = GROUP_FIELDS[g]
            sums: dict[tuple[str, str], int] = defaultdict(int)
            for r in rows:
                if isinstance(r.get("num"), int):
                    sums[(r.get(code_key) or "", r.get(name_key) or "")] += r["num"]
            total = sum(sums.values())
            groups = [
                {"code": c, "name": n, "visitors": v, "share_percent": round(v * 100 / total, 1) if total else None}
                for (c, n), v in sorted(sums.items(), key=lambda kv: -kv[1])
            ]
            out: dict[str, Any] = {
                "direction": "방한 외래관광객" if d == "inbound" else "국민 해외관광객",
                "month": ym_text(ym),
                "filters": {k: v for k, v in {
                    "country": ts.COUNTRIES.get(params.get("NAT_CD") or ""), "sex": params["SEX_CD"],
                    "age": params["AGE_CD"], "purpose": params.get("TRA_PURP_CD"), "port": params["PORT_CD"],
                }.items() if v},
                "group_by": g,
                "total": total,
                "groups": groups,
                "source": tour_source("방한외래관광객세부통계조회" if d == "inbound" else "국민해외관광객통계조회",
                                      [ym_text(ym)]),
            }
            if data["truncated"]:
                out["note"] = f"자료가 {data['total']}줄이라 앞 {len(rows)}줄만 합쳤습니다. 조건을 더 좁혀 주세요."
            if not rows:
                out["note"] = "조건에 맞는 자료가 없습니다(아직 공개 전인 달이거나 조합이 없음)."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def tour_avg_stay(month: str | None = None, country: str | None = None, top: int = 20) -> dict[str, Any]:
        """한 달의 방한 외래관광객 국적별 평균 체재일과 총 체재일수를 가져온다.

        - month: 년월(예 '2026-10'). 비우면 두 달 전
        - country: 국적 이름이나 코드. 비우면 총 체재일수가 많은 국적 순으로 top개
        - top: 최대 국적 수(기본 20, 최대 200)
        방문객이 적은 나라는 평균 체재일이 크게 튈 수 있으니 총 체재일수와 함께 본다.
        """

        async def run() -> dict[str, Any]:
            (ym,) = month_range(month, None, max_months=1)
            nat = resolve_country(country)
            data = await get_ext_client("datagokr").fetch_all(
                "getForeignTuristAvrgList", {"YM": ym_param(ym), "NAT_CD": nat}
            )
            rows = sorted(_items(data["items"]),
                          key=lambda r: -(r.get("sojTot") if isinstance(r.get("sojTot"), (int, float)) else 0))
            rows = rows[: _clamp(top, 1, 200)]
            out: dict[str, Any] = {
                "month": ym_text(ym),
                "rows": [{"country": r.get("natKorNm"), "country_code": r.get("natCd"),
                          "avg_stay_days": r.get("sojAvg"), "total_stay_days": r.get("sojTot")} for r in rows],
                "source": tour_source("방한외래관광객평균체재일조회", [ym_text(ym)]),
            }
            if not rows:
                out["note"] = "자료가 없습니다(아직 공개 전인 달일 수 있음)."
            return out

        return await _guard(run)

    @mcp.tool(annotations=READ_ONLY)
    async def tour_balance(start_month: str | None = None, end_month: str | None = None) -> dict[str, Any]:
        """월별 관광수지(관광수입·관광지출·수지, 1인당 평균 소비액)를 가져온다. **2004-01 ~ 2020-12 자료만 있다**(2026-12 확인).

        - start_month, end_month: 년월(예 '2019-01', '2019-12'). 최대 24개월. 비우면 2020-12
        단위는 응답에 없다. 크기로 보아 수입·지출·수지는 천 달러, 1인당 소비액은 달러로 보인다(단정하지 말고 밝힌다).
        """

        async def run() -> dict[str, Any]:
            months = month_range(start_month or (None if end_month else BALANCE_LAST), end_month)
            client = get_ext_client("datagokr")
            rows: list[dict[str, Any]] = []
            missing: list[str] = []
            failed: list[str] = []
            for ym in months:
                if ym > (2020, 12):
                    missing.append(ym_text(ym))
                    continue
                data = await _month_fetch(client, "getTourismBalcList", {"YM": ym_param(ym)}, failed, ym, max_pages=1)
                if data is None:
                    continue
                items = _items(data["items"])
                if items:
                    r = items[0]
                    rows.append({"month": ym_text(ym), **{k: r.get(k) for k in ("tr", "te", "tb", "trPerhead", "tePerhead")}})
                else:
                    missing.append(ym_text(ym))
            out: dict[str, Any] = {
                "rows": rows,
                "fields": _labels(rows, ts.FIELD_LABELS),
                "unit_note": "단위가 응답에 없습니다. 크기로 보아 수입·지출·수지는 천 달러, 1인당 소비액은 달러로 보입니다.",
                "source": tour_source("관광수지조회", [ym_text(m) for m in months]),
            }
            if missing:
                out["missing_months"] = missing
                out["note"] = f"이 API의 관광수지는 {BALANCE_LAST}까지만 있습니다. 자료 없는 달: {', '.join(missing[:12])}"
            _failed_note(out, failed)
            return out

        return await _guard(run)
