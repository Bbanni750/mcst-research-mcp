"""스캔본 『문예연감』을 옮긴 엑셀을 yearbook_scan.duckdb로 만든다. 사용법: python scripts/load_yearbook_scan.py 엑셀파일 [엑셀파일...]

파일 이름에 '2005년도판'처럼 해가 있어야 한다. 넣은 해만 새로 바꾸고 다른 해는 그대로 둔다. 엑셀을 고친 뒤 다시 돌리면 고친 내용이 반영된다.
"""

from __future__ import annotations

import csv
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

import duckdb

from mcst_stat_mcp import yearbook_scan as ys


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    files = [Path(a) for a in sys.argv[1:]]
    if not files:
        sys.exit(__doc__)
    got = [(f, *ys.read_excel(f)) for f in files]  # 먼저 모두 읽어, 잘못된 파일이 있으면 DB를 건드리지 않는다
    if any(not r for _, _, _, r in got) or len({y for _, y, _, _ in got}) != len(got):
        sys.exit("읽은 줄이 없는 파일이 있거나, 같은 해의 파일이 둘 이상입니다.")
    db = ys.scan_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE IF NOT EXISTS scan (" + ", ".join(f"{c} {ys.TYPES.get(c, 'VARCHAR')}" for c in ys.COLUMNS) + ")")
    con.execute("CREATE TABLE IF NOT EXISTS meta (year INTEGER, file VARCHAR, rows INTEGER, accuracy VARCHAR, loaded_at VARCHAR)")
    try:
        con.execute("BEGIN")
        for f, year, note, rows in got:
            con.execute("DELETE FROM scan WHERE year = ?", [year])
            con.execute("DELETE FROM meta WHERE year = ?", [year])
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / "x.csv"
                with p.open("w", encoding="utf-8", newline="") as h:
                    csv.writer(h).writerows([["" if v is None else v for v in r] for r in rows])
                con.execute(f"INSERT INTO scan SELECT * FROM read_csv('{p.as_posix()}', header=false, all_varchar=true, nullstr='', max_line_size=10000000, quote='\"', escape='\"', delim=',')")
            n = con.execute("SELECT count(*) FROM scan WHERE year = ?", [year]).fetchone()[0]
            if n != len(rows):
                raise RuntimeError(f"넣은 줄 수가 다릅니다: {n} ≠ {len(rows)}")
            con.execute("INSERT INTO meta VALUES (?, ?, ?, ?, ?)", [year, f.name, n, note, datetime.now().strftime("%Y-%m-%d %H:%M")])
            print(f"{year}년도판 {n:,}줄", dict(Counter(r[1] for r in rows)))
        con.execute("COMMIT")
        con.execute("CHECKPOINT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    print("저장:", db.name, f"{db.stat().st_size / 1e6:.1f}MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
