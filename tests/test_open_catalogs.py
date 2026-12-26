"""통합 찾기, 한국은행 전체 통계, 열린국회정보 전체 자료 — 가짜 키와 지어낸 값만 쓴다."""

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import assembly, catalogs, ecos, econ_tools, ext_tools, server
from mcst_stat_mcp.local.store import LocalStore

KEY = "OPENTESTKEY0123456789"
CLASSES = {"ecos": ecos.EcosClient, "assembly": assembly.AssemblyClient}


async def call(tool, args, name=None, handler=None):
    async def no_wait(_):
        return None

    if name:
        ext_tools.set_ext_client(name, CLASSES[name](KEY, transport=httpx2.MockTransport(handler), sleep=no_wait))
    try:
        async with Client(server.mcp) as c:
            return await c.call_tool(tool, args)
    finally:
        if name:
            ext_tools.set_ext_client(name, None)


def item(grp, name, code, label, cycle="M", span=("202001", "202412")):
    return {"GRP_CODE": grp, "GRP_NAME": name, "ITEM_CODE": code, "ITEM_NAME": label, "P_ITEM_NAME": None, "UNIT_NAME": None, "CYCLE": cycle, "START_TIME": span[0], "END_TIME": span[1]}


ITEMS = [item("Group1", "CSI코드", "FMA", "현재생활형편"), item("Group1", "CSI코드", "FMB", "여행비지출전망"), item("Group1", "CSI코드", "FMC", "교양오락비지출전망"),
         item("Group2", "분류", "99988", "전체"), item("Group2", "분류", "A", "40세 미만"), item("Group1", "CSI코드", "FMA", "현재생활형편", "A", ("2020", "2024"))]
SEEN = []


def bank(request):
    parts = request.url.path.split("/")
    SEEN.append(parts)
    kind, first, last = parts[2], int(parts[6]), int(parts[7])
    if kind == "StatisticItemList":
        rows = ITEMS
    else:
        want = parts[12:]
        rows = [{"TIME": t, "ITEM_CODE1": a, "ITEM_NAME1": a, "ITEM_CODE2": b, "ITEM_NAME2": b, "DATA_VALUE": v, "UNIT_NAME": None}
                for t in ("202401", "202402") for a in ("FMA", "FMB", "FMC") for b, v in (("99988", "98"), ("A", "-")) if all(w in ("?", "%3F", x) for w, x in zip(want, (a, b), strict=False))]
    if not rows:
        return httpx2.Response(200, json={"RESULT": {"CODE": "INFO-200", "MESSAGE": "없음"}})
    return httpx2.Response(200, json={kind: {"list_total_count": len(rows), "row": rows[first - 1:last]}})


def test_catalogs_are_whole_and_unique():
    e = catalogs.entries()
    ids = [(x["provider"], x["id"]) for x in e if x["id"]]
    assert len(ids) == len(set(ids)) and len(e) > 11_000
    assert all(x["name"] and x["tool"] for x in e)
    assert len(ecos.catalog()["tables"]) > 600 and ecos.find("901y009")["name"] == "소비자물가지수"
    a = catalogs.assembly_catalog()
    assert len(a["datasets"]) == a["listed"] and all(d["fields"] and d["page"] for d in a["datasets"])


@pytest.mark.anyio
async def test_every_suggested_tool_accepts_its_arguments():
    async with Client(server.mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    for e in catalogs.entries():
        assert set(e["args"]) <= set(tools[e["tool"]].input_schema.get("properties", {})), e["name"]


@pytest.mark.anyio
async def test_find_datasets(tmp_path, monkeypatch):
    def none():
        raise RuntimeError("없음")

    monkeypatch.setattr(server, "get_local_store", none)
    r = (await call("find_datasets", {"keyword": "소비자물가"})).structured_content
    assert "한국은행 경제통계" in {g["provider"] for g in r["results"]} and "원천데이터는 읽지 못해" in r["note"]
    r = (await call("find_datasets", {"keyword": "관람", "provider": "문화셈터", "limit": 3})).structured_content
    assert [g["provider"] for g in r["results"]] == ["문화셈터 공표 통계표"] and len(r["results"][0]["datasets"]) == 3 and "지난 분류" in r["note"]
    more = (await call("find_datasets", {"keyword": "관람", "provider": "문화셈터", "include_old": True})).structured_content
    assert more["matched"] > r["matched"]
    r = (await call("find_datasets", {"keyword": "소비자물가 쿵쾅거리는"})).structured_content
    assert "모두 들어 있는 자료는 없어 1개" in r["note"]
    r = (await call("find_datasets", {"keyword": "연령별 독서"})).structured_content
    assert all("독서" in str(d) for g in r["results"] for d in g["datasets"]) and "이름에 없어도" in r["note"]
    r = (await call("find_datasets", {"keyword": "쿵쾅거리는"})).structured_content
    assert r["matched"] == 0 and "짧은 말" in r["note"]
    r = (await call("find_datasets", {})).structured_content
    assert r["providers"]["열린국회정보"] == 281 and r["total"] == sum(r["providers"].values())
    assert (await call("find_datasets", {"keyword": "관람", "provider": "없는곳"})).is_error


@pytest.mark.anyio
async def test_econ_get_data_filters_by_name_and_group():
    SEEN.clear()
    r = (await call("econ_get_data", {"table": "511Y002", "items": ["여행비지출전망", "전체"], "cycle": "월", "start": "2024-01", "end": "2024-02"}, "ecos", bank)).structured_content
    assert [(x["period"], x["item1"], x["value"]) for x in r["rows"]] == [("202401", "FMB", 98), ("202402", "FMB", 98)]
    assert SEEN[-1][8:] == ["511Y002", "M", "202401", "202402", "FMB", "99988"]
    assert KEY not in str(r) and r["source"]["citation"].startswith("출처: 한국은행") and r["attribution"]
    # 한 기준에서 둘을 고르면 받은 뒤에 거르고, 숫자가 아닌 값은 비운다
    r = (await call("econ_get_data", {"table": "511Y002", "items": ["FMA", "FMB", "40세 미만"], "cycle": "M", "start": "2024", "end": "2024"}, "ecos", bank)).structured_content
    assert r["matched"] == 4 and {x["item1"] for x in r["rows"]} == {"FMA", "FMB"} and all(x["value"] is None for x in r["rows"])


@pytest.mark.anyio
async def test_econ_errors_help():
    for args, text in (({"table": "소비자물가"}, "901Y009"), ({"table": "511Y002", "items": ["없는항목"]}, "econ_describe"), ({"table": "511Y002", "cycle": "분기"}, "있는 주기: 연, 월"),
                       ({"table": "511Y002", "cycle": "월", "start": "2024-13"}, "202401"), ({"table": "511Y002", "cycle": "월", "start": "2024-05", "end": "2024-01"}, "늦습니다")):
        r = await call("econ_get_data", args, "ecos", bank)
        assert r.is_error and text in r.content[0].text, args


@pytest.mark.anyio
async def test_econ_empty_table_is_explained():
    def empty(request):
        return httpx2.Response(200, json={"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}})

    r = (await call("econ_describe", {"table": "903Y205"}, "ecos", empty)).structured_content
    assert r["groups"] == [] and "자료를 주지 않습니다" in r["next_step"]
    e = await call("econ_get_data", {"table": "903Y205"}, "ecos", empty)
    assert e.is_error and "자료를 주지 않습니다" in e.content[0].text


@pytest.mark.anyio
async def test_ecos_waits_longer_and_stops_in_time():
    clock = [0.0]

    def slow(request):  # 한 쪽에 40초 걸리는 큰 표
        clock[0] += 40
        first = int(request.url.path.split("/")[6])
        return httpx2.Response(200, json={"StatisticSearch": {"list_total_count": 5000, "row": [{"TIME": str(first + n)} for n in range(1000)]}})

    c = ecos.EcosClient(KEY, transport=httpx2.MockTransport(slow), min_interval=0, monotonic=lambda: clock[0])
    assert c._http.timeout.read == 90
    got = await c.data("503Y001", "A", "2024", "2025", [])
    assert len(got["rows"]) == 2000 and got["total"] == 5000  # 60초를 넘긴 둘째 쪽에서 멈춤
    await c.aclose()


def test_period():
    p = econ_tools.period
    assert [p("2024", "Q"), p("2024", "Q", True), p("2024년 3분기", "Q"), p("2024-02-03", "D"), p("2024 하반기", "S"), p("2024-02", "D", True), p("2024", "M", True)] == ["2024Q1", "2024Q4", "2024Q3", "20240203", "2024S2", "20240231", "202412"]


def house(rows, service):
    def h(request):
        n, i = int(request.url.params["pSize"]), int(request.url.params["pIndex"])
        return httpx2.Response(200, json={service: [{"head": [{"list_total_count": len(rows)}, {"RESULT": {"CODE": "INFO-000", "MESSAGE": "정상"}}]}, {"row": rows[(i - 1) * n: i * n]}]})

    return h


@pytest.mark.anyio
async def test_assembly_get_data():
    s = "nepjpxkkabqiqpbvk"  # 정당 및 교섭단체 의석수 현황
    rows = [{"POLY_GROUP_NM": f"가상{n % 2}교섭단체", "POLY_NM": f"가상{n}당", "N3": str(n)} for n in range(1500)]
    r = (await call("assembly_get_data", {"service": s, "params": {"poly_nm": "가상7당"}, "rows": 5}, "assembly", house(rows, s))).structured_content
    assert "거르지 않았을 수" in r["cautions"][0] and r["matched"] == 1500 and r["fields"]["POLY_NM"] == "정당명"
    r = (await call("assembly_get_data", {"service": s, "where": {"POLY_NM": "가상1499당"}}, "assembly", house(rows, s))).structured_content
    assert r["matched"] == 1 and "cautions" not in r and "열린국회정보(국회사무처)" in r["source"]["citation"]
    for args, text in (({"service": s, "params": {"없음": 1}}, "없는 요청인자"), ({"service": s, "where": {"없음": 1}}, "where에 없는"), ({"service": "의석수"}, s)):
        e = await call("assembly_get_data", args, "assembly", house(rows, s))
        assert e.is_error and text in e.content[0].text
    need = next(d for d in catalogs.assembly_catalog()["datasets"] if any(p["required"] for p in d["params"]))
    e = await call("assembly_get_data", {"service": need["id"]}, "assembly", house([], need["id"]))
    assert e.is_error and "필수 요청인자가 빠졌습니다" in e.content[0].text


@pytest.mark.anyio
async def test_term_is_written_the_way_each_dataset_wants():
    asked = {}
    for service, name, want in (("VCONFPHCONFLIST", "ERACO", "제22대"), ("ncocpgfiaoituanbr", "AGE", "22")):
        def h(request, service=service):
            asked.update(request.url.params)
            return house([], service)(request)

        await call("assembly_get_data", {"service": service, "params": {name: "제22대" if want == "22" else 22}}, "assembly", h)
        assert asked[name] == want


def test_no_local_file_means_no_variables(tmp_path):
    from mcst_stat_mcp.config import LocalSettings

    fields = LocalSettings.__dataclass_fields__
    s = LocalSettings(**{k: tmp_path / "x.duckdb" if k == "db_path" else tmp_path for k in fields})
    assert LocalStore(s).find_variables(["여가"]) == {"matched": 0, "datasets": []}
