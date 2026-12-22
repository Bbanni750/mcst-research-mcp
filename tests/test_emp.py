"""EIS 고용행정통계 클라이언트·도구 테스트 — 인터넷 없이 가짜 응답·가짜 클라이언트로 검사한다.

응답 예시는 2026-12-18·22 실제 응답의 구조를 흉내 낸 가짜 값이다(실제 수치 아님).
"""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import emp, emp_tools, ext_tools, server
from mcst_stat_mcp.emp import EmpClient
from mcst_stat_mcp.extbase import ExternalApiError


def xml_body(rows: list[dict], total: int) -> bytes:
    items = "".join("<rqst>" + "".join(f"<{k}>{v}</{k}>" for k, v in r.items()) + "</rqst>" for r in rows)
    text = (f'<?xml version="1.0" encoding="EUC-KR"?>\n<rqstApi><bgnPage>1</bgnPage><display>9999</display>'
            f"<rqst-cnt>{total}</rqst-cnt><rqst-list>{items}</rqst-list></rqstApi>")
    return text.encode("cp949")


def resp(body: bytes) -> httpx2.Response:
    return httpx2.Response(200, content=body, headers={"content-type": "text/xml; charset=EUC-KR"})


class Server:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        return self.responses.pop(0)


async def _nosleep(_s):
    return None


def client(srv) -> EmpClient:
    return EmpClient(transport=httpx2.MockTransport(srv), sleep=_nosleep)


# ---- 클라이언트 ----

@pytest.mark.anyio
async def test_sums_rows_pages_and_no_key_param(monkeypatch):
    monkeypatch.setattr(emp, "PAGE_SIZE", 2)
    row = {"ctpvCdNm": "서울특별시", "rsdAreaCdNm": "서울특별시 종로구", "uepsRqutNmpr": "1", "uepsPyntNmpr1": "2",
           "uepsPyntCt": "2", "uepsPmam": "1500000"}
    srv = Server(resp(xml_body([row, row], 3)), resp(xml_body([row], 3)))
    async with client(srv) as c:
        d = await c.summed("OPIC", "11110", "202610", "1", "04")
    assert d["complete"] and d["total"] == 3 and d["rows"] == 3
    assert d["sums"] == {"uepsRqutNmpr": 3, "uepsPyntNmpr1": 6, "uepsPyntCt": 6, "uepsPmam": 4500000}
    q = srv.requests[0].url.params
    assert srv.requests[0].url.path == "/opi/uepsApi.do"
    assert q["apiSecd"] == "OPIC" and q["rsdAreaCd"] == "11110" and q["rernSecd"] == "XML" and q["bgnPage"] == "1"
    assert "" not in q and "key" not in {k.lower() for k in q}
    assert srv.requests[1].url.params["bgnPage"] == "2"


@pytest.mark.anyio
async def test_occupation_groups_and_error():
    rows = [
        {"wnetJsfcLrclCd": "600000", "wnetJsfcLrclCdNm": "영업·판매", "stdIndLrclCd": "z", "stdIndLrclCdNm": "해당없음",
         "newJoNmpr": "0", "valdJoNmpr": "0", "newJhntNmpr": "3", "empmCt": "1"},
        {"wnetJsfcLrclCd": "600000", "wnetJsfcLrclCdNm": "영업·판매", "stdIndLrclCd": "y", "stdIndLrclCdNm": "분류불능",
         "newJoNmpr": "0", "valdJoNmpr": "0", "newJhntNmpr": "2", "empmCt": "0"},
    ]
    err = '<?xml version="1.0" encoding="EUC-KR"?><baroone><error>NO_PARAM : 필수 파라미터를 입력하지 않았습니다.</error></baroone>>'
    srv = Server(resp(xml_body(rows, 2)), resp(err.encode("cp949")))
    async with client(srv) as c:
        d = await c.summed("OPIA", "11110", "202610", "M", "04")
        assert d["groups"]["occupation"] == [{"code": "600000", "name": "영업·판매", "newJoNmpr": 0, "valdJoNmpr": 0,
                                              "newJhntNmpr": 5, "empmCt": 1}]
        assert len(d["groups"]["industry"]) == 2
        with pytest.raises(ExternalApiError) as e:
            await c.summed("OPIA", "11110", "202609", "M", "04")
    assert e.value.code == "NO_PARAM" and "필수 요청값" in str(e.value)


# ---- 입력값 ----

def test_resolvers():
    opib, opia = emp.APIS["OPIB"], emp.APIS["OPIA"]
    assert emp_tools.resolve_region("종로구", opib)["code"] == "11110"
    assert emp_tools.resolve_region("11110", opib)["name"] == "서울특별시 종로구"
    assert emp_tools.resolve_region("서울 중구", opib)["code"] == "11140"
    with pytest.raises(Exception, match="여러 곳"):
        emp_tools.resolve_region("중구", opib)
    with pytest.raises(Exception, match="시·도 전체"):
        emp_tools.resolve_region("서울특별시", opib)
    with pytest.raises(Exception, match="찾지 못"):
        emp_tools.resolve_region("없는구", opib)
    assert emp_tools.resolve_sexes(None, opib) == ["1", "2", "Z"]
    assert emp_tools.resolve_sexes("여", opib) == ["2"]
    assert emp_tools.resolve_sexes("남", opia) == ["M"]
    assert emp_tools.resolve_ages("20대", opib) == ["03", "04"]
    assert emp_tools.resolve_ages("60세 이상", opib) == ["11", "12", "13"]
    assert emp_tools.resolve_ages("04, 05", opia) == ["04", "05"]
    assert emp_tools.resolve_ages("10대", opia) == ["01"]  # '19세이하'가 걸침
    assert len(emp_tools.resolve_ages(None, opib)) == 13
    with pytest.raises(Exception):
        emp_tools.resolve_ages("노인", opib)


# ---- 도구(가짜 클라이언트) ----

class FakeEmp:
    def __init__(self):
        self.calls = []

    async def summed(self, api, area, month, sex, age):
        self.calls.append((api, area, month, sex, age))
        measures = emp.APIS[api].measures
        total = 0 if month == "202611" else 1
        sums = dict.fromkeys(measures, total)
        if api == "OPIA":  # 실제 구조: 구인은 무관(N)+12에만, 구직·취업은 남·여+01~11에만
            opening, person = (sex, age) == ("N", "12"), sex in "MF" and age != "12"
            sums = {"newJoNmpr": 7 * opening, "valdJoNmpr": 9 * opening, "newJhntNmpr": 1 * person, "empmCt": 1 * person}
            sums = {m: v * total for m, v in sums.items()}
        groups = {g: [{"code": "1", "name": "가", **sums}] for g in emp.APIS[api].group_fields}
        return {"total": total, "rows": total, "complete": True, "sums": sums, "groups": groups}


@pytest.fixture
def fake():
    f = FakeEmp()
    ext_tools.set_ext_client("eis", f)
    yield f
    ext_tools.set_ext_client("eis", None)


async def call(name, args):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args)


@pytest.mark.anyio
async def test_emp_tools_registered_readonly():
    async with Client(server.mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    for n in ("emp_job_seeking", "emp_insured", "emp_unemployment_benefit"):
        assert "EIS 고용행정통계" in tools[n].description and tools[n].annotations.read_only_hint is True


@pytest.mark.anyio
async def test_all_sex_age_one_month_and_limit(fake):
    r = await call("emp_insured", {"region": "종로구", "start_month": "2026-10", "group_by": "sex"})
    assert not r.is_error, r.content[0].text
    d = r.structured_content
    assert len(fake.calls) == 3 * 13 and d["calls"] == 39
    assert d["totals"] == {"prtyIpnb": 39, "prtyAcqsNmpr": 39, "prtyFrftNmpr": 39}
    assert [(g["name"], g["prtyIpnb"]) for g in d["groups"]] == [("남자", 13), ("여자", 13), ("해당없음", 13)]
    assert d["source"]["citation"].startswith("출처: EIS 고용행정통계(고용노동부, 고용보험 피보험자")
    r = await call("emp_insured", {"region": "종로구", "start_month": "2026-09", "end_month": "2026-10"})
    assert r.is_error and "너무 많" in r.content[0].text


@pytest.mark.anyio
async def test_months_with_fixed_sex_age_and_missing_month(fake):
    r = await call("emp_unemployment_benefit", {"region": "11110", "start_month": "2026-09", "end_month": "2026-11",
                                                "sex": "여", "age": "30대", "group_by": "month"})
    d = r.structured_content
    assert not r.is_error, r.content[0].text
    assert {c[3] for c in fake.calls} == {"2"} and {c[4] for c in fake.calls} == {"04", "05"}
    assert [g["code"] for g in d["groups"]] == ["2026-09", "2026-10", "2026-11"]
    assert "2026-11 자료가 없습니다" in d["note"]


@pytest.mark.anyio
async def test_job_seeking_occupation_group(fake):
    r = await call("emp_job_seeking", {"region": "종로구", "sex": "남", "age": "04", "group_by": "occupation"})
    d = r.structured_content
    assert not r.is_error, r.content[0].text
    assert d["groups"] == [{"code": "1", "name": "가", "newJoNmpr": None, "valdJoNmpr": None, "newJhntNmpr": 1, "empmCt": 1}]
    r = await call("emp_insured", {"region": "종로구", "group_by": "occupation"})
    assert r.is_error and "group_by" in r.content[0].text


@pytest.mark.anyio
async def test_job_seeking_all_includes_openings(fake):
    r = await call("emp_job_seeking", {"region": "종로구", "start_month": "2026-10"})
    d = r.structured_content
    assert not r.is_error, r.content[0].text
    combos = [(c[3], c[4]) for c in fake.calls]
    assert len(combos) == d["calls"] == 2 * 11 + 1 and combos.count(("N", "12")) == 1
    assert [c for c in combos if c[0] == "N"] == [("N", "12")]
    assert d["totals"] == {"newJoNmpr": 7, "valdJoNmpr": 9, "newJhntNmpr": 22, "empmCt": 22}
    assert d["age"] == "전체" and "note" not in d


@pytest.mark.anyio
@pytest.mark.parametrize("cond", [{"sex": "여"}, {"age": "30대"}, {"sex": "남", "age": "04"}])
async def test_job_seeking_openings_null_when_sex_or_age_fixed(fake, cond):
    r = await call("emp_job_seeking", {"region": "종로구", "start_month": "2026-10", **cond})
    d = r.structured_content
    assert not r.is_error, r.content[0].text
    assert all(c[3] != "N" for c in fake.calls)
    assert d["totals"]["newJoNmpr"] is None and d["totals"]["valdJoNmpr"] is None and d["totals"]["newJhntNmpr"] > 0
    assert "0명이라는 뜻이 아닙니다" in d["note"]


@pytest.mark.anyio
async def test_job_seeking_openings_only(fake):
    r = await call("emp_job_seeking", {"region": "종로구", "start_month": "2025-11", "end_month": "2026-10",
                                       "sex": "무관", "group_by": "month"})
    d = r.structured_content
    assert not r.is_error, r.content[0].text
    assert d["calls"] == 12 and {(c[3], c[4]) for c in fake.calls} == {("N", "12")}
    assert d["totals"] == {"newJoNmpr": 84, "valdJoNmpr": 108, "newJhntNmpr": None, "empmCt": None}
    assert len(d["groups"]) == 12 and d["age"] == ["무관"]
    r = await call("emp_job_seeking", {"region": "종로구", "sex": "무관", "age": "30대"})
    assert r.is_error and "연령으로 나뉘지 않습니다" in r.content[0].text


@pytest.mark.anyio
async def test_job_seeking_groups_with_openings(fake):
    r = await call("emp_job_seeking", {"region": "종로구", "start_month": "2026-10", "group_by": "sex"})
    rows = {g["name"]: g for g in r.structured_content["groups"]}
    assert rows["무관"]["newJoNmpr"] == 7 and rows["무관"]["newJhntNmpr"] is None
    assert rows["남자"]["newJoNmpr"] is None and rows["남자"]["newJhntNmpr"] == 11
    r = await call("emp_job_seeking", {"region": "종로구", "start_month": "2026-10", "group_by": "industry"})
    assert r.structured_content["groups"] == [{"code": "1", "name": "가", "newJoNmpr": 7, "valdJoNmpr": 9,
                                               "newJhntNmpr": 22, "empmCt": 22}]


@pytest.mark.anyio
async def test_job_seeking_warns_when_structure_changes(fake, monkeypatch):
    async def odd(api, area, month, sex, age):
        return {"total": 1, "rows": 1, "complete": True, "sums": dict.fromkeys(emp.APIS[api].measures, 1), "groups": {}}

    monkeypatch.setattr(fake, "summed", odd)
    r = await call("emp_job_seeking", {"region": "종로구", "start_month": "2026-10"})
    assert "구조가 바뀌었을 수" in r.structured_content["note"]
