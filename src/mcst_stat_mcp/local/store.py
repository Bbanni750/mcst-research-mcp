"""로컬 DuckDB 저장소: MDSS 원천데이터 적재, 목록, 변수 설명, 가중 집계.

- DB 파일은 PC마다 로컬에 둔다(기본 %LOCALAPPDATA%\\mcst-stat-mcp\\local.duckdb).
  원천 파일만 있으면 언제든 다시 만들 수 있다.
- 원자료 테이블은 모든 열을 글자(VARCHAR)로 담고, 집계할 때 숫자로 바꾼다.
  코드 값 '01'과 '1'을 같은 코드로 보기 위해서다.
- 도구는 집계 결과만 돌려준다. 개별 레코드를 돌려주는 기능은 없다.
- 같은 프로세스 안에서도 쓰기/읽기 연결이 겹치지 않게 잠금으로 순서를 지킨다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from ..config import INSTALL_MARKER, LocalSettings, installed_as_extension
from ..source import CONTACT
from .cautions import CAUTION_FILE, Caution, CautionError, read_cautions, split_variables
from .codebook import CodebookError, Variable, align_question_numbers, fix_known_labels, label_fix_mark, norm_code, read_codebook
from .datafile import DataFileError, duckdb_delimiter, sniff, transcode
from .files import FilePair, fingerprint, pair_files, scan_folder

logger = logging.getLogger(__name__)

# 항목정의서·데이터 해석 규칙이 바뀌면 올린다. 저장된 지문과 달라져 다음 적재 때 자동으로 다시 읽는다.
# 2: 코드 시트('코드'·'코드정의서') 합치기, 같은 폴더 짝짓기 (2026-12-09)
# 3: 데이터셋 연도 = 기준연도('(2023기준)'), 조사연도는 survey_year (2026-12-12)
# 4: 라벨이 'WT'·'WT2'인 가중치 변수도 인식(변수명은 P357 같은 번호) (2026-12-12)
# 5: 항목정의서 '레이블' 머리글, '값(=변수명)|코드|레이블' 코드 시트, 이름 앞 '(1-1)'·꼬리표 정리 (2026-12-13)
# 6: 폴더 이름 '조사명(구분)_조사연도'로 조사·구분, 'A1 TO A4'·'A1 ~ A4' 범위 변수 나누기 (2026-12-13)
# 9: 머리글이 바뀐 코드 시트, 쌓인 코드북, 묶음 코드표, 참조 코드표(coderefs.py) (2026-12-22)
PARSER_VERSION = 9
MAX_RESULT_ROWS = 500
MAX_GROUP_BY = 2
SMALL_N = 30
CODES_INLINE_LIMIT = 30
WEIGHT_NAMES = {"wt", "weight", "wgt", "w", "가중치", "final_wt", "fwgt", "wt_final", "가중변수", "가중값", "가중치변수"}

MDSS_URL = "https://stat.mcst.go.kr/portal/notice/mdss"
CITATION = f"출처: 문화체육관광부 문화셈터 MDSS 원자료({MDSS_URL})를 사용자 PC에서 집계"
LOCAL_NOTE = (
    "이 수치는 공표 통계표가 아니라 원자료를 이 PC에서 직접 집계한 값입니다. "
    "가중치·무응답 처리·반올림 방식에 따라 문화셈터 공표값과 다를 수 있으므로, "
    "보고서에 쓸 때는 get_table_data로 공표값도 함께 확인하세요."
)
# Cloud Run 개인 원격 서버(MCST_INSTALL=cloudrun)에서는 집계한 곳을 '운영자 서버'로 적는다(규칙 6 출처 표시).
CITATION_SERVER = f"출처: 문화체육관광부 문화셈터 MDSS 원자료({MDSS_URL})를 운영자 서버에서 집계"
LOCAL_NOTE_SERVER = LOCAL_NOTE.replace("이 PC에서", "운영자 서버(Cloud Run)에서")
LICENSE_NOTE = (
    "문화셈터 MDSS 다운로드 화면의 이용안내(2026-12-22 확인): 무료이용 가능, 상업적·비상업적 이용 가능, 출처표시. "
    "자료를 쓰거나 나눌 때 출처를 밝히고, 응답자를 알아내려는 시도는 하지 마세요. " + CONTACT
)

_DB_LOCK = threading.RLock()

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS _datasets (
        dataset_id VARCHAR PRIMARY KEY, survey VARCHAR, part VARCHAR, year VARCHAR, base VARCHAR,
        table_name VARCHAR, codebook_file VARCHAR, data_file VARCHAR,
        codebook_fp VARCHAR, data_fp VARCHAR, row_count BIGINT, col_count INTEGER,
        weight_var VARCHAR, encoding VARCHAR, delimiter VARCHAR, has_header BOOLEAN,
        codebook_sheet VARCHAR, warnings VARCHAR, loaded_at VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS _variables (
        dataset_id VARCHAR, var_name VARCHAR, column_name VARCHAR, label VARCHAR,
        vtype VARCHAR, ord INTEGER, coded BOOLEAN, n_codes INTEGER)""",
    """CREATE TABLE IF NOT EXISTS _codes (
        dataset_id VARCHAR, var_name VARCHAR, code VARCHAR, code_label VARCHAR)""",
    """CREATE TABLE IF NOT EXISTS _cautions (
        ord INTEGER, dataset VARCHAR, variables VARCHAR, caution VARCHAR)""",
    "CREATE TABLE IF NOT EXISTS _meta (key VARCHAR PRIMARY KEY, value VARCHAR)",
]


NO_DATA_FILE = (
    "원천데이터 파일을 찾지 못했습니다. 따로 받은 '문화셈터_원천데이터.duckdb'를 PC에 복사한 뒤, "
    "Claude 데스크톱 설정 → 확장(Extensions) → 문화체육관광 연구자용 MCP의 '원천데이터 파일' 칸에서 그 파일을 고르고 Claude를 다시 켜세요. "
    "받은 파일이 없으면 문화셈터 MDSS에서 직접 내려받은 항목정의서·데이터파일을 문서\\mcst-data 폴더에 넣고 load_local_files로 적재할 수 있습니다."
)


class LocalDataError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류(한국어)."""


def qi(name: str) -> str:
    """SQL 식별자 따옴표 처리"""
    return '"' + name.replace('"', '""') + '"'


def ql(text: str) -> str:
    """SQL 문자열 따옴표 처리"""
    return "'" + text.replace("'", "''") + "'"


def norm_sql(col_sql: str) -> str:
    """norm_code()와 같은 규칙을 SQL로: ' 01 ' → '1', '1.0' → '1', '' → NULL"""
    num = f"TRY_CAST(trim({col_sql}) AS DOUBLE)"
    return (
        f"CASE WHEN {num} IS NOT NULL AND {num} = round({num}) AND abs({num}) < 1e15 "
        f"THEN CAST(CAST({num} AS BIGINT) AS VARCHAR) ELSE NULLIF(trim({col_sql}), '') END"
    )


def num_sql(col_sql: str) -> str:
    return f"TRY_CAST(NULLIF(trim({col_sql}), '') AS DOUBLE)"


def _squash(text: str) -> str:
    return re.sub(r"[\s_\-·()\[\]]", "", text or "").casefold()


def _code_sort_key(code: str | None) -> tuple[int, float, str]:
    if code is None:
        return (2, 0.0, "")
    try:
        return (0, float(code), "")
    except ValueError:
        return (1, 0.0, code)


@dataclass
class VarInfo:
    name: str
    column: str | None
    label: str
    vtype: str
    coded: bool
    codes: dict[str, str]

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label, "type": self.vtype or ("코드형" if self.coded else "숫자형")}


_WEIGHT_TOKEN = re.compile(r"^(?:wt|wgt|weight)[_\-]?\d*$", re.IGNORECASE)


def _weight_like(text: str) -> bool:
    """'WT', 'wt1', 'WT2', 'weight' 처럼 가중치를 뜻하는 짧은 이름인지."""
    s = text.strip()
    return s.casefold() in WEIGHT_NAMES or bool(_WEIGHT_TOKEN.fullmatch(s))


def detect_weight(variables: list[Variable], columns: set[str]) -> str | None:
    """가중치 변수를 찾는다. 변수명이 번호(P357)이고 항목명이 'WT2'인 옛 서식도 있다(2019 기준 공연예술조사)."""
    usable = [v for v in variables if v.name.casefold() in columns]
    first = [v for v in usable
             if v.label.strip() == "가중치" or _weight_like(v.name) or _weight_like(v.label.replace(" ", ""))]
    second = [v for v in usable if "가중치" in v.label or "가중값" in v.label or "weight" in v.label.casefold()]
    candidates = first or second
    if not candidates:
        return None

    def rank(v: Variable) -> int:
        # 분기별 가중치(weight1~4, '1분기 가중치')와 전체 가중치(weight, '1~4분기 전체 가중치')가 함께 있으면
        # 전체를 고른다(외래관광객조사 2024·2025, 2026-12-18). 나머지는 항목정의서 순서.
        label = v.label.replace(" ", "")
        if "전체" in label or v.name.casefold() in WEIGHT_NAMES or label == "가중치":
            return 0
        if re.search(r"\d+(분기|월)", label):
            return 2
        return 1

    return min(candidates, key=rank).name


class LocalStore:
    def __init__(self, settings: LocalSettings) -> None:
        self.settings = settings

    # ---- 연결 ----

    def _connect(self, write: bool) -> duckdb.DuckDBPyConnection:
        path = self.settings.db_path
        if write:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                con = duckdb.connect(str(path))
            except duckdb.Error as e:
                raise LocalDataError(
                    f"로컬 DB 파일을 열지 못했습니다({type(e).__name__}). 다른 프로그램(예: 다른 Claude 창의 같은 서버)이 "
                    "DB를 쓰고 있으면 닫은 뒤 다시 시도하세요."
                ) from None
            for stmt in SCHEMA:
                con.execute(stmt)
            return con
        if not path.is_file():
            if installed_as_extension():
                raise LocalDataError(f"{NO_DATA_FILE} (지금 설정: {path})")
            raise LocalDataError("아직 적재된 원천데이터가 없습니다. 먼저 load_local_files로 데이터 폴더의 파일을 적재하세요.")
        try:
            # 바꿔치기된 DB 파일이 PC의 다른 파일이나 인터넷을 읽지 못하게 막는다(2026-12-22 보안 점검)
            return duckdb.connect(str(path), read_only=True, config={"enable_external_access": "false"})
        except duckdb.Error as e:
            raise LocalDataError(
                f"로컬 DB 파일을 읽지 못했습니다({type(e).__name__}). 적재가 진행 중이면 끝난 뒤 다시 시도하세요."
            ) from None

    def _root(self, subfolder: str | None) -> Path:
        base = self.settings.data_dir
        if not base.is_dir():
            raise LocalDataError(
                f"데이터 폴더가 없습니다: {base}. 폴더를 만들고 MDSS 항목정의서·데이터파일을 넣은 뒤 다시 시도하세요. "
                "위치는 MCST_DATA_DIR(확장 설정의 데이터 폴더)로 바꿀 수 있습니다."
            )
        if not subfolder or not subfolder.strip():
            return base
        target = (base / subfolder.strip()).resolve()
        if not target.is_relative_to(base.resolve()):
            raise LocalDataError("subfolder는 데이터 폴더 안의 하위 폴더 이름이어야 합니다.")
        if not target.is_dir():
            raise LocalDataError(f"데이터 폴더 안에 '{subfolder}' 폴더가 없습니다.")
        return target

    # ---- 적재 ----

    @staticmethod
    def _meta(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
        try:
            return dict(con.execute("SELECT key, value FROM _meta").fetchall())
        except duckdb.CatalogException:  # 예전 DB
            return {}

    def _refuse_shared(self) -> None:
        """배포용 데이터 파일에는 적재하지 않는다. 받은 사람에게는 원천 파일이 없어, 적재하면 데이터셋이 모두 지워진다."""
        if not self.settings.db_path.is_file():
            return
        con = self._connect(write=False)
        try:
            meta = self._meta(con)
        finally:
            con.close()
        if meta.get("kind") == "shared":
            raise LocalDataError(
                f"지금 쓰는 데이터 파일은 배포용({meta.get('data_version', '')} 판)이라 적재할 필요가 없고, 적재할 수도 없습니다. "
                "list_local_datasets로 바로 쓰세요. 새 데이터가 나오면 데이터 파일만 새로 받아 바꾸면 됩니다. " + CONTACT
            )

    def load(self, subfolder: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        with _DB_LOCK:
            self._refuse_shared()
            root = self._root(subfolder)
            files = scan_folder(root)
            pairs, unknown = pair_files(files)
            report: dict[str, Any] = {
                "data_dir": str(self.settings.data_dir),
                "scanned_folder": str(root),
                "dry_run": dry_run,
                "found_files": len(files),
                "summary": {},
                "datasets": [],
            }
            if unknown:
                report["unrecognized_files"] = [f.rel for f in unknown[:30]]

            con = None
            existing: dict[str, tuple[str, str]] = {}
            if not dry_run:
                con = self._connect(write=True)
            elif self.settings.db_path.is_file():
                try:
                    con = self._connect(write=False)
                except LocalDataError:
                    con = None
            try:
                if con is not None:
                    existing = {
                        r[0]: (r[1], r[2])
                        for r in con.execute("SELECT dataset_id, codebook_fp, data_fp FROM _datasets").fetchall()
                    }
                counts: dict[str, int] = defaultdict(int)
                for pair in pairs:
                    entry = self._load_one(con, pair, existing, dry_run)
                    counts[entry["status"]] += 1
                    report["datasets"].append(entry)
                # 데이터 폴더 전체를 읽었을 때, 지금 파일과 맞지 않는 옛 데이터셋(이름 규칙이 바뀌었거나
                # 파일을 지운 것)은 DB에서 뺀다. DB는 원천 파일로 언제든 다시 만들 수 있다.
                if con is not None and root == self.settings.data_dir:
                    current = {p.dataset_id for p in pairs}
                    stale = sorted(set(existing) - current)
                    if stale:
                        if dry_run:
                            report["will_remove"] = stale
                        else:
                            for did in stale:
                                self._drop_dataset(con, did)
                            report["removed"] = stale
                        counts["will_remove" if dry_run else "removed"] += len(stale)
                if con is not None and not dry_run:
                    self._load_cautions(con, report)
            finally:
                if con is not None:
                    con.close()

            report["summary"] = dict(counts)
            status_words = {
                "loaded": "적재", "unchanged": "변경 없음", "will_load": "적재 예정",
                "incomplete": "짝 없음", "failed": "실패", "removed": "DB에서 뺌(파일 없음·이름 바뀜)", "will_remove": "DB에서 뺄 예정",
            }
            report["message"] = (
                "결과: " + ", ".join(f"{status_words.get(k, k)} {v}건" for k, v in counts.items())
                if counts else "데이터 폴더에서 항목정의서·데이터파일을 찾지 못했습니다."
            )
            report["next_step"] = (
                "list_local_datasets로 적재된 데이터셋을 보고, describe_local_dataset으로 변수를 확인한 뒤 "
                "query_local_dataset으로 집계하세요."
            )
            return report

    def _load_cautions(self, con: duckdb.DuckDBPyConnection, report: dict[str, Any]) -> None:
        """데이터 폴더의 주의사항.xlsx를 DB로 옮긴다. 파일이 없거나 읽지 못하면 DB에 있던 내용을 그대로 둔다."""
        path = self.settings.data_dir / CAUTION_FILE
        if not path.is_file():
            return
        try:
            items = read_cautions(path)
        except CautionError as e:
            report["cautions"] = {"file": CAUTION_FILE, "error": str(e)}
            return
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute("DELETE FROM _cautions")
            if items:
                con.executemany(
                    "INSERT INTO _cautions VALUES (?, ?, ?, ?)",
                    [(i, c.pattern, ", ".join(c.variables), c.text) for i, c in enumerate(items, 1)],
                )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        ids = [r[0] for r in con.execute("SELECT dataset_id FROM _datasets").fetchall()]
        report["cautions"] = {"file": CAUTION_FILE, "count": len(items)}
        unmatched = sorted({c.pattern for c in items if not any(c.covers(d) for d in ids)})
        if unmatched:
            report["cautions"]["unmatched"] = unmatched
            report["cautions"]["message"] = "적재된 데이터셋 이름과 맞지 않는 주의사항이 있습니다. '데이터셋' 칸의 이름을 확인하세요."

    @staticmethod
    def _mostly_coded(con: duckdb.DuckDBPyConnection, table: str, var: VarInfo) -> bool:
        """값의 절반 이상이 코드표에 있는지. 코드표는 구간인데 값은 금액인 변수(국민여가활동조사 2025 소득)를 가려낸다."""
        col = norm_sql(qi(var.column))
        marks = ", ".join("?" for _ in var.codes)
        total, hit = con.execute(
            f"SELECT count({col}), count(*) FILTER ({col} IN ({marks})) FROM {qi(table)}", list(var.codes)
        ).fetchone()
        return bool(total) and hit >= total * 0.5

    @staticmethod
    def _cautions(con: duckdb.DuckDBPyConnection) -> list[Caution]:
        try:
            rows = con.execute("SELECT dataset, variables, caution FROM _cautions ORDER BY ord").fetchall()
        except duckdb.CatalogException:  # 주의사항 표가 없는 예전 DB
            return []
        return [Caution(r[0], split_variables(r[1]), r[2]) for r in rows]

    def _load_one(
        self,
        con: duckdb.DuckDBPyConnection | None,
        pair: FilePair,
        existing: dict[str, tuple[str, str]],
        dry_run: bool,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "dataset_id": pair.dataset_id,
            "survey": pair.survey,
            "part": pair.part or None,
            "year": pair.year,
            "survey_year": pair.survey_year,
            "codebook_file": pair.codebook.rel if pair.codebook else None,
            "data_file": pair.data.rel if pair.data else None,
        }
        pre_warnings = list(pair.notes)
        if pair.extra:
            pre_warnings.append(f"같은 이름의 파일이 더 있어 무시했습니다: {', '.join(f.rel for f in pair.extra)}")
        if pre_warnings:
            entry["warnings"] = pre_warnings
        if not pair.complete:
            missing = "항목정의서" if pair.codebook is None else "데이터파일"
            entry.update(status="incomplete", message=f"{missing}이(가) 없어 적재하지 않았습니다. 같은 이름 앞부분의 짝 파일을 넣어 주세요.")
            return entry
        assert pair.codebook and pair.data
        try:
            fps = (f"p{PARSER_VERSION}{label_fix_mark(pair.dataset_id)}:{fingerprint(pair.codebook.path)}", fingerprint(pair.data.path))
        except OSError as e:
            entry.update(status="failed", message=f"파일을 읽지 못했습니다({type(e).__name__}).")
            return entry
        if existing.get(pair.dataset_id) == fps:
            entry["status"] = "unchanged"
            return entry
        if dry_run or con is None:
            entry["status"] = "will_load"
            return entry
        try:
            loaded = self._load_pair(con, pair, fps)
            # 짝짓기 단계의 경고(pre_warnings)가 적재 결과에 덮어써지지 않게 합친다.
            merged = list(dict.fromkeys([*pre_warnings, *(loaded.get("warnings") or [])]))
            entry.update(loaded)
            entry["warnings"] = merged or None
            entry["status"] = "loaded"
        except (CodebookError, DataFileError, LocalDataError) as e:
            entry.update(status="failed", message=str(e))
        except duckdb.Error as e:
            logger.warning("적재 실패 %s: %s", pair.dataset_id, type(e).__name__)
            entry.update(status="failed", message=f"DB 적재 중 오류({type(e).__name__}): {str(e)[:300]}")
        return entry

    def _drop_dataset(self, con: duckdb.DuckDBPyConnection, dataset_id: str) -> None:
        table = "d_" + hashlib.sha1(dataset_id.encode("utf-8")).hexdigest()[:12]
        con.execute(f"DROP TABLE IF EXISTS {qi(table)}")
        for t in ("_variables", "_codes", "_datasets"):
            con.execute(f"DELETE FROM {t} WHERE dataset_id = ?", [dataset_id])

    @staticmethod
    def _check_codes(
        con: duckdb.DuckDBPyConnection, table: str, variables: list[Variable], col_map: dict[str, str]
    ) -> list[str]:
        """참조('…와 동일')나 공유로 붙인 코드표가 실제 값과 거의 안 맞으면 뗀다(항목정의서의 참조가 틀린 경우).

        예: 국민여행조사 2021의 D_TRA2_1_SPOT(방문 지역)은 숙박시설 코드표를 가리킨다. 틀린 이름이 붙는 것보다
        코드 번호 그대로 보이는 편이 낫다. 뗀 변수 이름을 돌려준다.
        """
        dropped: list[str] = []
        todo = [v for v in variables if v.codes and (v.derived or v.siblings) and v.name.casefold() in col_map]
        for v in todo:
            col = qi(col_map[v.name.casefold()])
            values = con.execute(
                f"SELECT {norm_sql(col)} AS code, count(*) FROM {qi(table)} WHERE NULLIF(trim({col}), '') IS NOT NULL GROUP BY 1"
            ).fetchall()
            total = sum(n for _, n in values)
            missing = [n for code, n in values if code not in v.codes]
            if v.siblings:  # 복수응답을 앞 변수부터 채운 데이터(국민독서실태조사 학생 2025 Q281~): 값이 모두 보기 번호일 때만
                if missing and all(code in v.siblings or code in v.codes for code, _ in values):
                    v.codes = {**v.codes, **v.siblings}
                continue
            if total and len(missing) >= 2 and sum(missing) > total * 0.5:
                v.codes = {}
                dropped.append(v.name)
        return dropped

    def _load_pair(self, con: duckdb.DuckDBPyConnection, pair: FilePair, fps: tuple[str, str]) -> dict[str, Any]:
        assert pair.codebook and pair.data
        cb = read_codebook(pair.codebook.path, pair.codebook.fmt)
        layout = sniff(pair.data.path, [v.name for v in cb.variables])
        table = "d_" + hashlib.sha1(pair.dataset_id.encode("utf-8")).hexdigest()[:12]
        tmp = self.settings.db_path.parent / "tmp" / f"{table}.txt"
        transcode(pair.data.path, layout, tmp)
        try:
            opts = [
                f"delim={ql(duckdb_delimiter(layout))}",
                f"header={'true' if layout.has_header else 'false'}",
                "all_varchar=true",
            ]
            if not layout.has_header or layout.rename:
                opts.append("names=[" + ", ".join(ql(c) for c in layout.columns) + "]")
            con.execute("BEGIN TRANSACTION")
            try:
                con.execute(
                    f"CREATE OR REPLACE TABLE {qi(table)} AS SELECT * FROM read_csv({ql(str(tmp))}, {', '.join(opts)})"
                )
                columns = [r[0] for r in con.execute(f"DESCRIBE {qi(table)}").fetchall()]
                row_count = con.execute(f"SELECT count(*) FROM {qi(table)}").fetchone()[0]
                col_map = {c.casefold(): c for c in columns}
                cb.warnings.extend(align_question_numbers(cb.variables, columns))
                cb.warnings.extend(fix_known_labels(pair.dataset_id, cb.variables))
                weight = detect_weight(cb.variables, set(col_map))
                mismatched = self._check_codes(con, table, cb.variables, col_map)
                if mismatched:
                    cb.warnings.append(
                        f"항목정의서가 가리키는 코드표가 데이터 값과 맞지 않아 {len(mismatched)}개 변수는 코드명을 붙이지 않았습니다: "
                        + ", ".join(mismatched[:10]) + (" 등" if len(mismatched) > 10 else "")
                    )
                warnings = [*pair.notes, *cb.warnings, *layout.warnings]  # DB에도 남겨 describe에서 보이게
                if weight is None:
                    warnings.append("가중치 변수를 찾지 못해 비가중 집계만 할 수 있습니다.")

                for t in ("_variables", "_codes", "_datasets"):
                    con.execute(f"DELETE FROM {t} WHERE dataset_id = ?", [pair.dataset_id])
                var_rows = []
                code_rows = []
                known = set()
                for v in cb.variables:
                    known.add(v.name.casefold())
                    var_rows.append((
                        pair.dataset_id, v.name, col_map.get(v.name.casefold()), v.label, v.vtype,
                        v.order, v.is_coded, len(v.codes),
                    ))
                    code_rows.extend((pair.dataset_id, v.name, k, lab) for k, lab in v.codes.items())
                extra_order = len(cb.variables)
                for c in columns:
                    if c.casefold() not in known:
                        extra_order += 1
                        var_rows.append((pair.dataset_id, c, c, c, "", extra_order, False, 0))
                if var_rows:
                    con.executemany("INSERT INTO _variables VALUES (?, ?, ?, ?, ?, ?, ?, ?)", var_rows)
                if code_rows:
                    con.executemany("INSERT INTO _codes VALUES (?, ?, ?, ?)", code_rows)
                con.execute(
                    "INSERT INTO _datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        pair.dataset_id, pair.survey, pair.part, pair.year, pair.base, table,
                        pair.codebook.rel, pair.data.rel, fps[0], fps[1], row_count, len(columns),
                        weight, layout.encoding, layout.delimiter_label, layout.has_header, cb.sheet,
                        json.dumps(warnings, ensure_ascii=False),
                        dt.datetime.now().isoformat(timespec="seconds"),
                    ],
                )
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return {
            "rows": row_count,
            "columns": len(columns),
            "variables_in_codebook": len(cb.variables),
            "weight_variable": weight,
            "encoding": layout.encoding,
            "delimiter": layout.delimiter_label,
            "warnings": warnings or None,
        }

    # ---- 목록·설명 ----

    def list_datasets(self, survey: str | None = None) -> dict[str, Any]:
        with _DB_LOCK:
            if not self.settings.db_path.is_file():
                return {
                    "datasets": [],
                    "message": NO_DATA_FILE if installed_as_extension() else "아직 적재된 데이터셋이 없습니다. 데이터 폴더에 파일을 넣고 load_local_files를 부르세요.",
                    "data_dir": str(self.settings.data_dir),
                }
            con = self._connect(write=False)
            try:
                rows = con.execute(
                    "SELECT dataset_id, survey, part, year, row_count, col_count, weight_var, "
                    "codebook_file, data_file, loaded_at FROM _datasets ORDER BY survey, part, year"
                ).fetchall()
                cautions = self._cautions(con)
                meta = self._meta(con)
            finally:
                con.close()
        want = _squash(survey) if survey else ""
        items = [
            {
                "dataset_id": r[0], "survey": r[1], "part": r[2] or None, "year": r[3], "rows": r[4],
                "columns": r[5], "weight_variable": r[6], "codebook_file": r[7], "data_file": r[8], "loaded_at": r[9],
            }
            for r in rows
            if not want or want in _squash(r[1] or "") or want in _squash(r[0])
        ]
        for item in items:
            found = [c.public() for c in cautions if c.covers(item["dataset_id"])]
            if found:  # 전체 목록에서는 길어지지 않게 개수만
                item["cautions" if want else "caution_count"] = found if want else len(found)
        if meta.get("kind") == "shared":
            return {
                "data_version": meta.get("data_version"),
                "count": len(items),
                "datasets": items,
                "next_step": "describe_local_dataset(dataset_id)로 변수 목록을 보세요. 배포용 데이터라 적재는 필요 없습니다.",
                "contact": CONTACT,
            }
        return {
            "data_dir": str(self.settings.data_dir),
            "count": len(items),
            "datasets": items,
            "next_step": "describe_local_dataset(dataset_id)로 변수 목록을 보세요. 새 파일을 넣었다면 load_local_files를 다시 부르세요.",
        }

    def _dataset(self, con: duckdb.DuckDBPyConnection, dataset_id: str) -> dict[str, Any]:
        cols = [
            "dataset_id", "survey", "part", "year", "table_name", "codebook_file", "data_file",
            "row_count", "col_count", "weight_var", "encoding", "delimiter", "warnings", "loaded_at",
        ]
        rows = con.execute(f"SELECT {', '.join(cols)} FROM _datasets").fetchall()
        if not rows:
            raise LocalDataError("적재된 데이터셋이 없습니다. load_local_files로 먼저 적재하세요.")
        want = _squash(dataset_id)
        exact = [r for r in rows if _squash(r[0]) == want]
        hits = exact or [r for r in rows if want and want in _squash(r[0])]
        if len(hits) != 1:
            names = ", ".join(r[0] for r in (hits or rows)[:15])
            if not hits:
                raise LocalDataError(f"'{dataset_id}' 데이터셋이 없습니다. 적재된 데이터셋: {names}")
            raise LocalDataError(f"'{dataset_id}'에 해당하는 데이터셋이 여러 개입니다: {names}. 하나를 정확히 지정하세요.")
        return dict(zip(cols, hits[0], strict=True))

    def _variables(self, con: duckdb.DuckDBPyConnection, dataset_id: str) -> list[VarInfo]:
        codes: dict[str, dict[str, str]] = defaultdict(dict)
        for var, code, label in con.execute(
            "SELECT var_name, code, code_label FROM _codes WHERE dataset_id = ?", [dataset_id]
        ).fetchall():
            codes[var][code] = label or ""
        return [
            VarInfo(name=r[0], column=r[1], label=r[2] or r[0], vtype=r[3] or "", coded=bool(r[4]), codes=codes.get(r[0], {}))
            for r in con.execute(
                "SELECT var_name, column_name, label, vtype, coded FROM _variables WHERE dataset_id = ? ORDER BY ord",
                [dataset_id],
            ).fetchall()
        ]

    def describe(self, dataset_id: str, keyword: str | None = None, limit: int = 60) -> dict[str, Any]:
        limit = max(1, min(int(limit), 300))
        with _DB_LOCK:
            con = self._connect(write=False)
            try:
                ds = self._dataset(con, dataset_id)
                variables = self._variables(con, ds["dataset_id"])
                cautions = self._cautions(con)
            finally:
                con.close()
        want = _squash(keyword) if keyword else ""
        picked = [v for v in variables if not want or want in _squash(v.name) or want in _squash(v.label)]
        out = []
        for v in picked[:limit]:
            item: dict[str, Any] = {
                **v.public(),
                "in_data": v.column is not None,
                "code_count": len(v.codes),
            }
            if v.codes and len(v.codes) <= CODES_INLINE_LIMIT:
                item["codes"] = [
                    {"code": c, "label": lab} for c, lab in sorted(v.codes.items(), key=lambda kv: _code_sort_key(kv[0]))
                ]
            if v.name == ds["weight_var"]:
                item["is_weight"] = True
            out.append(item)
        return {
            "dataset": _public_dataset(ds),
            "cautions": [c.public() for c in cautions if c.covers(ds["dataset_id"])] or None,
            "keyword": keyword,
            "variable_count": len(variables),
            "matched": len(picked),
            "truncated": len(picked) > limit,
            "variables": out,
            "next_step": (
                "query_local_dataset(dataset_id, target, group_by, filters)로 집계하세요. target·group_by에는 "
                "변수명(name)이나 항목명(label)을 쓰고, filters 값에는 코드나 코드명(label)을 씁니다."
            ),
        }

    def find_variables(self, words: list[str], limit: int = 5) -> dict[str, Any]:
        """항목명에 낱말이 모두 들어 있는 문항. 같은 조사·같은 이름은 하나로 묶고 있는 연도를 함께 준다."""
        with _DB_LOCK:
            if not self.settings.db_path.is_file():
                return {"matched": 0, "datasets": []}
            con = self._connect(write=False)
            try:
                rows = con.execute(
                    "SELECT d.dataset_id, d.survey, d.part, d.year, v.var_name, v.label FROM _variables v JOIN _datasets d USING (dataset_id) "
                    "WHERE v.column_name IS NOT NULL ORDER BY d.dataset_id DESC, v.ord"
                ).fetchall()
            finally:
                con.close()
        want = [w for w in (_squash(x) for x in words) if w]
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for ds, survey, part, _, var, label in rows:
            text = _squash(f"{survey} {part or ''} {label or ''}")
            if not all(w in text for w in want) or not any(w in _squash(label or "") for w in want):
                continue
            hit = found.setdefault((f"{survey} {part or ''}".strip(), _squash(label or "")), {
                "name": label, "path": f"{survey}{' > ' + part if part else ''}", "tool": "query_local_dataset", "args": {"dataset_id": ds, "target": var}, "in_datasets": []})
            if ds not in hit["in_datasets"]:
                hit["in_datasets"].append(ds)

        def apart(h: dict[str, Any]) -> bool:
            """낱말이 다른 말 속에 우연히 들어간 것('연가저축제'의 '축제')은 뒤로 보낸다."""
            parts = re.split(r"[\W_]+", f"{h['name'] or ''} {h['path']}")
            return all(any(p.lower().startswith(w) for p in parts) for w in want)

        hits = sorted(found.values(), key=lambda h: (not apart(h), -len(h["in_datasets"]), len(h["name"] or "")))
        return {"matched": len(hits), "datasets": [{**h, "in_datasets": h["in_datasets"][:10]} for h in hits[:limit]]}

    # ---- 집계 ----

    def query(
        self,
        dataset_id: str,
        target: str,
        stat: str = "auto",
        group_by: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        exclude_codes: list[str] | None = None,
        weighted: bool = True,
    ) -> dict[str, Any]:
        group_by = [g for g in (group_by or []) if g and str(g).strip()]
        if len(group_by) > MAX_GROUP_BY:
            raise LocalDataError(f"group_by는 최대 {MAX_GROUP_BY}개까지 쓸 수 있습니다.")
        stat = (stat or "auto").strip().lower()
        if stat not in ("auto", "distribution", "mean", "sum"):
            raise LocalDataError("stat은 auto, distribution(분포·비율), mean(평균), sum(합계) 중 하나여야 합니다.")

        with _DB_LOCK:
            con = self._connect(write=False)
            try:
                ds = self._dataset(con, dataset_id)
                variables = self._variables(con, ds["dataset_id"])
                cautions = self._cautions(con)
                tv = _resolve_var(variables, target)
                gvs = [_resolve_var(variables, g) for g in group_by]
                if stat == "auto":
                    stat = "distribution" if tv.coded or "문자" in tv.vtype else "mean"  # 문자형: 도서관통계조사
                weight_var = ds["weight_var"] if weighted else None
                wv = next((v for v in variables if v.name == weight_var), None) if weight_var else None
                w_sql = num_sql(qi(wv.column)) if wv and wv.column else "1.0"

                where: list[str] = []
                params: list[Any] = []
                applied_filters = []
                for raw_var, raw_vals in (filters or {}).items():
                    fv = _resolve_var(variables, raw_var)
                    codes = _match_codes(fv, raw_vals)
                    where.append(f"{norm_sql(qi(fv.column))} IN ({', '.join('?' for _ in codes)})")
                    params.extend(codes)
                    applied_filters.append({
                        "variable": fv.public(),
                        "values": [{"code": c, "label": fv.codes.get(c)} for c in codes],
                    })

                excluded: list[dict[str, Any]] = []
                if exclude_codes:
                    ex = _codes_to_exclude(tv, exclude_codes)
                    where.append(f"({norm_sql(qi(tv.column))} IS NULL OR {norm_sql(qi(tv.column))} NOT IN ({', '.join('?' for _ in ex)}))")
                    params.extend(ex)
                    excluded = [{"code": c, "label": tv.codes.get(c)} for c in ex]
                auto_excluded: list[dict[str, Any]] = []
                scale_only = False
                if stat in ("mean", "sum") and tv.codes and tv.coded and self._mostly_coded(con, ds["table_name"], tv):
                    # 코드형(예: 5점 만족도): 코드표에 있는 값만 쓰고 모름·무응답·해당없음과 코드표에 없는 값은 뺀다.
                    scale_only = True
                    special = [c for c, lab in tv.codes.items() if _NONRESPONSE.search(lab or "")]
                    auto_excluded = [{"code": c, "label": tv.codes[c]} for c in special if c not in {e["code"] for e in excluded}]
                    keep = [c for c in tv.codes if c not in special]
                    if keep:
                        where.append(f"({norm_sql(qi(tv.column))} IN ({', '.join('?' for _ in keep)}))")
                        params.extend(keep)
                elif stat in ("mean", "sum") and tv.codes:
                    # 숫자형 변수의 코드표는 보통 '모름=9999' 같은 특수값이다. 평균·합계에서 뺀다.
                    special = [c for c in tv.codes if c not in {e["code"] for e in excluded}]
                    if special:
                        where.append(f"({norm_sql(qi(tv.column))} NOT IN ({', '.join('?' for _ in special)}))")
                        params.extend(special)
                        auto_excluded = [{"code": c, "label": tv.codes.get(c)} for c in special]

                g_cols = [f"{norm_sql(qi(g.column))} AS g{i}" for i, g in enumerate(gvs)]
                g_names = [f"g{i}" for i in range(len(gvs))]
                where_sql = (" WHERE " + " AND ".join(where)) if where else ""
                table = qi(ds["table_name"])
                if stat == "distribution":
                    inner = ", ".join([*g_cols, f"{norm_sql(qi(tv.column))} AS t", f"{w_sql} AS w"])
                    sel = ", ".join([*g_names, "t", "sum(w)", "count(*)"])
                    grp = ", ".join([*g_names, "t"])
                    sql = (
                        f"SELECT {sel} FROM (SELECT {inner} FROM {table}{where_sql}) "
                        f"WHERE t IS NOT NULL AND w IS NOT NULL GROUP BY {grp}"
                    )
                else:
                    inner = ", ".join([*g_cols, f"{num_sql(qi(tv.column))} AS x", f"{w_sql} AS w"])
                    sel = ", ".join([*g_names, "sum(w * x) / nullif(sum(w), 0)", "sum(w * x)", "count(*)", "min(x)", "max(x)"])
                    grp_clause = f" GROUP BY {', '.join(g_names)}" if g_names else ""
                    sql = (
                        f"SELECT {sel} FROM (SELECT {inner} FROM {table}{where_sql}) "
                        f"WHERE x IS NOT NULL AND w IS NOT NULL{grp_clause}"
                    )
                rows = con.execute(sql, params).fetchall()
            finally:
                con.close()

        k = len(gvs)
        if stat == "distribution":
            results = _shape_distribution(rows, k, gvs, tv)
        else:
            results = _shape_numeric(rows, k, gvs, stat)
        total_rows = sum(len(r.get("categories", [])) or 1 for r in results)
        truncated = False
        if total_rows > MAX_RESULT_ROWS:
            truncated = True
            kept, count = [], 0
            for r in results:
                size = len(r.get("categories", [])) or 1
                if count + size > MAX_RESULT_ROWS:
                    break
                kept.append(r)
                count += size
            results = kept

        used = {v.name.casefold() for v in (tv, *gvs)} | {f["variable"]["name"].casefold() for f in applied_filters}
        relevant = [c.public() for c in cautions if c.covers(ds["dataset_id"]) and c.about(used)]
        notes = []
        if stat == "distribution" and tv.codes:
            seen: dict[str, int] = defaultdict(int)
            for r in rows:
                seen[r[k]] += r[k + 2]
            unknown = {c: n for c, n in seen.items() if c not in tv.codes}
            share = sum(unknown.values()) / max(1, sum(seen.values()))
            if share > 0.05 and sum(unknown.values()) >= SMALL_N:  # 작은 칸은 원격 서버에서 숨기므로 여기서도 말하지 않는다
                top = ", ".join(sorted(unknown, key=lambda c: -unknown[c])[:5])
                notes.append(
                    f"응답의 {share:.0%}가 항목정의서 코드표에 없는 값입니다(코드 {top}). 해당없음·무응답 코드일 수도 있고 "
                    "항목정의서와 데이터가 어긋난 것일 수도 있으니, 코드명을 그대로 믿지 말고 공표값과 비교하세요."
                )
        if weighted and not weight_var:
            notes.append("이 데이터셋에서 가중치 변수를 찾지 못해 비가중(단순) 집계를 했습니다.")
        if any(r.get("small_sample") for r in results):
            notes.append(f"표본수(n)가 {SMALL_N} 미만인 집단은 small_sample=true로 표시했습니다. 해석에 주의하세요.")
        if scale_only:
            notes.append("코드 번호의 평균·합계입니다. 만족도처럼 번호가 점수인 문항에서만 뜻이 있고, 코드표에 없는 값은 뺐습니다.")
        if auto_excluded:
            notes.append("평균·합계에서 코드표에 적힌 특수값(예: 모름·무응답 코드)을 뺐습니다(auto_excluded_codes).")
        if truncated:
            notes.append(f"결과가 {MAX_RESULT_ROWS}행을 넘어 앞부분만 담았습니다. filters로 범위를 좁히세요.")
        if not results:
            notes.append("조건에 맞는 응답이 없습니다. filters 값과 변수를 확인하세요.")

        return {
            "dataset": _public_dataset(ds),
            "cautions": relevant or None,
            "target": tv.public(),
            "stat": stat,
            "weighted": bool(weight_var),
            "weight_variable": weight_var,
            "group_by": [g.public() for g in gvs],
            "filters": applied_filters,
            "excluded_codes": excluded or None,
            "auto_excluded_codes": auto_excluded or None,
            "results": results,
            "truncated": truncated,
            "notes": notes,
            "source": {
                "survey": ds["survey"],
                "part": ds["part"] or None,
                "year": ds["year"],
                "dataset_id": ds["dataset_id"],
                "files": [ds["codebook_file"], ds["data_file"]],
                **_computed_where(),
                "license_note": LICENSE_NOTE,
                "link": MDSS_URL,
            },
        }


# ---- 도우미 ----

def _computed_where() -> dict[str, str]:
    """출처 블록의 집계 장소 문구. Cloud Run 개인 원격 서버에서는 운영자 서버로 적는다."""
    if os.environ.get(INSTALL_MARKER, "").strip().lower() == "cloudrun":
        return {
            "computed": "운영자 Cloud Run 서버에서 집계(DuckDB, 운영자 PC에서 적재한 DB)",
            "citation": CITATION_SERVER,
            "note": LOCAL_NOTE_SERVER,
        }
    return {"computed": "사용자 PC 로컬 집계(DuckDB)", "citation": CITATION, "note": LOCAL_NOTE}


def _public_dataset(ds: dict[str, Any]) -> dict[str, Any]:
    warnings = json.loads(ds["warnings"]) if ds.get("warnings") else []
    return {
        "dataset_id": ds["dataset_id"],
        "survey": ds["survey"],
        "part": ds["part"] or None,
        "year": ds["year"],
        "rows": ds["row_count"],
        "weight_variable": ds["weight_var"],
        "codebook_file": ds["codebook_file"],
        "data_file": ds["data_file"],
        "loaded_at": ds["loaded_at"],
        "warnings": warnings or None,
    }


def _resolve_var(variables: list[VarInfo], text: str) -> VarInfo:
    raw = str(text or "").strip()
    if not raw:
        raise LocalDataError("변수 이름이 비어 있습니다.")
    want = raw.casefold()
    squashed = _squash(raw)
    usable = [v for v in variables if v.column is not None]
    for rule in (
        lambda v: v.name.casefold() == want,
        lambda v: _squash(v.label) == squashed,
        lambda v: squashed and squashed in _squash(v.label),
        lambda v: squashed and _squash(v.name).startswith(squashed),
    ):
        hits = [v for v in usable if rule(v)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            names = ", ".join(f"{v.name}({v.label})" for v in hits[:10])
            raise LocalDataError(f"'{raw}'에 해당하는 변수가 여러 개입니다: {names}. 변수명(name)으로 정확히 지정하세요.")
    if any(v.name.casefold() == want for v in variables):
        raise LocalDataError(f"변수 '{raw}'는 항목정의서에는 있지만 데이터파일에 없습니다.")
    raise LocalDataError(
        f"'{raw}' 변수를 찾지 못했습니다. describe_local_dataset(dataset_id, keyword)로 변수명을 확인하세요."
    )


def _looks_numeric(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


_NONRESPONSE = re.compile(r"모름|무응답|응답\s*거절|거절|해당\s*(?:사항\s*)?없음|비해당")


def _codes_to_exclude(var: VarInfo, values: Any) -> list[str]:
    """뺄 코드. 코드표에 없는 번호도 받는다(예: 국민여행조사 만족도의 9)."""
    out: list[str] = []
    for raw in values if isinstance(values, (list, tuple, set)) else [values]:
        code = norm_code(raw)
        if code is not None and code not in var.codes and _looks_numeric(code):
            out.append(code)
        else:
            out.extend(_match_codes(var, raw))
    return list(dict.fromkeys(out))


def _match_codes(var: VarInfo, values: Any) -> list[str]:
    vals = values if isinstance(values, (list, tuple, set)) else [values]
    out: list[str] = []
    for raw in vals:
        code = norm_code(raw)
        if code is None:
            continue
        if code in var.codes:
            out.append(code)
            continue
        if not var.codes:
            # 코드형 변수인데 코드표가 없으면 '민간단체' 같은 이름을 코드로 바꿀 수 없다.
            # 그대로 비교하면 '응답이 없다'는 엉뚱한 결과가 나오므로 분명히 알린다.
            if var.coded and not _looks_numeric(code):
                raise LocalDataError(
                    f"{var.name}({var.label})은 코드형 변수지만 항목정의서에서 코드표를 찾지 못해 "
                    f"'{raw}' 같은 이름으로 거를 수 없습니다. 코드 숫자로 지정하세요. "
                    f"어떤 코드가 있는지는 query_local_dataset(dataset_id, target='{var.name}')로 분포를 보면 알 수 있습니다."
                )
            out.append(code)
            continue
        squashed = _squash(str(raw))
        exact = [c for c, lab in var.codes.items() if _squash(lab) == squashed]
        hits = exact or [c for c, lab in var.codes.items() if squashed and squashed in _squash(lab)]
        if len(hits) == 1:
            out.append(hits[0])
            continue
        listing = ", ".join(
            f"{c}={lab}" for c, lab in sorted(var.codes.items(), key=lambda kv: _code_sort_key(kv[0]))[:CODES_INLINE_LIMIT]
        )
        if hits:
            raise LocalDataError(f"'{raw}'에 해당하는 {var.name} 코드가 여러 개입니다. 코드로 지정하세요: {listing}")
        raise LocalDataError(f"{var.name}({var.label})에 '{raw}' 코드가 없습니다. 쓸 수 있는 코드: {listing}")
    if not out:
        raise LocalDataError(f"{var.name}에 넣을 값이 비어 있습니다.")
    return list(dict.fromkeys(out))


def _group_key_info(values: tuple[Any, ...], gvs: list[VarInfo]) -> dict[str, Any]:
    return {
        g.name: {"code": v, "label": g.codes.get(v) if v is not None else "(무응답)"}
        for g, v in zip(gvs, values, strict=True)
    }


def _shape_distribution(rows: list[tuple], k: int, gvs: list[VarInfo], tv: VarInfo) -> list[dict[str, Any]]:
    groups: dict[tuple, list[tuple]] = defaultdict(list)
    for r in rows:
        groups[tuple(r[:k])].append(r[k:])
    out = []
    for key in sorted(groups, key=lambda g: tuple(_code_sort_key(x) for x in g)):
        cats = groups[key]
        total_w = sum(float(c[1] or 0) for c in cats)
        total_n = sum(int(c[2]) for c in cats)
        categories = []
        for code, wsum, n in sorted(cats, key=lambda c: _code_sort_key(c[0])):
            categories.append({
                "code": code,
                "label": tv.codes.get(code),
                "percent": round(float(wsum) / total_w * 100, 2) if total_w else None,
                "n": int(n),
                "weighted_sum": round(float(wsum), 4),
            })
        item: dict[str, Any] = {"n": total_n, "categories": categories}
        if k:
            item = {"group": _group_key_info(key, gvs), **item}
        if total_n < SMALL_N:
            item["small_sample"] = True
        out.append(item)
    return out


def _shape_numeric(rows: list[tuple], k: int, gvs: list[VarInfo], stat: str) -> list[dict[str, Any]]:
    out = []
    for r in sorted(rows, key=lambda row: tuple(_code_sort_key(x) for x in row[:k])):
        mean, total, n, lo, hi = r[k:]
        if not n:
            continue
        item: dict[str, Any] = {"n": int(n), "min": lo, "max": hi}
        if stat == "mean":
            item["mean"] = round(float(mean), 4) if mean is not None else None
        else:
            item["sum"] = round(float(total), 4) if total is not None else None
        if k:
            item = {"group": _group_key_info(tuple(r[:k]), gvs), **item}
        if int(n) < SMALL_N:
            item["small_sample"] = True
        out.append(item)
    return out
