"""EIS 고용행정통계 Open API의 시·군·구 코드 목록을 만든다(운영자 PC에서 가끔 실행).

사용법 (프로젝트 폴더에서, Windows PowerShell):
  uv run --no-project --python 3.14 scripts\\build_emp_regions.py

하는 일: Open API 가이드(https://eis.work24.go.kr/eisps/opiv/selectOpivList.do)의 '지역코드 조회' 창이 쓰는
목록(selectAreaCodePpup.do?apiSecd=…&pageIndex=…)을 API(OPIA·OPIB·OPIC)마다 쪽을 넘기며 읽어
src/mcst_stat_mcp/data/emp_regions.json 에 저장한다. 통계 수치는 담지 않는다.
예절: 요청 사이 0.4초, 한 번 실행에 약 90번 요청. 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

SITE = "https://eis.work24.go.kr"
OUT = Path(__file__).resolve().parents[1] / "src" / "mcst_stat_mcp" / "data" / "emp_regions.json"
UA = "Mozilla/5.0 (compatible; mcst-stat-mcp code builder)"
APIS = ("OPIA", "OPIB", "OPIC")
ROW = re.compile(r"returnValue\('(\d{5})'\);\"\s*>\s*([^<]+?)\s*</a>", re.S)
TOTAL = re.compile(r'총\s*<span class="num">\s*([\d,]+)\s*</span>')


def page(api: str, n: int) -> str:
    query = urllib.parse.urlencode({"apiSecd": api, "pageIndex": n})
    req = urllib.request.Request(f"{SITE}/eisps/opiv/selectAreaCodePpup.do?{query}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    time.sleep(0.4)
    return body


def main() -> int:
    regions: dict[str, dict] = {}
    for api in APIS:
        first = page(api, 1)
        m = TOTAL.search(first)
        total = int(m.group(1).replace(",", "")) if m else 0
        pages = max(1, -(-total // 10))
        got = 0
        for n in range(1, pages + 1):
            body = first if n == 1 else page(api, n)
            for code, name in ROW.findall(body):
                name = " ".join(html.unescape(name).split())
                r = regions.setdefault(code, {"code": code, "name": name, "apis": []})
                if api not in r["apis"]:
                    r["apis"].append(api)
                got += 1
        print(f"  {api}: {got}/{total}개", file=sys.stderr)
        if got != total:
            print(f"  주의: {api} 목록 수가 맞지 않음", file=sys.stderr)
    out = {
        "source": f"{SITE}/eisps/opiv/selectOpivList.do (지역코드 조회)",
        "built": date.today().isoformat(),
        "count": len(regions),
        "regions": sorted(regions.values(), key=lambda r: r["code"]),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"저장: {OUT} ({len(regions)}개)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
