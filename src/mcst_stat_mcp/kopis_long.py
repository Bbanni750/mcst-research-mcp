"""kopis_stats의 by=month·year. KOPIS는 한 번에 31일까지만 주므로 달마다 날짜별 값을 받아 더한다.

2026-12-30 확인: 2026년 9월의 날짜별 합계가 같은 기간 장르별 합계(판매액·판매수·상연횟수)와 같다.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from . import kobis, kopis
from .ext_tools import _labels, dotted, get_ext_client, kopis_source, numberize, parse_date, ymd

LONG_MONTHS = 24
ADDED = kopis.NUMERIC_FIELDS - {"prfcnt"}  # 공연건수는 여러 날 이어지는 공연을 날마다 다시 센 값이라 더하면 안 된다


def month_index(value: str | None, name: str, end: bool) -> int | None:
    """'2026', '2026-03', '2026-03-15' → 달의 차례(해*12+달-1). 해만 쓰면 그 처음이나 마지막 달(올해는 이번 달)"""
    s, last = re.sub(r"\D", "", str(value or "")), kobis.yesterday()
    if len(s) == 4 and 1900 < int(s) < 2100:
        return min(int(s) * 12 + 11, max(last.year * 12 + last.month - 1, int(s) * 12)) if end else int(s) * 12
    if len(s) == 6 and 1 <= int(s[4:]) <= 12:
        return int(s[:4]) * 12 + int(s[4:]) - 1
    d = parse_date(value, name)
    return d.year * 12 + d.month - 1 if d else None


async def long_stats(basis: str, by: str, start: str | None, end: str | None, conditions: dict[str, str | None]) -> dict[str, Any]:
    given = [n for n, v in conditions.items() if v and str(v).strip()]
    if given:  # 무시하고 전체 값을 주면 조건에 맞는 값으로 잘못 읽힌다
        raise ToolError(f"by='{by}'에서는 {', '.join(given)} 조건을 쓸 수 없습니다. 전체 공연의 합계만 나옵니다.")
    last = kobis.yesterday()
    now = last.year * 12 + last.month - 1
    n = month_index(end, "end_date", True)
    n = now if n is None else n
    first = month_index(start, "start_date", False)
    first = n - 11 if first is None else first
    if n > now:
        raise ToolError("아직 오지 않은 달은 볼 수 없습니다.")
    if first > n:
        raise ToolError("end_date가 start_date보다 앞입니다.")
    if n - first + 1 > LONG_MONTHS:
        raise ToolError(f"한 번에 {LONG_MONTHS}개월까지 볼 수 있습니다(지금 {n - first + 1}개월). 기간을 나눠 여러 번 조회하세요.")
    path, ststype = kopis.STATS_SERVICES[(basis, "day")]
    client = get_ext_client("kopis")
    groups: dict[str, dict[str, Any]] = {}
    for k in range(first, n + 1):
        y, m = k // 12, k % 12 + 1
        a, z = date(y, m, 1), min(date(y, m, calendar.monthrange(y, m)[1]), last)
        g = groups.setdefault(f"{a:%Y-%m}" if by == "month" else str(y), {"seen": set(), "sums": {}})
        for r in await client.stats(path, {"stdate": ymd(a), "eddate": ymd(z), "ststype": ststype}):
            d = re.sub(r"\D", "", str(r.get("prfdt") or ""))
            if len(d) != 8 or not ymd(a) <= d <= ymd(z) or d in g["seen"]:  # 합계 줄이 섞여 온다
                continue
            g["seen"].add(d)
            for f, v in numberize(r, kopis.NUMERIC_FIELDS).items():
                if f in ADDED and isinstance(v, (int, float)):
                    g["sums"][f] = g["sums"].get(f, 0) + v
    rows = []
    for key, g in groups.items():
        y = int(key[:4])
        whole = calendar.monthrange(y, int(key[5:]))[1] if by == "month" else 365 + calendar.isleap(y)
        rows.append({by: key, **g["sums"], "days": len(g["seen"]), "complete": len(g["seen"]) == whole})
    s_day, e_day = date(first // 12, first % 12 + 1, 1), min(date(n // 12, n % 12 + 1, calendar.monthrange(n // 12, n % 12 + 1)[1]), last)
    name = "공연" if basis == "performance" else "예매"
    out: dict[str, Any] = {
        "basis": "공연통계(상연일 기준)" if basis == "performance" else "예매통계(예매일 기준)", "by": by, "period": f"{dotted(s_day)}~{dotted(e_day)}", "rows": rows,
        "fields": {**_labels(rows, kopis.FIELD_LABELS), "days": "더한 날 수", "complete": "그 달이나 해의 모든 날을 더했는지"},
        "cautions": ["KOPIS의 날짜별 값을 더한 합계입니다. 판매 자료가 늦게 들어와 최근 두세 달의 값은 나중에 늘 수 있습니다."],
        "source": kopis_source(f"{name}통계({path}), 날짜별 값의 합계", s_day, e_day),
    }
    if s_day < date(2020, 1, 1):
        out["cautions"].append("판매 자료 전송이 의무가 된 것이 2019년 6월이라, 그 전의 값은 빠진 공연이 많아 이후와 견줄 수 없습니다.")
    if any(not r["complete"] for r in rows):
        out["note"] = "complete가 false인 줄은 일부 날만 더한 값이라 다른 달·해와 그대로 견주면 안 됩니다."
    return out
