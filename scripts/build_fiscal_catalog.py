"""열린재정(재정정보공개시스템) Open API 명세 목록을 만든다(운영자 PC에서 가끔 실행).

사용법 (프로젝트 폴더에서, Windows PowerShell):
  uv run --no-project --python 3.14 scripts\\build_fiscal_catalog.py
  ... --limit 5      앞 5개만(시험용)

하는 일
1. 열린재정 'Open API 목록' 화면(https://www.openfiscaldata.go.kr/op/ko/ds/UOPKODSA06)이 쓰는 목록 요청으로
   데이터셋 ID(odtId)를 모두 모은다(2026-12-18 기준 198개).
2. 데이터셋마다 상세 화면의 'OPEN API' 탭이 쓰는 요청으로 요청주소·검색 요청인자·출력값·일별 요청제한을 읽는다.
3. src/mcst_stat_mcp/data/fiscal_catalog.json 에 저장한다. 서버의 fiscal_* 도구가 이 파일로 데이터셋을 찾고
   요청인자를 맞춘다. 재정 수치(데이터)는 담지 않고 명세(메타데이터)만 담는다.

예절: 요청 사이 0.4초 간격, 한 번 실행에 약 400번 요청. 인증키를 쓰지 않는다.
표준 라이브러리만 쓴다(Python 3.10 이상).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

SITE = "https://www.openfiscaldata.go.kr"
OUT = Path(__file__).resolve().parents[1] / "src" / "mcst_stat_mcp" / "data" / "fiscal_catalog.json"
UA = "Mozilla/5.0 (compatible; mcst-stat-mcp catalog builder)"
INTERVAL = 0.4
ROWS = 10  # 목록 화면 한 쪽 크기(서버가 rowPerPage를 그대로 받지만 화면과 같게 둔다)


def _post(path: str, data: bytes, content_type: str) -> object:
    req = urllib.request.Request(
        SITE + path, data=data, method="POST",
        headers={"User-Agent": UA, "Content-Type": content_type, "Accept": "application/json",
                 "Referer": SITE + "/op/ko/ds/UOPKODSA06"},
    )
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8")
            time.sleep(INTERVAL)
            return json.loads(body)
        except (OSError, json.JSONDecodeError) as e:
            if attempt == 2:
                raise RuntimeError(f"{path} 요청 실패: {type(e).__name__}") from None
            time.sleep(2)
    raise AssertionError


def post_form(path: str, fields: dict[str, object]) -> object:
    return _post(path, urllib.parse.urlencode(fields).encode(), "application/x-www-form-urlencoded; charset=UTF-8")


def post_json(path: str, payload: dict[str, object]) -> object:
    return _post(path, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=UTF-8")


def list_datasets() -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    page = 1
    while True:
        rows = post_form("/op/ko/ds/selectOpenApiList.do", {
            "searchDiv": "odtNm", "searchText": "", "ofdSysDivCd": "K",
            "pageIndex": page, "page": page, "rowPerPage": ROWS,
        })
        if not isinstance(rows, list) or not rows:
            break
        new = [r for r in rows if r.get("odtId") and r["odtId"] not in seen]
        if not new:
            break
        for r in new:
            seen.add(r["odtId"])
            out.append(r)
        print(f"  목록 {page}쪽: 누적 {len(out)}개", file=sys.stderr)
        if len(rows) < ROWS:
            break
        page += 1
        if page > 100:  # 안전장치
            break
    return out


def _required(req_type: str) -> bool:
    return "필수" in (req_type or "")


def describe(odt_id: str) -> dict | None:
    info = post_json("/op/ko/sd/dtsStats/selectSrvDtlInfoList.do", {"opKoSdDtsStatsDVO": {"odtId": odt_id}})
    assert isinstance(info, dict)
    detail = info.get("selectSrvDtlInfo") or {}
    services = info.get("selectSrvInfoList") or []
    api = next((s for s in services if s.get("rlsSvTyCd") == "A"), None)
    if api is None:
        return None
    spec = post_json("/op/ko/sd/dtsStatsAcol/selectAcolViewList.do", {
        "odtId": odt_id, "rlsSvTyCd": "A", "odtSvSeq": api.get("odtSvSeq"),
        "odtNm": detail.get("possDtaNm") or "", "paramVO": {"odtNm": detail.get("possDtaNm") or ""},
    })
    assert isinstance(spec, dict)
    res = spec.get("selectApiRes") or {}
    url = (res.get("dmndUrl") or "").strip()
    service = url.rstrip("/").rsplit("/", 1)[-1] if url else ""
    if not service:
        return None
    limit = str(res.get("apiDdDdSvLmCnt") or "").strip()
    params = [
        {"name": p.get("dsColId"), "required": _required(p.get("reqType")), "type": (p.get("reqType") or "").strip(),
         "description": (p.get("colEpl") or "").strip()}
        for p in spec.get("selectApiReqVarList") or [] if p.get("dsColId")
    ]
    fields = [
        {"id": f.get("dsColId") or f.get("colId"), "name": (f.get("dpColHgNm") or "").strip(),
         "description": (f.get("colEpl") or "").strip()}
        for f in spec.get("selectApiOutputValList") or []
    ]
    fields = [f for f in fields if f["id"]]
    example: dict[str, str] = {}
    for u in spec.get("selectApiSampleUrlList") or []:
        query = urllib.parse.urlsplit(u.get("uriFull") or u.get("uriParam") or "").query
        for k, v in urllib.parse.parse_qsl(query):
            if k not in ("Key", "Type", "pIndex", "pSize"):
                example.setdefault(k, v)
    return {
        "service": service,
        "name": (detail.get("odtNm") or "").strip(),
        "description": (detail.get("odtEpl") or "").strip(),
        "category": (detail.get("allDtaClsNm") or "").strip(),
        "group": (detail.get("possDtaNm") or "").strip(),
        "org": (detail.get("ofdMngOgNm") or "").strip(),
        "source_doc": (detail.get("ognSysNm") or "").strip(),
        "license": (detail.get("odtAvdvCndNm") or "").strip(),
        "daily_limit": None if limit in ("", "0") else (int(limit) if limit.isdigit() else limit),
        "url": url,
        "page": f"{SITE}/op/ko/sd/UOPKOSDA01?odtId={odt_id}",
        "odt_id": odt_id,
        "params": params,
        "fields": fields,
        "example": example,
    }


API_ONLY_PREFIX = "(OPEN API)"


def tidy(d: dict) -> dict:
    """화면에 분류가 없는 'Open API 전용' 데이터셋(세출·세입 예산편성 상세 등)에 분류를 채우고, 예시 값의 인자 이름 대소문자를 명세에 맞춘다."""
    name = d.get("name") or ""
    if name.startswith(API_ONLY_PREFIX):
        d["name"] = name[len(API_ONLY_PREFIX):].strip()
        d["api_only"] = True
    if not d.get("category"):
        d["category"] = "중앙정부>예산편성 상세(Open API 전용)>" + (d.get("group") or "기타")
    names = {p["name"].upper(): p["name"] for p in d.get("params") or []}
    d["example"] = {names.get(k.upper(), k): v for k, v in (d.get("example") or {}).items()}
    return d


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, default=0, help="앞 N개만(시험용)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--tidy-only", action="store_true", help="다시 모으지 않고 저장된 목록에 정리 규칙만 다시 적용")
    args = ap.parse_args(argv)

    if args.tidy_only:
        catalog = json.loads(args.out.read_text(encoding="utf-8"))
        catalog["datasets"] = [tidy(d) for d in catalog["datasets"]]
        args.out.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"정리만 다시 적용: {args.out}", file=sys.stderr)
        return 0

    print("열린재정 Open API 목록을 읽는 중…", file=sys.stderr)
    rows = list_datasets()
    if args.limit:
        rows = rows[: args.limit]
    datasets: list[dict] = []
    skipped: list[str] = []
    for i, r in enumerate(rows, 1):
        name = r.get("odtNm") or r["odtId"]
        try:
            d = describe(r["odtId"])
        except RuntimeError as e:
            print(f"  [{i}/{len(rows)}] {name}: 건너뜀({e})", file=sys.stderr)
            skipped.append(name)
            continue
        if d is None:
            print(f"  [{i}/{len(rows)}] {name}: Open API 없음, 건너뜀", file=sys.stderr)
            skipped.append(name)
            continue
        datasets.append(tidy(d))
        print(f"  [{i}/{len(rows)}] {d['service']} {d['name']} (인자 {len(d['params'])}, 출력 {len(d['fields'])})",
              file=sys.stderr)

    services = [d["service"] for d in datasets]
    dupes = sorted({s for s in services if services.count(s) > 1})
    catalog = {
        "source": f"{SITE}/op/ko/ds/UOPKODSA06",
        "built": date.today().isoformat(),
        "count": len(datasets),
        "note": "열린재정 Open API 명세(메타데이터)만 담는다. 재정 수치는 담지 않는다. scripts/build_fiscal_catalog.py로 다시 만든다.",
        "datasets": datasets,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"저장: {args.out} ({len(datasets)}개, 건너뜀 {len(skipped)}개)", file=sys.stderr)
    if dupes:
        print(f"주의: 서비스 ID가 겹침 {dupes}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
