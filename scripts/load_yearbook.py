"""내려받은 『문예연감』 편람(엑셀)을 이 PC의 DB로 만든다. 사용법: python scripts/load_yearbook.py [문예연감 폴더]"""

from __future__ import annotations

import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb

from mcst_stat_mcp import yearbook as yb


def job(a: tuple[Path, int]) -> tuple[str, int, list[tuple], str]:
    try:
        return a[0].name, a[1], yb.parse(*a), ""
    except Exception as e:  # 한 파일이 잘못돼도 어느 파일인지 알려 준다
        return a[0].name, a[1], [], f"{type(e).__name__}: {str(e)[:160]}"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "mcst-data" / "문예연감"
    F, t = yb.files(root), time.time()
    if not F:
        sys.exit(f"편람 엑셀을 찾지 못했습니다: {root}")
    rows, bad = [], []
    with ProcessPoolExecutor(min(6, os.cpu_count() or 2)) as ex:
        for name, year, got, err in ex.map(job, F):
            rows += got
            if err or not got:
                bad.append((name, year, err or "읽은 줄이 없음"))
    if bad:
        print("읽지 못한 파일:", *bad, sep="\n  ")
        return 1
    db = yb.default_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    tmp = db.with_suffix(".new")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    types = {"year": "INTEGER", "counted": "BOOLEAN", "start_date": "DATE", "end_date": "DATE", "days": "DOUBLE", "runs": "DOUBLE", "row_no": "INTEGER"}
    con.execute("CREATE TABLE items (" + ", ".join(f"{c} {types.get(c, 'VARCHAR')}" for c in yb.COLUMNS) + ")")
    import csv
    import tempfile

    with tempfile.TemporaryDirectory() as d:  # 많은 줄은 CSV로 한 번에 넣는 편이 훨씬 빠르다
        p = Path(d) / "x.csv"
        with p.open("w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows([["" if v is None else v for v in r] for r in rows])
        con.execute(f"INSERT INTO items SELECT * FROM read_csv('{p.as_posix()}', header=false, all_varchar=true, nullstr='', max_line_size=10000000, quote='\"', escape='\"')")
    n = con.execute("SELECT count(*) FROM items").fetchone()[0]
    empty = con.execute("SELECT year, kind, count(*) FROM items WHERE year >= 2015 AND kind IN ('공연','전시','단행본') GROUP BY ALL HAVING count(genre) < count(*) * 0.9").fetchall()
    con.close()
    if empty:  # 머리글이 바뀐 해를 놓치지 않게
        sys.exit(f"장르를 읽지 못한 자료가 있습니다(머리글이 바뀌었을 수 있음): {empty}")
    if n != len(rows):
        sys.exit(f"넣은 줄 수가 다릅니다: {n} ≠ {len(rows)}")
    tmp.replace(db)
    print(f"파일 {len(F)}개, {n:,}줄, {time.time() - t:.0f}초 → {db} ({db.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
