"""한국문화예술위원회 『문예연감』 편람(엑셀) 읽기와 집계.

- 원자료: https://www.arko.or.kr/yearbook/ 의 연도별 편람 다운로드(2007년도판~). 공연·전시·문학 단행본이 한 줄에 한 건씩 들어 있다.
- 이용조건: 공공누리 제2유형(출처표시, 상업적 이용금지). 그래서 원자료를 배포본에 넣지 않고, 운영자가 내려받은 파일을 이 PC의 DB로만 만든다.
- 해마다 시트 이름과 머리글이 달라 머리글 이름으로 열을 찾는다. 2016년부터는 장르가 0/1 표시 열로 나뉘어 있다.
- 보고서의 공식 건수(OFFICIAL)와 맞춰 확인했다(2026-12-24). 해마다 다른 점(BREAKS)은 결과에 함께 알린다.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

SITE_URL = "https://www.arko.or.kr/yearbook/"
KINDS = ("공연", "전시", "단행본", "상", "행사", "학술행사", "번역도서")
COLUMNS = ("year", "field", "kind", "counted", "category", "genre", "genres", "subgenre", "title", "subtitle", "people", "start_date", "end_date", "days", "runs",
           "host", "region", "district", "venue", "hall", "operator", "event", "note", "file", "sheet", "row_no")
# 보고서 '분야별 문화예술 활동 건수' 표. 2010~2014년은 '2015 문예연감 주요지표', 2015년부터는 해마다의 보고서 총괄 <표 1>
_O = """2010 7727 13002 1632 6653 2706 1205 0
2011 7333 13881 2199 7421 3514 1286 0
2012 8142 13631 2100 7505 3552 1471 0
2013 8743 13235 1660 7529 3288 1490 0
2014 8639 13248 1601 8146 4018 1155 0
2015 9865 13207 1547 10190 5721 1330 1108
2016 11785 13260 1507 9907 6271 1398 1973
2017 12155 14619 1583 10576 6533 1340 2576
2018 13151 15192 1735 11333 7608 1270 2773
2019 13724 15256 1929 12219 9693 1540 3546
2020 14267 6379 645 4629 2424 517 874
2021 14887 13364 1435 9467 4870 1237 1551
2022 13999 16151 1941 12542 6708 1358 1832
2023 14720 16491 1956 13834 8706 1575 2339
2024 15024 17145 2098 14760 9316 1626 2473"""
OFFICIAL: dict[int, dict[str, int]] = {int(v[0]): dict(zip(("단행본", "전시", "국악", "양악", "연극", "무용", "혼합"), map(int, v[1:]))) for v in (x.split() for x in _O.splitlines())}
BREAKS = {
    "공연": "2015년에 조사 방식이 바뀌고 '혼합' 장르가 새로 생겨, 2014년까지와 2015년부터를 이어서 비교하면 안 됩니다. 2017년부터 같은 공연도 쉬는 기간이 31일을 넘으면 따로 셉니다.",
    "전시": "2013년까지는 '해외작가 국내전'이 합계에 따로 들어 있고 2014년부터는 개인전·단체전에 나뉘어 있습니다. 2015년에 조사 방식도 바뀌었습니다.",
    "단행본": "2015년부터 아동문학이 합계에 들어갑니다. 2014년까지와 이어서 비교하면 안 됩니다.",
}
REGIONS = {"서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천", "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종", "세종시": "세종",
           "경기도": "경기", "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
           "제주특별자치도": "제주", "제주도": "제주"}
SHORT = tuple(dict.fromkeys(REGIONS.values()))


def norm(h: Any) -> str:
    """머리글 비교용: 빈칸·괄호 안 설명을 없앤다."""
    return re.sub(r"\(.*?\)|[\s&·ㆍ]", "", str(h or "").replace("\xa0", ""))


def clean(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = re.sub(r"\s+", " ", re.sub(r"[\u200b-\u200f\ufeff]", "", str(v)).replace("\xa0", " ")).strip()
    return s if s and s not in ("-", "None") else None


def number(v: Any) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", str(v).replace(",", "")) if v is not None else None
    return float(m[0]) if m else None


def code(v: Any) -> str | None:
    """2022년도 편람의 '01-서울특별시', '01_서울특별시', '2-재공연'에서 앞 번호를 뗀다."""
    s = clean(v)
    return re.sub(r"^\d{1,2}\s*[-_]\s*(?=\D)", "", s) if s else None


def region(v: Any) -> str | None:
    s = (code(v) or "").replace(" ", "")
    s = REGIONS.get(s, s)
    return s if s in SHORT else next((r for r in SHORT if s.startswith(r) and len(s) <= 5), "기타" if s else None)


def as_date(v: Any, year: int) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and 20000 < v < 60000:  # 옛 엑셀의 날짜 숫자
        return date(1899, 12, 30) + timedelta(int(v))
    m = re.search(r"(\d{4}|'?\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})", str(v or ""))
    try:
        if m:
            y = int(m[1].strip("'"))
            return date(y if y > 99 else 2000 + y, int(m[2]), int(m[3]))
        m = re.search(r"(?<!\d)(\d{1,2})\s*[./]\s*(\d{1,2})(?!\d)", str(v or ""))
        return date(year, int(m[1]), int(m[2])) if m else None
    except ValueError:
        return None


def span(v: Any, year: int) -> tuple[date | None, date | None]:
    """'07.25-08.03' → (시작, 끝)"""
    if isinstance(v, (datetime, date)) or (isinstance(v, (int, float)) and v > 20000):
        d = as_date(v, year)
        return d, d
    p = [as_date(x, year) for x in re.split(r"\s*[~∼～\-–―]\s*(?=['\d])", str(v or "")) if x]
    p = [x for x in p if x]
    if not p:
        return None, None
    a, b = p[0], p[-1]
    return (a.replace(year=a.year - 1) if a > b and a.year == year and not (a.month == 2 and a.day == 29) else a), b


# 칸 이름 → 머리글 후보(앞에 있는 것부터)
FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("공연명1", "공연명", "전시명1", "전시회명", "전시제목", "서명", "도서명", "학술행사명", "행사명", "시상명", "시상명칭"),
    "subtitle": ("공연명2", "전시명2"), "people": ("단체명", "단체", "작가명/단체명", "작가명", "참여작가", "저자", "저자명", "작가", "수상자"),
    "start": ("시작일",), "end": ("종료일",), "when": ("일시", "전시기간", "일자", "시상일"), "days": ("공연기간", "전시기간"), "runs": ("공연횟수", "횟수", "회수"),
    "host": ("주최", "주최1", "출판사"), "region": ("지역1", "지역", "광역", "발행지역"), "district": ("지역2", "지역-세부"),
    "venue": ("등록공연장1", "공연장1", "공연장", "전시장1", "장소", "전시장소"), "venue2": ("미등록공연장1", "미등록공연장/공연시설외", "공연시설외기타장소", "공연시설외", "전시장외기타장소", "전시장외"),
    "hall": ("등록공연장2", "공연장2", "전시장2"), "operator": ("공연장운영주체", "전시장운영주체"), "event": ("페스티벌명/경연대회명", "페스티벌/경연대회명", "페스티발경연대회명", "페스티벌경연대회", "행사명/비고"),
    "note": ("비고", "비고1", "행사내용", "수상작", "내용"),
}
LIT = {"시": "시", "소설": "소설", "수필": "수필/산문", "수필,산문": "수필/산문", "수필/산문": "수필/산문", "평론": "평론/인문연구서", "평론,인문연구서": "평론/인문연구서", "평론/인문연구서": "평론/인문연구서",
       "희곡,시나리오": "희곡/시나리오", "희곡/시나리오": "희곡/시나리오", "희곡,시나리오,기타": "희곡/시나리오", "기타": "기타"}


def classify(sheet: str, file: str) -> dict[str, Any] | None:
    """시트 이름 → 무엇이 들어 있는지. 쓰지 않는 시트는 None."""
    s = re.sub(r"\s", "", sheet)
    f = "문학" if "문학" in file else "시각예술" if "시각" in file else "공연예술"
    if "GUIDE" in s or "소사" in s or "잡지" in s:
        return None
    if f == "공연예술":
        if "편람" in s:
            return dict(field=f, kind="공연", wide=True)
        m = re.fullmatch(r"(?:20\d\d|공연예술_)?(국악|양악|연극|무용|혼합)(?:공연)?", s)
        if m:
            return dict(field=f, kind="공연", genre=m[1])
    elif f == "시각예술":
        if "편람" in s:
            return dict(field=f, kind="전시", wide=True)
        if re.fullmatch(r"개인전-단체전", s):
            return dict(field=f, kind="전시", category="개인전·단체전")
        if m := re.fullmatch(r"(?:시각예술_전시_)?(개인|단체)(?:별)?전(?:시회)?", s):
            return dict(field=f, kind="전시", category=m[1] + "전")
        if re.search(r"(해외작가|외국작가)국내전|해외미술-국내전", s):
            return dict(field=f, kind="전시", category="해외작가 국내전")
    else:
        if s == "(문학)단행본":
            return dict(field=f, kind="단행본", wide=True)
        if m := re.fullmatch(r"단행본-(.+)", s):
            kid = "아동" in m[1]
            return dict(field=f, kind="단행본", category="아동문학" if kid else "번역문학" if "번역" in m[1] else "국내도서", genre=LIT.get(m[1]), counted=not kid)
        if m := re.search(r"국내도서_(.+)", s):
            return dict(field=f, kind="단행본", category="국내도서", genre=LIT.get(m[1]))
        if s in ("번역문학", "아동문학국내도서", "아동문학번역문학"):
            return dict(field=f, kind="단행본", category={"번역문학": "번역문학", "아동문학국내도서": "아동문학", "아동문학번역문학": "아동문학(번역)"}[s])
        if "번역도서" in s:
            return dict(field=f, kind="번역도서")
    if m := re.search(r"[_)](상|행사|전시행사|공연행사|학술행사)$", s):
        return dict(field=f, kind={"상": "상", "학술행사": "학술행사"}.get(m[1], "행사"))
    return None


def sheets(path: Path) -> Iterator[tuple[str, Iterator[tuple[Any, ...]]]]:
    if path.suffix.lower() == ".xls":
        import xlrd

        book = xlrd.open_workbook(str(path), on_demand=True)
        for name in book.sheet_names():
            sh = book.sheet_by_name(name)
            yield name, (tuple(sh.row_values(i)) for i in range(sh.nrows))
    else:
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets:
            yield ws.title, ws.iter_rows(values_only=True)


def _wide_heads(rows: list[tuple[Any, ...]]) -> tuple[int, list[str], dict[int, tuple[str, str]]]:
    """2016년부터의 여러 줄 머리글. (자료가 시작하는 줄, 칸 이름, 표시 열 → (묶음, 이름))"""
    first = next(i for i, r in enumerate(rows) if r and norm(r[0]) == "연번")
    start = next(i for i in range(first + 1, len(rows)) if rows[i][0] not in (None, ""))
    top = [norm(x) for x in rows[first]]
    flags: dict[int, tuple[str, str]] = {}
    group, mid = "", ""
    for c in range(len(top)):
        if top[c]:
            group, mid = {"대표장르": "소분류"}.get(top[c], top[c]), ""  # 2017년도 문학 편람은 장르 묶음 이름이 다르다
        sub = [norm(rows[i][c]) if c < len(rows[i]) else "" for i in range(first + 1, start)]
        if len(sub) == 2 and sub[0]:
            mid = sub[0]
        if sub and sub[-1] and group in ("대분류", "소분류", "세부장르"):
            flags[c] = (group + (":" + mid if group == "세부장르" else ""), sub[-1])
        elif not top[c] and sub and sub[-1]:  # 2020년판 전시는 뒤쪽 칸 이름이 둘째 줄에 있다
            top[c] = sub[-1]
    return start, top, flags


def parse(path: Path, year: int) -> list[tuple[Any, ...]]:
    out: list[tuple[Any, ...]] = []
    for name, it in sheets(path):
        k = classify(name, path.name)
        if not k:
            continue
        head: list[tuple[Any, ...]] = []
        for r in it:
            head.append(r)
            if len(head) == 8:
                break
        if not head:
            continue
        flags: dict[int, tuple[str, str]] = {}
        if k.get("wide"):
            start, names, flags = _wide_heads(head)
        else:
            known = {h for v in FIELDS.values() for h in v}
            first = max(range(min(4, len(head))), key=lambda i: sum(norm(x) in known for x in head[i]))
            start, names = first + 1, [norm(x) for x in head[first]]
        pos = {f: next((names.index(h) for h in hs if h in names), None) for f, hs in FIELDS.items()}
        if pos["event"] is None and k["kind"] in ("공연", "전시") and "행사명" in names:
            pos["event"] = names.index("행사명")
        cats = {h: names.index(h) for h in ("대분류", "중분류", "중분류1", "중분류2", "소분류", "소분류1", "소분류2", "장르", "장르1", "장르2", "구분") if h in names}

        def rows() -> Iterator[tuple[int, tuple[Any, ...]]]:
            yield from ((i + 1, head[i]) for i in range(start, len(head)))
            yield from enumerate(it, len(head) + 1)

        for no, r in rows():
            g = lambda f: r[pos[f]] if pos[f] is not None and pos[f] < len(r) else None  # noqa: B023,E731
            c = lambda h: clean(r[cats[h]]) if h in cats and cats[h] < len(r) else None  # noqa: B023,E731
            title = clean(g("title"))
            if not title and not clean(g("people")):
                continue
            genre, sub, cat = k.get("genre"), None, k.get("category")
            genres = genre
            if k.get("wide"):
                on = [(a, b) for i, (a, b) in flags.items() if i < len(r) and r[i] not in (None, "", 0, "0", " ")]
                gs = [b for a, b in on if a == "소분류"]
                pure = [b for b in gs if b != "혼합"]
                genre = "혼합" if "혼합" in gs or len(pure) > 1 else pure[0] if pure else None
                genres = ";".join(pure) or genre
                sub = ";".join(dict.fromkeys(b for a, b in on if a.startswith("세부장르") and b != "복합")) or None
                if k["kind"] == "단행본":
                    cat = " ".join(x for x in (code(c("대분류")), code(c("중분류1") or c("중분류"))) if x) or None
                else:
                    raw = code(c("중분류"))
                    cat = {"공연": {"1": "창작초연", "2": "재공연"}, "전시": {"1": "개인전", "2": "단체전"}}[k["kind"]].get(raw or "", raw)
            elif k["kind"] == "공연":
                if year >= 2015:
                    cat, sub = c("중분류"), c("소분류2")
                elif year == 2014:
                    cat, sub = c("소분류"), c("중분류")
                elif year >= 2008:
                    sub, cat = c("중분류"), c("소분류1") or c("소분류")
                else:
                    sub, cat = c("장르1") or c("장르"), c("장르2") or c("구분")
                sub = "뮤지컬" if sub and "뮤지컬" in sub else sub
            elif k["kind"] in ("전시", "번역도서"):
                genre = genres = c("소분류") or c("장르") or c("장르1")
                genre = genres = {"조각": "조소", "종합": "혼합"}.get(genre or "", genre)
            elif k["kind"] == "단행본" and not genre:
                genre = genres = LIT.get(re.sub(r"\s", "", c("장르") or ""), c("장르"))
            a, b = as_date(g("start"), year), as_date(g("end"), year)
            if not a and g("when") is not None:
                a, b = span(g("when"), year)
            days = number(g("days")) if pos["start"] is not None else None
            out.append((
                year, k["field"], k["kind"], k.get("counted", True), cat, genre, genres, sub, title or clean(g("people")), clean(g("subtitle")), clean(g("people")), a, b or a,
                days if days is not None and days < 5000 else (float((b - a).days + 1) if a and b and b >= a else None), number(g("runs")), clean(g("host")), region(g("region")), clean(g("district")),
                clean(g("venue")) or clean(g("venue2")), clean(g("hall")), code(g("operator")), clean(g("event")), clean(g("note")), path.name, name.strip(), no))
    return out


def files(root: Path) -> list[tuple[Path, int]]:
    """편람 엑셀과 대상 연도. 폴더 이름의 '(2024년도판)'을 따른다."""
    out = []
    for p in sorted(root.rglob("*.xls*")):
        m = re.search(r"\((\d{4})년도", p.parent.name) or re.search(r"\((\d{4})년도", p.name)
        if m and not p.name.startswith("~$"):
            out.append((p, int(m[1])))
    return out


def default_db() -> Path:
    """원천데이터 DB(MCST_DB_PATH)와 같은 폴더에 둔다."""
    import os

    from .config import default_app_dir

    own = os.environ.get("MCST_DB_PATH", "").strip()
    return (Path(own).parent if own and not own.startswith("${") else default_app_dir()) / "yearbook.duckdb"
