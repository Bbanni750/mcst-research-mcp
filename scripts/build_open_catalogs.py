"""한국은행·열린국회정보·문화셈터의 자료 이름 목록을 만든다(운영자 PC에서 가끔 실행). 수치는 담지 않는다.

사용법: .venv의 python으로 scripts/build_open_catalogs.py [ecos] [assembly] [mcst]   (비우면 셋 다)
- ecos: StatisticTableList로 조회할 수 있는 통계표를 모은다 → data/ecos_catalog.json
- assembly: 'OPEN API 전체 현황'(OPENSRVAPI)으로 목록을 받고, 거기 적힌 명세서 파일에서 요청인자와 출력값을 읽는다 → data/assembly_catalog.json
- mcst: 통계마다 분류를 끝까지 내려가며 통계표 이름을 모은다(응답은 7일 동안 저장해 둔 것을 쓴다) → data/mcst_tables.json
인증키는 .env에서 읽어 요청에만 쓰고, 파일과 화면에 남기지 않는다.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

import httpx2
from openpyxl import load_workbook

from mcst_stat_mcp.client import McstClient
from mcst_stat_mcp.config import load_settings
from mcst_stat_mcp.ext_tools import get_ext_client
from mcst_stat_mcp.search import collect_tables
from mcst_stat_mcp.tree import TreeIndex

DATA = Path(__file__).resolve().parents[1] / "src" / "mcst_stat_mcp" / "data"
UA = {"User-Agent": "Mozilla/5.0 (compatible; mcst-stat-mcp catalog builder)"}
SITE = "https://open.assembly.go.kr/"


def clean(v: Any) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(v if v is not None else ""))).strip()
    return re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "(메일 주소)", text)  # 명세 예시에 남의 메일 주소가 들어 있다


def save(name: str, body: dict[str, Any], rows: str) -> None:
    """목록 한 줄에 자료 하나: 다시 만들었을 때 바뀐 곳을 알아보기 쉽게"""
    head = json.dumps({"built": date.today().isoformat(), **{k: v for k, v in body.items() if k != rows}}, ensure_ascii=False)[:-1]
    lines = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in body[rows])
    (DATA / name).write_text(f'{head}, "{rows}": [\n{lines}\n]}}', "utf-8")
    print(name, len(body[rows]), "개", flush=True)


async def ecos() -> None:
    client, rows = get_ext_client("ecos"), []
    while True:
        a = len(rows) + 1
        d = json.loads((await client._fetch(f"StatisticTableList/{{key}}/json/kr/{a}/{a + 999}", {}, "통계표 목록")).text)["StatisticTableList"]
        rows += d["row"]
        if len(rows) >= int(d["list_total_count"]) or not d["row"]:
            break
    by = {r["STAT_CODE"]: r for r in rows}

    def name(r: dict[str, Any]) -> str:
        return re.sub(r"^[\d.]+\s+", "", clean(r["STAT_NAME"]))

    def path(r: dict[str, Any]) -> str:
        out = []
        while (r := by.get(r["P_STAT_CODE"])) and len(out) < 12:
            out.append(name(r))
        return " > ".join(reversed(out))

    save("ecos_catalog.json", {"tables": [{"id": r["STAT_CODE"], "name": name(r), "path": path(r), "cycle": r["CYCLE"] or "", "org": re.sub(r"\s*\((?:☎[^()]*|[\d\s-]{3,})\)", "", clean(r["ORG_NAME"]))} for r in rows if r["SRCH_YN"] == "Y"]}, "tables")


def read_spec(content: bytes) -> dict[str, Any]:
    rows = [[clean(c) for c in r] for r in load_workbook(io.BytesIO(content)).worksheets[0].iter_rows(values_only=True)]
    out: dict[str, Any] = {"service": "", "params": [], "fields": {}}
    part = ""
    for r in rows:
        c = [x for x in r if x]
        if not c:
            continue
        if c[0].startswith("•"):
            part = c[0].strip("• ")
        elif part == "요청주소" and (m := re.search(r"/portal/openapi/(\w+)", c[0])):
            out["service"] = m[1]
        elif part == "요청인자" and c[0] != "변수명" and len(c) >= 2 and re.fullmatch(r"\w+", c[0]):
            out["params"].append({"name": c[0], "required": "필수" in c[1], "label": c[2] if len(c) > 2 else "", "example": (c[3] if len(c) > 3 else "")[:120]})
        elif part == "출력값" and c[0] != "No" and len(c) >= 2:
            out["fields"][c[1]] = c[2] if len(c) > 2 else c[1]
    return out


async def assembly() -> None:
    client = get_ext_client("assembly")
    got = await client.fetch("OPENSRVAPI", {}, 1, 1000)
    rows, gate, bad = got["rows"], asyncio.Semaphore(4), []
    assert len(rows) == got["total"]
    async with httpx2.AsyncClient(timeout=40, headers=UA) as http:

        async def one(r: dict[str, Any]) -> dict[str, Any] | None:
            url, spec = str(r["DDC_URL"] or ""), None
            if url.startswith(SITE):
                for _ in range(3):
                    async with gate:
                        try:
                            res = await http.get(url)
                            if res.status_code == 200 and res.content[:2] == b"PK":
                                spec = read_spec(res.content)
                                break
                        except httpx2.HTTPError:
                            pass
                        await asyncio.sleep(1)
            if not spec or not spec["service"]:
                bad.append(clean(r["INF_NM"]))
                return None
            return {"id": spec["service"], "name": clean(r["INF_NM"]), "category": clean(r["CATE_NM"]).replace(">", " > "), "org": clean(r["ORG_NM"]), "desc": clean(r["INF_EXP"])[:300],
                    "page": str(r["INF_ID"]), "license": clean(r["CCL_NM"]), "update": clean(r["LOAD_NM"]), "params": spec["params"], "fields": spec["fields"]}

        out = [d for d in await asyncio.gather(*(one(r) for r in rows)) if d]
    save("assembly_catalog.json", {"listed": len(rows), "datasets": sorted(out, key=lambda d: (d["category"], d["name"]))}, "datasets")
    print("명세를 읽지 못한 것", len(bad), bad)


async def mcst() -> None:
    paths: dict[str, int] = {}
    tables: dict[str, list[Any]] = {}
    async with McstClient(load_settings()) as client:
        for f in await client.get_categories():
            for s in await client.get_classifications(f["statsClsfNo"]):
                tree = TreeIndex()
                tree.add(s["statsClsfNo"], s["statsClsfNm"], None, "분류")
                r = await collect_tables(client, tree, s["statsClsfNo"], include_old=True, max_calls=3000)
                assert r.complete
                for i, n, p in r.tables:
                    tables.setdefault(i, [int(i.removeprefix("STBL-")), clean(n), paths.setdefault(f"{f['statsClsfNm']} > {tree.path_text(p)}", len(paths))])
    save("mcst_tables.json", {"paths": list(paths), "tables": list(tables.values())}, "tables")


async def main() -> None:
    jobs = {"ecos": ecos, "assembly": assembly, "mcst": mcst}
    await asyncio.gather(*(jobs[n]() for n in (sys.argv[1:] or jobs)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
