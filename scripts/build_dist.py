"""배포 폴더(설치 파일 + 데이터 파일 + 사용안내)를 만든다. 운영자용.

  python scripts/build_dist.py                배포 폴더 전체
  python scripts/build_dist.py --only app     설치 파일과 사용안내만 (프로그램만 고쳤을 때)
  python scripts/build_dist.py --only data    데이터 파일만 (데이터만 늘었을 때)

설치 파일에는 아래 PACK에 적은 파일만 들어간다(.env·개인 메모·데이터가 섞이지 않게 '넣을 것'만 적는 방식).
데이터 파일은 PC의 로컬 DB를 읽기만 해서 복사하고 '배포용' 표시를 붙인다(받은 사람이 적재로 지우지 못함).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

APP_FILE = "문화체육관광_연구자용_MCP_설치.mcpb"
DATA_FILE = "문화셈터_원천데이터.duckdb"
GUIDE_FILE = "사용안내.html"
PACK = ("manifest.json", "pyproject.toml", "uv.lock", ".python-version", "README.md", "LICENSE")
PACK_SRC = (".py", ".json")
SECRET_NAMES = ("MCST_API_KEY", "KOPIS_API_KEY", "KOBIS_API_KEY", "DATA_GO_KR_API_KEY", "OPENFISCAL_API_KEY", "ASSEMBLY_API_KEY", "LOFIN365_API_KEY", "ECOS_API_KEY", "CLIK_API_KEY")


def _secrets() -> list[bytes]:
    from mcst_stat_mcp.config import _env_value

    return [v.encode() for v in (_env_value(n) for n in SECRET_NAMES) if len(v) >= 8]


def build_app(out: Path) -> None:
    files = [ROOT / n for n in PACK]
    files += sorted(p for p in (ROOT / "src").rglob("*") if p.is_file() and p.suffix in PACK_SRC and "__pycache__" not in p.parts)
    secrets = _secrets()
    tmp = out / (APP_FILE + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            data = p.read_bytes()
            if any(s in data for s in secrets):
                raise SystemExit(f"중단: {p.relative_to(ROOT)}에 인증키가 들어 있습니다.")
            z.writestr(p.relative_to(ROOT).as_posix(), data)
    os.replace(tmp, out / APP_FILE)
    print(f"설치 파일: 파일 {len(files)}개, {(out / APP_FILE).stat().st_size / 1024:.0f} KB")


def build_data(out: Path) -> None:
    import duckdb

    from mcst_stat_mcp.config import load_local_settings

    source = load_local_settings().db_path
    version = dt.date.today().isoformat()
    if source.with_name(source.name + ".wal").exists():
        raise SystemExit("중단: 로컬 DB에 쓰는 중입니다. 적재가 끝난 뒤 다시 실행하세요.")
    with tempfile.TemporaryDirectory() as d:  # Drive 폴더에서 바로 쓰면 동기화와 부딪칠 수 있어 PC 임시 폴더에서 만든다
        tmp = Path(d) / "data.duckdb"
        hold = duckdb.connect(str(source), read_only=True)  # 복사하는 동안 다른 프로그램이 쓰지 못하게 잡아 둔다
        want = hold.execute("SELECT count(*), sum(row_count) FROM _datasets").fetchone()
        shutil.copyfile(source, tmp)
        hold.close()
        con = duckdb.connect(str(tmp))
        con.execute("CREATE TABLE IF NOT EXISTS _meta (key VARCHAR PRIMARY KEY, value VARCHAR)")
        con.execute("DELETE FROM _meta")
        con.executemany("INSERT INTO _meta VALUES (?, ?)", [("kind", "shared"), ("data_version", version)])
        con.execute("CHECKPOINT")
        con.close()
        con = duckdb.connect(str(tmp), read_only=True)
        rows = con.execute("SELECT table_name, row_count FROM _datasets").fetchall()
        real = sum(con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t, _ in rows)
        con.close()
        n = len(rows)
        if (n, real) != (want[0], want[1]):
            raise SystemExit(f"중단: 복사한 행 수가 다릅니다({n}개 {real}행 / {want}).")
        part = out / (DATA_FILE + ".tmp")
        shutil.copyfile(tmp, part)
        os.replace(part, out / DATA_FILE)
    print(f"데이터 파일: 데이터셋 {n}개, {(out / DATA_FILE).stat().st_size / 1024 / 1024:.0f} MB, {version} 판")


def build_guide(out: Path) -> None:
    import duckdb

    con = duckdb.connect(str(out / DATA_FILE), read_only=True)
    count = con.execute("SELECT count(*) FROM _datasets").fetchone()[0]
    version = con.execute("SELECT value FROM _meta WHERE key = 'data_version'").fetchone()[0]
    surveys = [r[0] for r in con.execute("SELECT DISTINCT survey FROM _datasets ORDER BY 1").fetchall()]
    con.close()
    values = {
        "APP_FILE": APP_FILE, "DATA_FILE": DATA_FILE, "COUNT": str(count), "VERSION": version,
        "APP_VERSION": json.loads((ROOT / "manifest.json").read_text(encoding="utf8"))["version"],
        "SIZE": f"{(out / DATA_FILE).stat().st_size / 1024 / 1024:.0f}MB",
        "SURVEYS": ", ".join(surveys), "SURVEY_COUNT": str(len(surveys)),
    }
    text = (ROOT / "docs" / "사용안내_틀.html").read_text(encoding="utf8")
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    if "{{" in text:
        raise SystemExit("중단: 사용안내에 채우지 못한 칸이 있습니다.")
    (out / GUIDE_FILE).write_text(text, encoding="utf8")
    print("사용안내: 만듦")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT.parent / "mcst-stat-배포")
    ap.add_argument("--only", choices=["app", "data"])
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.only != "data":
        build_app(a.out)
    if a.only != "app":
        build_data(a.out)
    build_guide(a.out)
    print(f"배포 폴더: {a.out}")


if __name__ == "__main__":
    main()
