"""데이터파일(txt)의 인코딩·구분자·머리글을 알아내고, DuckDB가 읽을 수 있게 UTF-8로 옮긴다.

- 인코딩: UTF-8(BOM 포함) → CP949 순으로 시험한다. 정부 배포 txt는 CP949인 경우가 많다.
- 구분자: 탭·쉼표·세로줄·세미콜론 중 앞쪽 줄들에서 개수가 일정한 것. 없으면 공백 여러 칸으로 나뉜 표로 본다.
- 머리글: 첫 줄의 값 절반 이상이 항목정의서의 변수명이면 머리글로 본다.
  머리글이 없고 열 수가 항목정의서 변수 수와 같으면 항목정의서 순서대로 이름을 붙인다.
  첫 줄이 이름처럼 보이는데 항목정의서 변수명(예: 번호 서식의 V1…)과 맞지 않고 열 수가 같으면,
  그 줄은 머리글로 건너뛰고 항목정의서 순서대로 이름을 붙인다(외래관광객조사 2018, 2026-12-18).
"""

from __future__ import annotations

import codecs
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SAMPLE_BYTES = 256 * 1024
SAMPLE_LINES = 30
DELIMS = ["\t", ",", "|", ";"]
WHITESPACE = "whitespace"


class DataFileError(Exception):
    """데이터파일을 해석하지 못했을 때."""


@dataclass
class DataLayout:
    encoding: str
    delimiter: str  # 실제 문자 또는 'whitespace'
    has_header: bool
    columns: list[str]
    warnings: list[str] = field(default_factory=list)
    rename: bool = False  # 머리글은 건너뛰되 열 이름은 columns(항목정의서 순서)로 붙인다

    @property
    def delimiter_label(self) -> str:
        return {"\t": "탭", ",": "쉼표", "|": "세로줄(|)", ";": "세미콜론", WHITESPACE: "공백"}.get(
            self.delimiter, repr(self.delimiter)
        )


def detect_encoding(head: bytes) -> str:
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    for enc in ("utf-8", "cp949"):
        try:
            codecs.getincrementaldecoder(enc)().decode(head, final=False)
            return enc
        except UnicodeDecodeError:
            continue
    return "cp949"  # 마지막 수단: 읽을 수 없는 글자는 대체 문자로


def _split(line: str, delim: str) -> list[str]:
    if delim == WHITESPACE:
        return line.split()
    return next(csv.reader([line], delimiter=delim))


def detect_delimiter(lines: list[str]) -> str:
    best: tuple[float, str] | None = None
    for d in DELIMS:
        counts = [len(_split(line, d)) for line in lines]
        if not counts:
            continue
        mode, freq = Counter(counts).most_common(1)[0]
        if mode < 2:
            continue
        score = freq / len(counts)
        if score >= 0.9 and (best is None or score > best[0]):
            best = (score, d)
            if score == 1.0:
                break
    if best:
        return best[1]
    counts = [len(line.split()) for line in lines]
    mode, freq = Counter(counts).most_common(1)[0]
    if mode >= 2 and freq / len(counts) >= 0.9:
        return WHITESPACE
    raise DataFileError("데이터파일의 구분자(탭·쉼표 등)를 알아내지 못했습니다. 열 개수가 줄마다 다릅니다.")


def _dedupe(names: list[str]) -> list[str]:
    seen: Counter[str] = Counter()
    out = []
    for n in names:
        n = n or "col"
        seen[n.casefold()] += 1
        out.append(n if seen[n.casefold()] == 1 else f"{n}_{seen[n.casefold()]}")
    return out


_NAME_TOKEN = re.compile(r"^[A-Za-z_가-힣][\w가-힣.]*$")
_NUM_TOKEN = re.compile(r"^-?\d+(\.\d+)?$")


def _looks_like_header(first: list[str], rest: list[str], delim: str | None = None) -> bool:
    """첫 줄이 거의 모두 이름(Q1, WT …)이고, 다음 줄들에는 숫자가 많으면 머리글로 본다."""
    filled = [t for t in first if t]
    if not filled or len(filled) < 0.9 * len(first):
        return False
    if sum(1 for t in filled if _NAME_TOKEN.fullmatch(t)) < 0.9 * len(filled):
        return False
    if not rest:
        return False
    sample = [t.strip().strip('"') for t in re.split(r"[\t,|;]", rest[0]) if t.strip()]
    return bool(sample) and sum(1 for t in sample if _NUM_TOKEN.fullmatch(t)) >= 0.5 * len(sample)


def sniff(path: Path, var_names: list[str]) -> DataLayout:
    try:
        with path.open("rb") as f:
            head = f.read(SAMPLE_BYTES)
    except OSError as e:
        raise DataFileError(f"데이터파일을 열지 못했습니다({type(e).__name__}).") from None
    if not head.strip():
        raise DataFileError("데이터파일이 비어 있습니다.")
    encoding = detect_encoding(head)
    text = codecs.getincrementaldecoder(encoding)(errors="replace").decode(head, final=False)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(head) == SAMPLE_BYTES and len(lines) > 1:
        lines = lines[:-1]  # 잘렸을 수 있는 마지막 줄 제외
    lines = lines[:SAMPLE_LINES]
    if not lines:
        raise DataFileError("데이터파일에서 읽을 수 있는 줄을 찾지 못했습니다.")

    delim = detect_delimiter(lines)
    first = [t.strip().strip('"') for t in _split(lines[0], delim)]
    known = {v.casefold() for v in var_names}
    hits = sum(1 for t in first if t.casefold() in known)
    warnings: list[str] = []

    if first and hits / len(first) >= 0.5:
        columns = _dedupe(first)
        unknown_cols = [c for c in first if c.strip() and c.casefold() not in known]
        if unknown_cols:
            warnings.append(
                f"항목정의서에 없는 열 {len(unknown_cols)}개: {', '.join(unknown_cols[:10])}"
                + (" 외" if len(unknown_cols) > 10 else "")
            )
        missing = len(known - {c.casefold() for c in first})
        if missing:
            warnings.append(f"항목정의서에는 있지만 데이터파일에 없는 변수 {missing}개")
        return DataLayout(encoding, delim, True, columns, warnings)

    ncols = len(first)
    if ncols == len(var_names) and _looks_like_header(first, lines[1:]):
        shown = ", ".join(first[:5])
        warnings.append(
            f"데이터파일 첫 줄({shown} …)은 머리글이지만 항목정의서 변수명과 달라, 그 줄을 건너뛰고 항목정의서 순서대로 열 이름을 붙였습니다."
        )
        return DataLayout(encoding, delim, True, _dedupe(list(var_names)), warnings, rename=True)
    if ncols == len(var_names):
        warnings.append("데이터파일에 머리글이 없어 항목정의서 순서대로 열 이름을 붙였습니다.")
        return DataLayout(encoding, delim, False, _dedupe(list(var_names)), warnings)
    raise DataFileError(
        f"데이터파일 첫 줄이 변수명과 맞지 않고, 열 수({ncols})도 항목정의서 변수 수({len(var_names)})와 다릅니다. "
        "항목정의서와 데이터파일이 같은 조사·연도의 짝인지 확인해 주세요."
    )


def transcode(path: Path, layout: DataLayout, out_path: Path, chunk_chars: int = 1 << 20) -> None:
    """DuckDB가 읽을 수 있게 UTF-8로 옮긴다. 공백 구분 파일은 탭 구분으로 바꾼다."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    multi_space = re.compile(r"[ \t]+")
    # newline=None(기본값): \r\n·\r을 \n으로 바꿔 읽는다(덩어리 경계에서도 안전).
    with path.open("r", encoding=layout.encoding, errors="replace") as src, out_path.open(
        "w", encoding="utf-8", newline="\n"
    ) as dst:
        if layout.delimiter == WHITESPACE:
            for line in src:
                if line.strip():
                    dst.write(multi_space.sub("\t", line.strip()) + "\n")
        else:
            while True:
                block = src.read(chunk_chars)
                if not block:
                    break
                dst.write(block)


def duckdb_delimiter(layout: DataLayout) -> str:
    return "\t" if layout.delimiter == WHITESPACE else layout.delimiter


# 테스트·디버그용: 작은 텍스트를 바로 읽는다
def read_small(text: str, delim: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text), delimiter=delim))
