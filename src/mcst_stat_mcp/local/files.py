"""데이터 폴더에서 MDSS 파일을 찾아 항목정의서와 데이터파일을 짝짓는다.

문화셈터 MDSS 파일 이름 예(2026-12-08 사이트에서 확인):
  1. 공연예술조사_공연시설(2024 기준)_항목정의서.xlsx
  1. 공연예술조사_공연시설(2024 기준)_데이터.txt
  국민여가활동조사_2019_항목정의서.xlsx_1622684687963.upload   ← 옛 파일은 원래 확장자 뒤에 숫자와 .upload가 붙음
이름 끝의 '_항목정의서'·'_데이터'를 떼어 낸 앞부분이 같으면 한 쌍으로 본다.
데이터셋 연도는 기준연도다: 이름에 '(2023기준)'·'(2024 기준)'이 있으면 그 연도를 쓰고,
'공연장_2024(2023기준)'의 2024(조사연도)는 survey_year로 따로 둔다. 공표 통계표의 연도도 기준연도다.
확장자를 믿지 않고 파일 앞부분 바이트로 엑셀인지 텍스트인지 판별한다.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .cautions import CAUTION_FILE

CODEBOOK_WORDS = ("항목정의서", "코드북", "codebook", "레이아웃", "layout")
DATA_WORDS = ("데이터파일", "데이터", "원자료", "rawdata", "data")
TEXT_EXTS = {".txt", ".csv", ".tsv", ".dat"}
EXCEL_EXTS = {".xlsx", ".xlsm", ".xls"}
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store", CAUTION_FILE.casefold()}

_UPLOAD_TAIL = re.compile(r"_\d{6,}\.upload$", re.IGNORECASE)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_BASIS_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*년?\s*기준")
# 앞 번호: '1. ', '2) ', '(1-1) ', '1-2. ' (2026-12-13 관광산업조사 2025 파일)
_LEADING_NO = re.compile(r"^\s*(?:\(\s*\d+(?:\s*-\s*\d+)*\s*\)|\d+(?:\s*-\s*\d+)*\s*[.)])\s*")
# 구분 이름에 넣지 않을 꼬리표: '_셈터', '_0708'(날짜), '_업로드용' 등
_NOISE_TOKENS = {"셈터", "업로드용", "최종", "최종본", "수정", "수정본", "공개용", "배포용", "final"}
_PAREN_WITH_YEAR = re.compile(r"\(\s*(?:19|20)\d{2}[^)]*\)")
_MARKER = re.compile(
    r"[\s_\-]*(" + "|".join(sorted({*CODEBOOK_WORDS, *DATA_WORDS}, key=len, reverse=True)) + r")[\s_\-]*",
    re.IGNORECASE,
)

XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0"


@dataclass(frozen=True)
class FoundFile:
    path: Path
    rel: str  # 데이터 폴더 기준 상대 경로(표시용)
    name: str  # .upload 꼬리를 뗀 파일 이름
    kind: str  # 'codebook' | 'data' | 'unknown'
    fmt: str  # 'xlsx' | 'xls' | 'text' | 'unknown'
    base: str  # 짝짓기 기준(종류 표시어·확장자 제거)
    size: int
    mtime: float


@dataclass
class FilePair:
    base: str
    survey: str
    part: str
    year: str | None  # 기준연도(이름에 '기준' 표시가 없으면 이름의 연도)
    codebook: FoundFile | None = None
    data: FoundFile | None = None
    extra: list[FoundFile] = field(default_factory=list)  # 같은 이름으로 두 개 이상 있을 때
    dataset_id: str = ""
    notes: list[str] = field(default_factory=list)  # 짝짓기 과정에서 알려 줄 점
    survey_year: str | None = None  # 조사연도(이름에 기준연도와 다른 연도가 있을 때)
    # 'basis'(이름의 'YYYY 기준') | 'name'(기준 표시 없이 이름의 연도) | 'survey'(이름의 연도가 조사연도, 기준연도 미상) | 'none'
    year_basis: str = "none"

    @property
    def complete(self) -> bool:
        return self.codebook is not None and self.data is not None


def clean_name(name: str) -> str:
    """'x.xlsx_1622684687963.upload' → 'x.xlsx'"""
    return _UPLOAD_TAIL.sub("", name)


def sniff_format(path: Path) -> str:
    try:
        with path.open("rb") as f:
            head = f.read(4096)
    except OSError:
        return "unknown"
    if head.startswith(XLSX_MAGIC):
        return "xlsx"
    if head.startswith(XLS_MAGIC):
        return "xls"
    if not head:
        return "unknown"
    if b"\x00" in head and not (head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff")):
        return "unknown"
    return "text"


def _kind_of(stem: str, ext: str, fmt: str) -> str:
    low = stem.casefold()
    if any(w.casefold() in low for w in CODEBOOK_WORDS):
        return "codebook"
    if any(w.casefold() in low for w in DATA_WORDS):
        return "data" if fmt == "text" else "unknown"
    if fmt == "text" and ext in TEXT_EXTS:
        return "data"
    if fmt in ("xlsx", "xls"):
        return "codebook"
    return "unknown"


def _base_of(stem: str) -> str:
    """이름에서 마지막 종류 표시어('_항목정의서', '_데이터' 등)를 떼어 낸다."""
    matches = list(_MARKER.finditer(stem))
    if matches:
        m = matches[-1]
        stem = stem[: m.start()] + ("_" if m.end() < len(stem) else "") + stem[m.end():]
    return re.sub(r"\s+", " ", stem).strip(" _-")


def _pair_key(base: str) -> str:
    return re.sub(r"[\s_\-]+", "", base).casefold()


def parse_years(text: str) -> tuple[str | None, str | None, str]:
    """이름의 연도 → (기준연도, 조사연도, 근거).

    '공연장_2024(2023기준)' → ('2023', '2024', 'basis'), '공연시설(2024 기준)' → ('2024', None, 'basis'),
    '공연장_2017' → ('2017', None, 'name'), 연도 없음 → (None, None, 'none')
    """
    years = _YEAR.findall(text)
    basis = _BASIS_YEAR.search(text)
    if basis:
        y = basis.group(1)
        others = [x for x in years if x != y]
        return y, (others[0] if others else None), "basis"
    if years:
        return years[0], None, "name"
    return None, None, "none"


def describe_base(base: str) -> tuple[str, str, str | None]:
    """'1. 공연예술조사_공연시설(2024 기준)' → ('공연예술조사', '공연시설', '2024'). 연도는 기준연도."""
    text = _LEADING_NO.sub("", base)
    year = parse_years(text)[0]
    tokens = [t.strip() for t in re.split(r"[_]+", text) if t.strip()]
    survey = tokens[0] if tokens else text
    survey = _PAREN_WITH_YEAR.sub("", survey).strip() or survey
    rest = []
    for t in tokens[1:]:
        t2 = _PAREN_WITH_YEAR.sub("", t).strip()
        if not t2 or _YEAR.fullmatch(t2) or t2.isdigit() or t2.casefold() in _NOISE_TOKENS:
            continue
        rest.append(t2)
    return survey, " ".join(rest), year


def make_dataset_id(survey: str, part: str, year: str | None) -> str:
    raw = "-".join(x for x in (survey, part, year) if x)
    raw = re.sub(r"[\s/\\]+", "_", raw)
    return re.sub(r"[^\w\-가-힣]", "", raw) or "dataset"


def scan_folder(root: Path) -> list[FoundFile]:
    """폴더 아래 파일을 모두 찾는다(하위 폴더 포함, 숨김·임시 파일 제외)."""
    found: list[FoundFile] = []
    if not root.is_dir():
        return found
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.name.casefold() in SKIP_NAMES or path.name.startswith((".", "~$")):
            continue
        if any(part.startswith(".") for part in path.relative_to(root).parts[:-1]):
            continue
        name = clean_name(path.name)
        stem, ext = (name.rsplit(".", 1) + [""])[:2] if "." in name else (name, "")
        ext = f".{ext.lower()}" if ext else ""
        if ext and ext not in TEXT_EXTS | EXCEL_EXTS:
            continue
        fmt = sniff_format(path)
        try:
            st = path.stat()
        except OSError:
            continue
        found.append(
            FoundFile(
                path=path,
                rel=str(path.relative_to(root)),
                name=name,
                kind=_kind_of(stem, ext, fmt),
                fmt=fmt,
                base=_base_of(stem),
                size=st.st_size,
                mtime=st.st_mtime,
            )
        )
    return found


def pair_files(files: list[FoundFile]) -> tuple[list[FilePair], list[FoundFile]]:
    """항목정의서와 데이터파일을 짝짓는다. (짝, 종류를 알 수 없는 파일)"""
    groups: dict[str, list[FoundFile]] = defaultdict(list)
    unknown: list[FoundFile] = []
    for f in files:
        if f.kind == "unknown":
            unknown.append(f)
        else:
            groups[_pair_key(f.base)].append(f)

    pairs: list[FilePair] = []
    for members in groups.values():
        base = members[0].base
        survey, part, year = describe_base(base)
        _, survey_year, basis = parse_years(_LEADING_NO.sub("", base))
        pair = FilePair(base=base, survey=survey, part=part, year=year, survey_year=survey_year, year_basis=basis)
        for f in members:
            slot = "codebook" if f.kind == "codebook" else "data"
            if getattr(pair, slot) is None:
                setattr(pair, slot, f)
            else:
                pair.extra.append(f)
        pairs.append(pair)

    pairs = _pair_leftovers_by_folder(pairs)
    _apply_folder_names(pairs)
    _settle_name_years(pairs)

    used: dict[str, int] = {}
    for pair in sorted(pairs, key=lambda p: (p.survey, p.part, p.year or p.survey_year or "", p.base)):
        label = pair.year if pair.year_basis != "survey" else f"{pair.survey_year}조사"
        did = make_dataset_id(pair.survey, pair.part, label)
        used[did] = used.get(did, 0) + 1
        pair.dataset_id = did if used[did] == 1 else f"{did}-{used[did]}"
    pairs.sort(key=lambda p: p.dataset_id)
    return pairs, unknown


# 폴더 이름 규칙: '조사명(구분)_조사연도' (예: '콘텐츠산업조사(게임-PC방)_2024', '광고산업조사(전체)_2019')
_FOLDER = re.compile(r"^\s*(?P<survey>[^()]+?)\s*\((?P<part>[^()]+)\)\s*_\s*(?P<year>(?:19|20)\d{2})\s*$")
_WHOLE_PARTS = {"전체", "전 체", "all", "total"}


def parse_folder_name(name: str) -> tuple[str, str, str] | None:
    """'콘텐츠산업조사(게임 - 제작 및 배급업체)_2023' → ('콘텐츠산업조사', '게임-제작 및 배급업체', '2023')."""
    m = _FOLDER.match(name)
    if not m:
        return None
    part = re.sub(r"\s*-\s*", "-", m.group("part")).strip()
    part = re.sub(r"\s+", " ", part)
    if part.casefold() in _WHOLE_PARTS:
        part = ""
    return m.group("survey").strip(), part, m.group("year")


def _apply_folder_names(pairs: list[FilePair]) -> None:
    """폴더 이름이 '조사명(구분)_조사연도' 꼴이면 조사·구분은 폴더 이름을 쓴다.

    MDSS 파일 이름은 해마다 달라서(2026-12-13 콘텐츠산업조사: '항목정의서_2023년 콘텐츠산업조사_게임_PC방_2022년 기준',
    '코드북_2024년 기준 콘텐츠산업조사(컴퓨터 게임방 운영업)') 이름만으로는 같은 조사·구분을 묶지 못한다.
    연도는 파일 이름의 '(YYYY 기준)'이 있으면 그것이 기준연도이고, 없으면 폴더의 연도를 조사연도로 본다
    (기준연도는 추측하지 않는다).
    """
    for p in pairs:
        f = p.codebook or p.data
        parsed = parse_folder_name(f.path.parent.name) if f else None
        if not parsed:
            continue
        p.survey, p.part, folder_year = parsed
        if p.year_basis == "basis":
            if not p.survey_year:
                p.survey_year = folder_year
            continue
        p.year, p.survey_year, p.year_basis = None, folder_year, "survey"
        p.notes.append(
            f"파일 이름에 '(YYYY 기준)' 표시가 없어 폴더 이름의 {folder_year}를 조사연도로 보았습니다. "
            "기준연도는 비워 두었습니다. 공표 통계표와 비교할 때는 기준연도를 확인하세요."
        )


def _settle_name_years(pairs: list[FilePair]) -> None:
    """'기준' 표시 없이 이름에 연도만 있는 파일의 연도 뜻을 정한다.

    같은 조사·구분의 다른 파일이 '2018(2017기준)'처럼 조사연도 + 기준연도로 이름을 붙였다면,
    표시 없는 '공연장_2017'의 2017도 조사연도로 본다(2026-12-12 실제 파일: 공연장 2017 항목정의서에
    '객석수(2017년조사)'). 기준연도는 추측하지 않고 비워 두며, dataset_id에는 '2017조사'를 쓴다.
    그런 파일이 없으면 이름의 연도를 그대로 쓰되 확인 안내를 붙인다.
    """
    with_basis = {(p.survey, p.part) for p in pairs if p.year_basis == "basis"}
    for p in pairs:
        if p.year_basis != "name":
            continue
        if (p.survey, p.part) in with_basis:
            p.survey_year, p.year, p.year_basis = p.year, None, "survey"
            p.notes.append(
                f"같은 조사·구분의 다른 파일은 '(YYYY 기준)'을 쓰므로, 이 파일 이름의 {p.survey_year}는 조사연도로 보았습니다. "
                "기준연도는 파일 이름으로 알 수 없어 비워 두었습니다. 공표 통계표와 비교할 때는 기준연도를 확인하세요."
            )
        else:
            p.notes.append(
                f"파일 이름에 '(YYYY 기준)' 표시가 없어 이름의 연도 {p.year}를 데이터셋 연도로 썼습니다. "
                "공표 통계표와 비교할 때는 이 연도가 기준연도인지(조사연도가 아닌지) 확인하세요."
            )


def _pair_leftovers_by_folder(pairs: list[FilePair]) -> list[FilePair]:
    """이름으로 짝을 못 지은 파일을 폴더 단위로 묶는다.

    한 폴더에 짝 없는 항목정의서가 1개, 짝 없는 데이터파일이 1개만 있으면 같은 데이터셋으로 본다.
    예(2026-12-09 실제 파일): '공연예술조사_공연장_2024(2023기준)_항목정의서.xlsx' +
    '공연예술조사_공연장_2024(2023기준)_공연장.txt' — 데이터파일 이름에 '_데이터'가 없다.
    둘 이상이면 어느 것끼리 짝인지 알 수 없으므로 그대로 둔다.
    """
    by_folder: dict[Path, list[FilePair]] = defaultdict(list)
    for p in pairs:
        if p.complete or p.extra:
            continue
        f = p.codebook or p.data
        if f is not None:
            by_folder[f.path.parent].append(p)

    merged_away: set[int] = set()
    for members in by_folder.values():
        cbs = [p for p in members if p.codebook is not None]
        dts = [p for p in members if p.data is not None]
        if len(cbs) != 1 or len(dts) != 1:
            continue
        cb_pair, dt_pair = cbs[0], dts[0]
        cb_pair.data = dt_pair.data
        cb_pair.notes.append(
            f"파일 이름이 달라 같은 폴더의 파일끼리 짝지었습니다: {cb_pair.codebook.rel} + {dt_pair.data.rel}. "
            "다른 짝이면 파일을 서로 다른 폴더에 넣어 주세요."
        )
        merged_away.add(id(dt_pair))
    return [p for p in pairs if id(p) not in merged_away]


def fingerprint(path: Path, chunk: int = 1 << 20) -> str:
    """파일 크기 + 앞뒤 1MB의 해시. 큰 파일도 빠르게 바뀜 여부를 알 수 있다."""
    size = path.stat().st_size
    h = hashlib.sha256(str(size).encode())
    with path.open("rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(size - chunk, chunk))
            h.update(f.read(chunk))
    return h.hexdigest()[:32]
