"""EIS 고용행정통계(고용노동부·한국고용정보원) 합계 도구: emp_job_seeking · emp_insured · emp_unemployment_benefit.

server.py가 register(mcp)로 등록한다. 인증키가 필요 없다.
API는 한 조합(시군구·월·성별·연령)도 잘게 나뉜 줄로 주므로, 이 도구들은 줄을 더한 **합계만** 돌려준다
(이용지침: 개인·사업체 식별 목적 연결 금지). 성별·연령을 비우면 모든 코드를 차례로 불러 더한다.
과도한 트래픽 금지 조건 때문에 한 번에 시군구 1곳, 호출 조합 MAX_CALLS개까지만 받는다.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import emp
from .ext_tools import READ_ONLY, _guard, _state, set_ext_client
from .tour_tools import month_range, ym_param, ym_text

MAX_CALLS = 40
EMP_NOTICE = "고용노동부·한국고용정보원과 무관한 비공식 도구입니다. 수치는 EIS 고용행정통계 Open API 응답 줄을 더한 값입니다."
SUM_NOTE = (
    "API가 잘게 나눠 준 줄을 이 서버가 더한 합계입니다. EIS 화면의 통계표 값과 집계 기준(중복 제거 등)이 다를 수 있고, "
    "행정DB 통계라 조회 시점에 따라 값이 바뀔 수 있습니다."
)


def get_emp_client() -> emp.EmpClient:
    client = _state.clients.get("eis")
    if client is None:
        client = emp.EmpClient()
        set_ext_client("eis", client)
    return client


def emp_source(api: emp.EmpApi, months: list[str]) -> dict[str, Any]:
    today = datetime.now()
    src: dict[str, Any] = {
        "provider": "EIS 고용행정통계(고용노동부·한국고용정보원)",
        "statistic": api.title,
        "api": api.code,
        "link": emp.GUIDE_URL,
        "retrieved_at": today.strftime("%Y-%m-%d %H:%M"),
        # 이용지침 형식1: EIS 고용행정통계(작성기관명, 통계표명), 참조일자
        "citation": f"출처: EIS 고용행정통계(고용노동부, {api.title} Open API), {today.year}.{today.month}.{today.day}.",
        "area_basis": api.area_basis,
        "data_note": SUM_NOTE,
        "license_note": "EIS 이용지침: 출처(EIS 고용행정통계, 작성기관명) 표시 필수, 통계를 임의로 바꾸거나 왜곡하지 않습니다.",
        "notice": EMP_NOTICE,
    }
    if months:
        src["months"] = f"{months[0]}~{months[-1]}" if len(months) > 1 else months[0]
    return src


# ---- 입력값 정리 ----

def resolve_region(value: str, api: emp.EmpApi) -> dict[str, Any]:
    if not (value or "").strip():
        raise ToolError("region(시·군·구)이 필요합니다(예 '종로구', '서울 중구', '수원시 장안구', 코드 '11110').")
    key = "".join(value.split())
    if key in emp.SIDO_SHORT or key in emp.SIDO_SHORT.values():
        raise ToolError(f"'{value}'는 시·도입니다. EIS Open API는 시·도 전체 합계를 주지 않아 시·군·구 하나만 받습니다"
                        "(예 '서울 종로구'). 시·도 전체는 EIS 화면(eis.work24.go.kr)의 통계표를 안내하세요.")
    hits = emp.find_regions(value, api.code)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ToolError(f"'{value}' 시·군·구를 찾지 못했습니다. 시·도 전체는 받을 수 없고 시·군·구 하나만 됩니다"
                        "(예 '종로구', '부산 해운대구', '11110').")
    names = ", ".join(f"{r['code']} {r['name']}" for r in hits[:12])
    raise ToolError(f"'{value}'에 맞는 시·군·구가 여러 곳입니다: {names}. 시·도를 붙이거나 코드로 골라 주세요.")


SEX_WORDS = {"남": "남자", "남자": "남자", "남성": "남자", "여": "여자", "여자": "여자", "여성": "여자",
             "무관": "기타", "해당없음": "기타", "기타": "기타"}


def resolve_sexes(value: str | list[str] | None, api: emp.EmpApi) -> list[str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return list(api.sexes)
    items = value if isinstance(value, list) else re.split(r"[,\s]+", str(value).strip())
    out: list[str] = []
    for it in (str(x).strip() for x in items if str(x).strip()):
        code = it.upper() if it.upper() in api.sexes else None
        if code is None:
            word = SEX_WORDS.get(it)
            for c, n in api.sexes.items():
                if word == n or (word == "기타" and n in ("무관", "해당없음")):
                    code = c
        if code is None:
            raise ToolError(f"sex '{it}'를 모릅니다. " + ", ".join(f"{c}={n}" for c, n in api.sexes.items()) + " 중에서 고르세요.")
        if code not in out:
            out.append(code)
    return out


def _band(label: str) -> tuple[int, int]:
    nums = [int(n) for n in re.findall(r"\d+", label)]
    if "이하" in label:
        return (0, nums[-1])
    if "이상" in label:
        return (nums[0], 200)
    if len(nums) >= 2:
        return (nums[0], nums[1])
    return (nums[0], nums[0]) if nums else (0, 200)


def resolve_ages(value: str | list[str] | None, api: emp.EmpApi) -> list[str]:
    """비우면 모든 코드. 코드('04'), '20대', '30~39세', '60세 이상', 쉼표로 여러 개."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return list(api.ages)
    items = value if isinstance(value, list) else [x for x in re.split(r"\s*,\s*", str(value).strip()) if x]
    bands = {c: _band(n) for c, n in api.ages.items()}
    out: list[str] = []
    for it in (str(x).strip() for x in items):
        if it.isdigit() and it.zfill(2) in api.ages:
            picked = [it.zfill(2)]
        else:
            m = re.fullmatch(r"(\d+)\s*대", it)
            if m:
                lo, hi = int(m.group(1)), int(m.group(1)) + 9
            else:
                lo, hi = _band(it.replace(" ", "")) if re.search(r"\d", it) else (-1, -1)
            picked = [c for c, (a, b) in bands.items() if a >= lo and b <= hi] if lo >= 0 else []
            if not picked and lo >= 0:  # 걸치는 구간(예 '19세 이하'가 0~19)도 받는다
                picked = [c for c, (a, b) in bands.items() if a <= hi and b >= lo]
        if not picked:
            raise ToolError(f"age '{it}'를 모릅니다. 코드나 '20대', '30~39세', '60세 이상'처럼 쓰세요. 코드: "
                            + ", ".join(f"{c}={n}" for c, n in api.ages.items()))
        out.extend(c for c in picked if c not in out)
    return out


# ---- 공통 실행 ----

def plan_combos(api: emp.EmpApi, sex: Any, age: Any) -> list[tuple[str, str, list[str]]]:
    """부를 (성별, 연령, 그 조합에서 읽을 항목) 목록.

    구인·구직의 구인인원은 성별·연령 무관 조합 하나에만 있다. 그래서 구직·취업은 남·여×연령으로,
    구인은 그 한 조합으로 부른다. 성별을 남·여로 정하거나 연령을 정하면 구인은 부르지 않는다(값은 null).
    """
    sexes, ages = resolve_sexes(sex, api), resolve_ages(age, api)
    if api.fixed_combo is None:
        return [(s, a, list(api.measures)) for s in sexes for a in ages]
    fixed_sex, fixed_age, _ = api.fixed_combo
    combos = [(s, a, api.person_measures) for s in sexes if s != fixed_sex for a in ages]
    age_given = bool(age.strip() if isinstance(age, str) else age)
    if fixed_sex in sexes and not age_given:
        combos.append((fixed_sex, fixed_age, list(api.fixed_measures)))
    if not combos:
        raise ToolError("구인인원은 연령으로 나뉘지 않습니다. 구인을 보려면 age를 비우고, "
                        "연령별 구직·취업을 보려면 sex를 비우거나 '남'·'여'로 정하세요.")
    return combos


async def run_sum(api_code: str, region: str, start_month: str | None, end_month: str | None,
                  sex: Any, age: Any, group_by: str) -> dict[str, Any]:
    api = emp.APIS[api_code]
    g = (group_by or "none").strip().lower()
    allowed = ["none", "month", "sex", "age", *api.group_fields]
    if g not in allowed:
        raise ToolError(f"group_by는 {', '.join(allowed)} 중 하나입니다.")
    area = resolve_region(region, api)
    months = month_range(start_month, end_month, max_months=12)
    combos = plan_combos(api, sex, age)
    sexes = list(dict.fromkeys(s for s, _, _ in combos))
    ages = list(dict.fromkeys(a for _, a, _ in combos))
    asked = [m for m in api.measures if any(m in ms for _, _, ms in combos)]  # 이번 조건으로 알 수 있는 항목
    calls = len(months) * len(combos)
    if calls > MAX_CALLS:
        raise ToolError(
            f"호출 조합이 {calls}개(월 {len(months)} × 성별·연령 조합 {len(combos)})라 너무 많습니다(최대 {MAX_CALLS}). "
            "EIS 이용지침의 과도한 트래픽 금지 때문에 한 번에 나눠 받습니다. 성별·연령을 비우면 한 달만, "
            "성별·연령을 정하면 여러 달을 받을 수 있습니다."
        )
    client = get_emp_client()
    # 이번 조건으로 알 수 없는 항목은 0이 아니라 None(없음)으로 둔다
    totals: dict[str, int | None] = {m: (0 if m in asked else None) for m in api.measures}
    buckets: dict[tuple[str, str], dict[str, int | None]] = {}
    misplaced = False
    incomplete: list[str] = []
    empty_months: set[str] = set(ym_text(m) for m in months)
    for ym in months:
        for s, a, measures in combos:
            data = await client.summed(api.code, area["code"], ym_param(ym), s, a)
            if data["total"]:
                empty_months.discard(ym_text(ym))
            if not data["complete"]:
                incomplete.append(f"{ym_text(ym)}/{api.sexes[s]}/{api.age_name(a)}")
            if any(v for m, v in data["sums"].items() if m not in measures):
                misplaced = True
            for m in measures:
                totals[m] += data["sums"][m]
            if g == "none":
                continue
            if g in api.group_fields:
                keys = [((x["code"], x["name"]), x) for x in data["groups"][g]]
            else:
                key = {"month": (ym_text(ym), ym_text(ym)), "sex": (s, api.sexes[s]), "age": (a, api.age_name(a))}[g]
                keys = [(key, data["sums"])]
            known = measures if g in ("sex", "age") else asked
            for k, vals in keys:
                b = buckets.setdefault(k, {m: (0 if m in known else None) for m in api.measures})
                for m in measures:
                    b[m] += vals[m]
    out: dict[str, Any] = {
        "statistic": api.title,
        "region": {"code": area["code"], "name": area["name"]},
        "months": [ym_text(m) for m in months],
        "sex": [api.sexes[s] for s in sexes],
        "age": [api.age_name(a) for a in ages] if len(ages) < len(api.ages) else "전체",
        "totals": totals,
        "measures": api.measures,
        "calls": calls,
        "source": emp_source(api, [ym_text(m) for m in months]),
    }
    if g != "none":
        rows = [{"code": c, "name": n, **v} for (c, n), v in buckets.items()]
        if g in api.group_fields:
            rows.sort(key=lambda r: -r[asked[0]])
        out["group_by"] = g
        out["groups"] = rows
    notes: list[str] = []
    if len(months) > 1 and "prtyIpnb" in api.measures and g != "month":
        notes.append("피보험자수는 월말 잔액 성격이라 여러 달을 더한 totals.prtyIpnb는 뜻이 없습니다. group_by='month'로 달마다 보세요.")
    if api.fixed_measures and not set(api.fixed_measures) <= set(asked):
        notes.append("구인인원은 일자리 수라 성별·연령으로 나뉘지 않아 null(해당 없음)입니다. 0명이라는 뜻이 아닙니다. "
                     "구인까지 보려면 sex와 age를 모두 비우고, 구인만 보려면 sex='무관'으로 부르세요.")
    elif api.fixed_measures and not set(api.person_measures) <= set(asked):
        notes.append("sex='무관'은 구인인원만 봅니다. 구직·취업은 null(해당 없음)이며 0건이라는 뜻이 아닙니다.")
    elif api.fixed_measures and g in ("sex", "age"):
        notes.append("구인인원은 성별·연령으로 나뉘지 않아 '무관' 줄에만 있고, 구직·취업은 '무관' 줄에 없습니다(null).")
    if misplaced:
        notes.append("구인 또는 구직·취업 값이 예상하지 않은 성별·연령 조합에도 있어 합계에서 빠졌습니다. "
                     "EIS 자료 구조가 바뀌었을 수 있으니 이 수치를 쓰기 전에 확인하세요.")
    if empty_months:
        notes.append(f"{', '.join(sorted(empty_months))} 자료가 없습니다(아직 공개 전일 수 있음: 대개 1~2달 늦음).")
    if incomplete:
        out["incomplete"] = incomplete
        notes.append("일부 조합은 줄이 너무 많아 다 받지 못했습니다(합계가 작게 나옴). 조건을 좁혀 주세요.")
    if notes:
        out["note"] = " ".join(notes)
    return out


COMMON_ARGS_DOC = """
        - region: 시·군·구 하나(예 '종로구', '서울 중구', '수원시 장안구', 코드 '11110'). 시·도 전체는 API가 주지 않는다
        - start_month, end_month: 기준년월(예 '2026-10'). 최대 12개월. 비우면 두 달 전 한 달
        - sex: 비우면 전체(남·여·무관/해당없음을 모두 더함). '남', '여' 또는 코드
        - age: 비우면 전체. 코드나 '20대', '30~39세', '60세 이상'(쉼표로 여러 개). 5세 단위 구간을 모은다
        성별·연령을 비우면 조합마다 따로 불러 더하므로 한 달만 받는다(호출 23~39번).
        EIS는 IP당 조회 횟수 한도가 있다(미공개, 약 100번 남짓에서 막힌 적 있음). 질문에 성별·연령이 있으면 꼭 넣어 호출을 줄인다.
        결과는 합계뿐이다. 답할 때 source.citation(EIS 고용행정통계, 고용노동부, 참조일자)을 밝힌다."""


def register(mcp: MCPServer) -> None:

    async def emp_job_seeking(
        region: str,
        start_month: str | None = None,
        end_month: str | None = None,
        sex: str | None = None,
        age: str | None = None,
        group_by: str = "none",
    ) -> dict[str, Any]:
        return await _guard(lambda: run_sum("OPIA", region, start_month, end_month, sex, age, group_by))

    emp_job_seeking.__doc__ = (
        "시·군·구의 월별 구인·구직 실적(신규구인인원·유효구인인원·신규구직건수·취업건수) 합계를 EIS 고용행정통계(고용24 워크넷 "
        "기준)에서 가져온다. 인증키 필요 없음.\n"
        "        - group_by: none | month | sex | age | occupation(직종 대분류) | industry(업종 대분류)\n"
        "        - 구인인원은 성별·연령으로 나뉘지 않는다. sex·age를 모두 비우면 구인·구직·취업을 함께 받고(한 달 23번 호출), "
        "sex='무관'이면 구인만(한 달 1번 호출) 받는다. 남·여나 연령을 정하면 구인은 null(0이 아니라 해당 없음)" + COMMON_ARGS_DOC
    )
    mcp.tool(annotations=READ_ONLY)(emp_job_seeking)

    async def emp_insured(
        region: str,
        start_month: str | None = None,
        end_month: str | None = None,
        sex: str | None = None,
        age: str | None = None,
        group_by: str = "none",
    ) -> dict[str, Any]:
        return await _guard(lambda: run_sum("OPIB", region, start_month, end_month, sex, age, group_by))

    emp_insured.__doc__ = (
        "시·군·구(사업장 소재지 기준)의 월별 고용보험 순수 피보험자수·취득자수·상실자수 합계를 EIS 고용행정통계에서 가져온다. "
        "인증키 필요 없음.\n"
        "        - group_by: none | month | sex | age. 피보험자수는 월 단위 값이라 여러 달은 group_by='month'로 본다"
        + COMMON_ARGS_DOC
    )
    mcp.tool(annotations=READ_ONLY)(emp_insured)

    async def emp_unemployment_benefit(
        region: str,
        start_month: str | None = None,
        end_month: str | None = None,
        sex: str | None = None,
        age: str | None = None,
        group_by: str = "none",
    ) -> dict[str, Any]:
        return await _guard(lambda: run_sum("OPIC", region, start_month, end_month, sex, age, group_by))

    emp_unemployment_benefit.__doc__ = (
        "시·군·구(수급자 거주지 기준)의 월별 실업급여 수급자격신청자수·지급자수·지급건수·지급액 합계를 EIS 고용행정통계에서 가져온다. "
        "인증키 필요 없음. 지급액 단위는 응답에 없으나 원으로 보인다(단정하지 않는다).\n"
        "        - group_by: none | month | sex | age" + COMMON_ARGS_DOC
    )
    mcp.tool(annotations=READ_ONLY)(emp_unemployment_benefit)
