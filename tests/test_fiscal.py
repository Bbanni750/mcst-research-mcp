"""열린재정(재정정보공개시스템) 클라이언트·도구 테스트 — 인터넷 없이 가짜 응답·가짜 명세 목록으로 검사한다.

응답 예시는 2026-12-18 실제 응답의 구조를 흉내 낸 가짜 값이다(실제 수치 아님).
"""

import json

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import config, ext_tools, fiscal, server
from mcst_stat_mcp.extbase import ExternalApiError
from mcst_stat_mcp.fiscal import FiscalClient

FAKE_KEY = "FISCALTESTKEY0123456789ABCDEF"

FAKE_CATALOG = {
    "built": "2026-12-18",
    "count": 3,
    "datasets": [
        {"service": "OPFI156", "name": "재정수입구조(본예산총수입기준)", "description": "회계별 세목별 수입구조",
         "category": "중앙정부>주요재정통계>재정수입>총수입", "group": "주요재정통계 - 재정수입", "org": "한국재정정보원",
         "license": "출처표시+변경금지", "daily_limit": 1000, "url": "https://openapi.openfiscaldata.go.kr/OPFI156",
         "page": "https://www.openfiscaldata.go.kr/op/ko/sd/UOPKOSDA01?odtId=X1",
         "params": [{"name": "ACNT_YR", "required": True, "description": "회계연도"}],
         "fields": [{"id": "ACNT_YR", "name": "회계연도", "description": "회계연도"},
                    {"id": "SUM_NASS_TREV_BDG_AMT", "name": "총수입", "description": "총수입"}],
         "example": {"ACNT_YR": "2010"}},
        {"service": "ExpenditureBudgetInit5", "name": "세출/지출 예산편성 현황(총액)", "description": "소관별 세출 예산",
         "category": "중앙정부>상세재정통계>예산>세출", "group": "예산", "org": "기획재정부", "license": "출처표시",
         "page": "https://www.openfiscaldata.go.kr/op/ko/sd/UOPKOSDA01?odtId=X2",
         "params": [{"name": "FSCL_YY", "required": True, "description": "회계연도"},
                    {"name": "OFFC_NM", "required": False, "description": "소관명"}],
         "fields": [{"id": "OFFC_NM", "name": "소관명", "description": "소관명"},
                    {"id": "Y_YY_DFN_MEDI_KCUR_AMT", "name": "", "description": "당해년도 국회확정 금액(천원)"}],
         "example": {}},
        {"service": "OPFI001", "name": "국가채무 추이", "description": "국가채무",
         "category": "중앙정부>주요재정통계>국가채무", "group": "국가채무", "org": "기획재정부", "license": "",
         "page": "p3", "params": [], "fields": [], "example": {}},
    ],
}


@pytest.fixture
def fake_catalog(monkeypatch):
    monkeypatch.setattr(fiscal, "catalog", lambda: FAKE_CATALOG)


@pytest.fixture
def no_keys(monkeypatch, tmp_path):
    for name in ("OPENFISCAL_API_KEY", "MCST_API_KEY", "MCST_INSTALL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_env_file", lambda: None)
    ext_tools.set_ext_client("openfiscal", None)
    yield
    ext_tools.set_ext_client("openfiscal", None)


class Server:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        return self.responses.pop(0)


async def _nosleep(_s):
    return None


def client(srv) -> FiscalClient:
    return FiscalClient(FAKE_KEY, transport=httpx2.MockTransport(srv), sleep=_nosleep)


def wrapped(obj, status=201):
    """열린재정처럼 JSON을 문자열로 한 번 더 감싼 본문."""
    return httpx2.Response(status, text=json.dumps(json.dumps(obj, ensure_ascii=False), ensure_ascii=False),
                           headers={"content-type": "text/html;charset=UTF-8"})


def ok_body(service, rows, total):
    return {service: [{"head": [{"list_total_count": total},
                                {"RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다."}}]},
                      {"row": rows}]}


# ---- 설정 ----

def test_key_from_url(monkeypatch, no_keys):
    monkeypatch.setenv("OPENFISCAL_API_KEY", f"https://openapi.openfiscaldata.go.kr/OPFI156?Key={FAKE_KEY}&Type=json")
    assert config.external_key("openfiscal") == FAKE_KEY


# ---- 클라이언트 ----

@pytest.mark.anyio
async def test_double_encoded_201_and_url():
    srv = Server(wrapped(ok_body("OPFI156", [{"ACNT_YR": "2024", "SUM_NASS_TREV_BDG_AMT": 92.3}], 9)))
    async with client(srv) as c:
        data = await c.fetch("OPFI156", {"ACNT_YR": "2024"}, 1, 100)
    assert data == {"rows": [{"ACNT_YR": "2024", "SUM_NASS_TREV_BDG_AMT": 92.3}], "total": 9}
    url = srv.requests[0].url
    assert url.path == "/OPFI156"
    assert url.params["Key"] == FAKE_KEY and url.params["Type"] == "json"
    assert url.params["pIndex"] == "1" and url.params["pSize"] == "100" and url.params["ACNT_YR"] == "2024"


@pytest.mark.anyio
async def test_errors_explained_and_no_data():
    srv = Server(
        wrapped({"RESULT": {"CODE": "ERROR-290", "MESSAGE": "\"인증키가 유효하지 않습니다.\\n…\""}}),
        wrapped({"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}),
        httpx2.Response(200, text="<html>error</html>"),
    )
    async with client(srv) as c:
        with pytest.raises(ExternalApiError) as e:
            await c.fetch("OPFI156", {"ACNT_YR": "2024"}, 1, 10)
        assert e.value.code == "ERROR-290" and "OPENFISCAL_API_KEY" in str(e.value)
        assert FAKE_KEY not in str(e.value)
        assert await c.fetch("OPFI156", {"ACNT_YR": "1900"}, 1, 10) == {"rows": [], "total": 0}
        with pytest.raises(ExternalApiError) as e:
            await c.fetch("OPFI156", {"ACNT_YR": "2023"}, 1, 10)
        assert e.value.code == "FORMAT"


# ---- 명세 목록 ----

def test_search_ranks_name_first(fake_catalog):
    hits = [d["service"] for _, d in fiscal.search("세출 예산")]
    assert hits == ["ExpenditureBudgetInit5"]
    assert [d["service"] for _, d in fiscal.search(None, "주요재정통계")] == ["OPFI001", "OPFI156"]
    assert fiscal.search("없는말") == []
    assert fiscal.find_service("opfi156")["name"].startswith("재정수입구조")
    assert fiscal.category_tree() == {"중앙정부 > 상세재정통계 > 예산": 1, "중앙정부 > 주요재정통계 > 국가채무": 1,
                                      "중앙정부 > 주요재정통계 > 재정수입": 1}


def test_real_catalog_is_packaged():
    fiscal.catalog.cache_clear()
    cat = fiscal.catalog()
    assert cat["count"] == len(cat["datasets"]) > 100
    for d in cat["datasets"]:
        assert d["service"] and "://openapi.openfiscaldata.go.kr/" in d["url"]  # 몇 개는 http로 적혀 있음(클라이언트는 https)
        assert all(p["name"] for p in d["params"])


# ---- 도구 ----

class FakeFiscal:
    def __init__(self, rows, total=None):
        self.rows = rows
        self.total = total if total is not None else len(rows)
        self.calls = []

    async def fetch(self, service, params, page, size):
        self.calls.append((service, dict(params), page, size))
        return {"rows": [dict(r) for r in self.rows], "total": self.total}


async def call(name, args=None):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args or {})


@pytest.mark.anyio
async def test_fiscal_tools_registered_readonly():
    async with Client(server.mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    for n in ("fiscal_search", "fiscal_describe", "fiscal_get_data"):
        assert tools[n].description and tools[n].annotations.read_only_hint is True


@pytest.mark.anyio
async def test_search_and_describe_without_key(fake_catalog, no_keys):
    r = await call("fiscal_search", {})
    assert not r.is_error, r.content[0].text
    assert r.structured_content["total_datasets"] == 3
    r = await call("fiscal_search", {"keyword": "수입구조"})
    d = r.structured_content
    assert d["datasets"][0]["service"] == "OPFI156" and d["datasets"][0]["required_params"] == ["ACNT_YR"]
    r = await call("fiscal_search", {"keyword": "문화체육관광부 세출 예산"})
    d = r.structured_content
    assert [x["service"] for x in d["datasets"]] == ["ExpenditureBudgetInit5"]
    assert d["ignored_words"] == ["문화체육관광부"] and "OFFC_NM" in d["note"]
    assert d["datasets"][0]["optional_params"] == {"OFFC_NM": "소관명"}
    r = await call("fiscal_describe", {"service": "OPFI156"})
    d = r.structured_content
    assert d["params"] == [{"name": "ACNT_YR", "required": True, "description": "회계연도", "example": "2010"}]
    assert "변경금지" in d["source"]["license_note"] and d["source"]["link"].endswith("X1")
    r = await call("fiscal_describe", {"service": "NOPE"})
    assert r.is_error and "fiscal_search" in r.content[0].text


@pytest.mark.anyio
async def test_get_data_validates_and_labels(fake_catalog, no_keys):
    fake = FakeFiscal([{"OFFC_NM": "문화체육관광부", "Y_YY_DFN_MEDI_KCUR_AMT": 123}], total=250)
    ext_tools.set_ext_client("openfiscal", fake)
    r = await call("fiscal_get_data", {"service": "ExpenditureBudgetInit5", "params": {"OFFC_NM": "문화체육관광부"}})
    assert r.is_error and "FSCL_YY" in r.content[0].text
    r = await call("fiscal_get_data", {"service": "ExpenditureBudgetInit5", "params": {"YEAR": "2024"}})
    assert r.is_error and "YEAR" in r.content[0].text
    assert fake.calls == []
    r = await call("fiscal_get_data", {"service": "ExpenditureBudgetInit5", "rows": 100, "page": 2,
                                       "params": {"fscl_yy": 2025, "OFFC_NM": "문화체육관광부", "Key": "ignored"}})
    assert not r.is_error, r.content[0].text
    d = r.structured_content
    assert fake.calls == [("ExpenditureBudgetInit5", {"FSCL_YY": "2025", "OFFC_NM": "문화체육관광부"}, 2, 100)]
    assert d["fields"] == {"OFFC_NM": "소관명", "Y_YY_DFN_MEDI_KCUR_AMT": "당해년도 국회확정 금액(천원)"}
    assert d["total_count"] == 250 and "101~101" in d["note"]
    assert d["source"]["citation"].startswith("출처: 열린재정")


@pytest.mark.anyio
async def test_get_data_needs_key(fake_catalog, no_keys):
    r = await call("fiscal_get_data", {"service": "OPFI156", "params": {"ACNT_YR": "2024"}})
    assert r.is_error and "OPENFISCAL_API_KEY" in r.content[0].text


@pytest.mark.anyio
async def test_key_guide_lists_openfiscal(no_keys):
    overview = await ext_tools.key_overview(False)
    assert overview["openfiscal"]["key_status"] == "missing"
    assert overview["openfiscal"]["apply_link"] == fiscal.KEY_URL
