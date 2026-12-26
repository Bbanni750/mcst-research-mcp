"""스캔본 문예연감(yearbook_scan). 자료는 모두 가짜다."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from mcp import Client
from openpyxl import Workbook

from mcst_stat_mcp import server, yearbook_scan as ys

ROOT = Path(__file__).resolve().parents[1]


def excel(path, title="가짜 발레의 밤", flag=""):
    wb = Workbook()
    a = wb.active
    a.title = "안내"
    a.append(["정확도(표본): 칸 9/10개"])
    w = wb.create_sheet("무용_공연")
    w.append(["목록", "쪽", "일시(공연횟수)", "공연명", "장소", "내용", "부문", "확인할 칸", "처음 읽은 날짜"])
    w.append(["지역별 춤공연-울산·경남", 1207, "5.3-4(2)", title, "가짜문회센터 대극장", "<봄>, <여름>", "발레", "장소, 내용", "53-4(2)"])
    w.append(["지역별 춤공연-서울", 1188, "12.9", "가짜 전통춤", "가짜국악원", None, "전통무용", None, None])
    w = wb.create_sheet("연극_연극 부문 시상")
    w.append(["목록", "쪽", "구분", "수상단체, 개인, 수상작", "확인할 칸", "처음 읽은 날짜"])
    w.append(["연극 부문 시상", 1185, "가짜상", "'=가짜 극단", "수상단체, 개인, 수상작", None])
    w = wb.create_sheet("문학_단행본")
    w.append(["목록", "쪽", "작가", "도서명(출판사, 월)", "확인할 칸", "처음 읽은 날짜"])
    w.append(["단행본-시집", 529, "가짜시인", "가짜 노래(가짜사 9월)", None, None])
    wb.save(path)
    return path


def loader():
    sp = importlib.util.spec_from_file_location("load_yearbook_scan", ROOT / "scripts" / "load_yearbook_scan.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


async def call(name, args):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args)


def test_read_excel(tmp_path):
    y, note, rows = ys.read_excel(excel(tmp_path / "가짜 2005년도판.xlsx"))
    R = [dict(zip(ys.COLUMNS, r)) for r in rows]
    assert y == 2005 and note.startswith("정확도") and len(R) == 4
    assert (R[0]["region"], R[0]["month"], R[0]["flagged"], R[0]["raw_date"]) == ("울산 경남", 5, "장소;내용", "53-4(2)")
    assert R[2]["flagged"] == "수상단체, 개인, 수상작" and json.loads(R[2]["cells"])["수상단체, 개인, 수상작"] == "=가짜 극단"  # 쉼표가 든 칸 이름, 엑셀 수식 막음 표시(')는 뗌
    assert R[3]["month"] == 9 and R[3]["region"] is None
    with pytest.raises(ValueError, match="해가 적혀"):
        ys.read_excel(excel(tmp_path / "가짜.xlsx"))


@pytest.mark.anyio
async def test_scan_search(tmp_path, monkeypatch):
    monkeypatch.setenv("MCST_DB_PATH", str(tmp_path / "local.duckdb"))
    r = await call("yearbook_scan_search", {"keyword": "발레"})
    assert r.is_error and "load_yearbook_scan" in r.content[0].text
    f = excel(tmp_path / "가짜 2005년도판.xlsx")
    m = loader()
    monkeypatch.setattr(sys, "argv", ["x", str(f)])
    assert m.main() == 0
    q = lambda **k: call("yearbook_scan_search", k)  # noqa: E731
    r = (await q(keyword="가짜 발레")).structured_content
    it = r["items"][0]
    assert r["matched"] == 1 and it["page"] == 1207 and it["check"] == ["장소", "내용"] and it["date_first_read"] == "53-4(2)" and "match" not in it
    assert any("글자 인식" in c for c in r["cautions"]) and "제2유형" in r["source"]["license_note"] and r["accuracy"]["2005"].startswith("정확도")
    r = (await q(venue="가짜문화센터")).structured_content  # 문회센터로 잘못 읽힌 것
    assert (r["matched_exact"], r["matched_similar"]) == (0, 1) and r["items"][0]["match"] == "비슷함"
    assert (await q(venue="인천문회센터")).structured_content["matched"] == 0  # 모양이 다른 이름은 비슷한 것으로 넣지 않는다
    assert (await q(venue="가짜문화센터", similar=False)).structured_content["matched"] == 0
    assert (await q(keyword="가짜문화원")).structured_content["matched"] == 0  # 자신 있게 읽은 칸뿐인 줄(가짜국악원)은 비슷한 것으로 넣지 않는다
    assert (await q(region="경남")).structured_content["matched"] == 1 and (await q(month=9)).structured_content["items"][0]["field"] == "문학"
    r = (await q(count_by="field")).structured_content
    assert {x["field"]: x["lines"] for x in r["rows"]} == {"무용": 2, "연극": 1, "문학": 1}
    assert (await q(keyword="' OR 1=1 --")).structured_content["matched"] == 0
    for bad in ({"keyword": "??"}, {"field": "영화"}, {"count_by": "title"}, {"month": 13}, {"year": 1999}, {"region": "없는곳"}):
        assert (await q(**bad)).is_error, bad
    excel(f, title="고친 발레의 밤")  # 엑셀을 고쳐 다시 넣으면 그 해만 바뀐다
    assert m.main() == 0
    r = (await q(keyword="고친")).structured_content
    assert r["matched"] == 1 and (await q()).structured_content["matched"] == 4


def test_deploy_copies_scan():
    assert "yearbook_scan.duckdb" in (ROOT / "scripts" / "deploy_cloudrun.py").read_text("utf-8")
