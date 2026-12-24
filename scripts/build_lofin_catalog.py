"""지방재정365 Open API 명세 목록을 만든다(운영자 PC에서 가끔 실행). 인증키를 쓰지 않고, 재정 수치는 담지 않는다.

사용법: uv run --no-project --python 3.14 scripts\\build_lofin_catalog.py
1. '재정 데이터셋' 화면(https://www.lofin365.go.kr/portal/LF5100000.do)의 목록 요청으로 데이터셋을 모두 모은다(2026-12-24 기준 146종).
2. OpenAPI가 있는 데이터셋마다 'OpenAPI' 화면에서 요청주소·검색 요청인자·출력값을 읽는다.
3. src/mcst_stat_mcp/data/lofin_catalog.json에 저장한다.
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

SITE = "https://www.lofin365.go.kr"
OUT = Path(__file__).resolve().parents[1] / "src" / "mcst_stat_mcp" / "data" / "lofin_catalog.json"


def post(path: str, fields: dict[str, object]) -> str:
    req = urllib.request.Request(SITE + path, data=urllib.parse.urlencode(fields).encode(), headers={
        "User-Agent": "Mozilla/5.0 (compatible; mcst-stat-mcp catalog builder)", "Referer": SITE + "/portal/LF5100000.do", "X-Requested-With": "XMLHttpRequest"})
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2)
    raise AssertionError


def text(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def table_after(page: str, title: str) -> list[list[str]]:
    """caption이나 제목이 title인 표의 줄들"""
    for m in re.finditer(r"(?s)<table.*?</table>", page):
        cap = text((re.search(r"(?s)<caption.*?</caption>", m[0]) or [""])[0])
        if title in cap:
            return [[text(c) for c in re.findall(r"(?s)<t[dh][^>]*>(.*?)</t[dh]>", tr)] for tr in re.findall(r"(?s)<tr.*?</tr>", m[0])]
    return []


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    rows = json.loads(post("/lf/pfinDtaOpen/dtst/dtstSvi/retvLstDtstExcelDown.do", {"curPage": 1, "pageSize": 500}))["resultList"]
    out, skipped = [], []
    for r in rows:
        page = post("/lf/pfinDtaOpen/dtst/dtstSvi/retvDtstDtsApi.do", {"pdtaId": r["pdtaId"]})
        time.sleep(0.25)
        m = re.search(r"/lf/hub/(\w+)", page)
        if not m:
            skipped.append(r.get("pdtaNm"))
            continue
        args = [{"name": a[0], "type": re.sub(r"\s*\(.*", "", a[1]), "required": "필수" in a[1], "label": a[2]} for a in table_after(page, "검색 요청인자") if len(a) >= 3 and a[0] != "항목명"]
        cols = {a[1]: a[2] for a in table_after(page, "출력값") if len(a) >= 3 and a[1] != "항목 ID"}
        out.append({"id": m[1], "name": text(r["pdtaNm"]), "category": text(r.get("allMenuAtcClsNm", "")), "desc": text(r.get("pdtaExpln") or r.get("titleContent", ""))[:400], "tags": text(r.get("tag", "")),
                    "from": r.get("pdtaBgngInfoCntt"), "to": r.get("pdtaEndInfoCntt"), "page": r["pdtaId"], "args": args, "columns": cols})
        if len(out) % 30 == 0:
            print(len(out), "종…", flush=True)
    OUT.write_text(json.dumps({"built": date.today().isoformat(), "site": SITE, "datasets": out}, ensure_ascii=False, indent=0), "utf-8")
    print("저장", len(out), "종, OpenAPI 없음", len(skipped), skipped[:8], "인자 없음", [d["name"] for d in out if not d["args"]][:8], "출력값 없음", [d["name"] for d in out if not d["columns"]][:8])
    return 0


if __name__ == "__main__":
    sys.exit(main())
