"""열린국회정보 의안 클라이언트·도구 테스트 — 인터넷 없이 가짜 응답으로 검사한다.

응답 예시는 2026-12-22 실제 응답의 구조를 흉내 낸 가짜 의안이다.
"""

import json
from datetime import date
from pathlib import Path

import httpx2
import pytest
from mcp import Client

from mcst_stat_mcp import assembly, config, ext_tools, server
from mcst_stat_mcp.assembly import AssemblyClient
from mcst_stat_mcp.extbase import ExternalApiError

FAKE_KEY = "ASSEMBLYTESTKEY0123456789"


def bill(no, **over):
    r = {"ERACO": "제22대", "BILL_ID": f"PRC_{no}", "BILL_NO": str(no), "BILL_KND": "법률안", "BILL_NM": "가짜관광법안",
         "PPSR_KND": "의원", "PPSR_NM": "홍길동의원 등 10인", "PPSL_SESS": "400", "PPSL_DT": "2026-01-02",
         "JRCMIT_NM": "문화체육관광위원회", "JRCMIT_PROC_RSLT": None, "RGS_CONF_NM": " ", "RGS_CONF_RSLT": None,
         "LINK_URL": f"https://example.test/{no}", "PASSGUBN": "계류의안", "PROC_STAGE_CD": "소관위접수"}
    return {**r, **over}


def body(service, rows, total=None):
    return {service: [{"head": [{"list_total_count": len(rows) if total is None else total},
                                {"RESULT": {"CODE": "INFO-000", "MESSAGE": "정상"}}]}, {"row": rows}]}


def result(code):
    return {"RESULT": {"CODE": code, "MESSAGE": "설명"}}


class Server:
    def __init__(self, *bodies):
        self.bodies, self.requests = list(bodies), []

    def __call__(self, request):
        self.requests.append(request)
        b = self.bodies.pop(0)
        # 실제 서버처럼 text/html로 준다
        return httpx2.Response(200, text=b if isinstance(b, str) else json.dumps(b, ensure_ascii=False),
                               headers={"content-type": "text/html;charset=UTF-8"})


async def _nosleep(_s):
    return None


def client(srv):
    return AssemblyClient(FAKE_KEY, transport=httpx2.MockTransport(srv), sleep=_nosleep)


@pytest.fixture
def use(monkeypatch, tmp_path):
    for name in ("ASSEMBLY_API_KEY", "MCST_API_KEY", "MCST_INSTALL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_project_env_file", lambda: None)
    ext_tools.set_ext_client("assembly", None)

    def _use(*bodies):
        srv = Server(*bodies)
        ext_tools.set_ext_client("assembly", client(srv))
        return srv

    yield _use
    ext_tools.set_ext_client("assembly", None)


async def call(name, args):
    async with Client(server.mcp) as c:
        return await c.call_tool(name, args)


# ---- 클라이언트 ----

def test_term():
    assert [assembly.term_name(v) for v in (22, "22", "22대", "제22대", "제 22 대")] == ["제22대"] * 5
    for bad in ("", "스물둘", "0", "2024년"):
        with pytest.raises(ValueError):
            assembly.term_name(bad)
    assert assembly.current_term(date(2026, 12, 22)) == 22
    assert assembly.current_term(date(2028, 5, 29)) == 22 and assembly.current_term(date(2028, 5, 30)) == 23


@pytest.mark.anyio
async def test_request_and_errors():
    srv = Server(body("ALLBILL", [bill(1)]), result("INFO-200"), result("ERROR-290"), "<html>점검</html>")
    async with client(srv) as c:
        assert (await c.fetch("ALLBILL", {"BILL_NO": "1"}))["total"] == 1
        url = srv.requests[0].url
        assert url.path == "/portal/openapi/ALLBILL" and url.params["KEY"] == FAKE_KEY and url.params["Type"] == "json"
        assert await c.fetch("ALLBILL", {"BILL_NO": "2"}) == {"rows": [], "total": 0}
        with pytest.raises(ExternalApiError) as e:
            await c.fetch("ALLBILL", {"BILL_NO": "3"})
        assert e.value.code == "ERROR-290" and "ASSEMBLY_API_KEY" in str(e.value) and FAKE_KEY not in str(e.value)
        with pytest.raises(ExternalApiError) as e:
            await c.fetch("ALLBILL", {"BILL_NO": "4"})
        assert e.value.code == "FORMAT"


# ---- bill_search ----

@pytest.mark.anyio
async def test_search_params_and_paging(use):
    srv = use(body("ALLBILLV2", [bill(1), bill(2)], 5))
    r = await call("bill_search", {"bill_name": " 관광 ", "term": 21, "proposed": "20260102", "rows": 2})
    d = r.structured_content
    p = srv.requests[0].url.params
    assert p["ERACO"] == "제21대" and p["BILL_NM"] == "관광" and p["PPSL_DT"] == "2026-01-02" and p["pSize"] == "2"
    assert "JRCMIT_NM" not in p
    assert d["matched"] == 5 and [b["bill_no"] for b in d["bills"]] == ["1", "2"] and "page=2" in d["note"]
    assert "열린국회정보" in d["source"]["citation"] and "비공식" in d["source"]["notice"]
    assert FAKE_KEY not in json.dumps(d, ensure_ascii=False)


@pytest.mark.anyio
async def test_status_filtered_here_not_sent(use):
    done = dict(PASSGUBN="처리의안", RGS_CONF_RSLT="대안반영폐기")
    srv = use(body("ALLBILLV2", [bill(1), bill(2, **done), bill(3, **done), bill(4, **done)], 1500))
    d = (await call("bill_search", {"status": "처리", "rows": 2, "page": 2})).structured_content
    p = srv.requests[0].url.params
    assert p["pSize"] == "1000" and p["pIndex"] == "1" and "PASSGUBN" not in p
    assert d["matched"] == 3 and [b["bill_no"] for b in d["bills"]] == ["4"]
    assert "전체 건수가 아닙니다" in d["note"] and "단순 부결" in d["note"]


@pytest.mark.anyio
async def test_identical_rows_removed(use):
    use(body("ALLBILLV2", [bill(1), bill(1), bill(2)]))
    d = (await call("bill_search", {"term": "16"})).structured_content
    assert [b["bill_no"] for b in d["bills"]] == ["1", "2"] and "1개 겹쳐" in d["note"]


@pytest.mark.anyio
async def test_search_empty_and_bad_input(use):
    srv = use(result("INFO-200"))
    d = (await call("bill_search", {"bill_name": "관광 진흥"})).structured_content
    assert d["matched"] == 0 and d["bills"] == [] and "띄어쓰기" in d["note"]
    for bad, word in (({"status": "통과"}, "status"), ({"proposed": "작년"}, "proposed"), ({"term": "이십이"}, "term")):
        r = await call("bill_search", bad)
        assert r.is_error and word in r.content[0].text
    assert len(srv.requests) == 1  # 잘못된 입력은 호출하지 않는다


# ---- bill_detail ----

@pytest.mark.anyio
async def test_detail_joins_two_versions(use):
    v1 = {k: v for k, v in bill(2200002).items() if k not in ("PASSGUBN", "PROC_STAGE_CD")}
    v2 = bill(2200002, PASSGUBN="처리의안", PROC_STAGE_CD="공포", JRCMIT_CMMT_DT="2026-01-05", RGS_RSLN_DT="2026-02-01",
              RGS_CONF_RSLT="원안가결", PROM_DT="2026-03-01", PROM_NO="12345", PDF_URL1="https://example.test/a.pdf")
    srv = use(body("ALLBILL", [v1, v1]), body("ALLBILLV2", [v2]))
    d = (await call("bill_detail", {"bill_no": "2200002"})).structured_content
    assert srv.requests[1].url.params["ERACO"] == "제22대"
    assert [t["step"] for t in d["timeline"]] == ["접수(제안)", "소관위원회", "본회의", "공포"]
    assert d["timeline"][2] == {"step": "본회의", "decided": "2026-02-01", "result": "원안가결"}
    assert d["stage"] == "공포" and d["documents"] == {"committee_report_pdf": "https://example.test/a.pdf"}
    assert d["source"]["link"] == "https://example.test/2200002" and "note" not in d


@pytest.mark.anyio
async def test_detail_without_v2(use):
    use(body("ALLBILL", [bill(2200002)]), result("INFO-200"))
    d = (await call("bill_detail", {"bill_no": "2200002"})).structured_content
    assert d["bill_no"] == "2200002" and "받지 못했습니다" in d["note"]


@pytest.mark.anyio
async def test_detail_not_found_or_bad_number(use):
    use(result("INFO-200"))
    r = await call("bill_detail", {"bill_no": "2299999"})
    assert r.is_error and "찾지 못했습니다" in r.content[0].text
    r = await call("bill_detail", {"bill_no": "관광진흥법"})
    assert r.is_error and "숫자로 된 의안번호" in r.content[0].text


# ---- 키 안내·확장 설정 ----

@pytest.mark.anyio
async def test_missing_key_and_guide(use):
    r = await call("bill_search", {})
    assert r.is_error and "ASSEMBLY_API_KEY" in r.content[0].text
    d = (await call("get_api_key_guide", {"check": False})).structured_content
    assert d["other_apis"]["assembly"]["key_status"] == "missing"


def test_manifest_matches():
    m = json.loads((Path(__file__).parents[1] / "manifest.json").read_text(encoding="utf-8"))
    assert m["server"]["mcp_config"]["env"]["ASSEMBLY_API_KEY"] == "${user_config.assembly_api_key}"
    assert m["user_config"]["assembly_api_key"]["title"] == ext_tools.API_BOX["ASSEMBLY_API_KEY"]
    assert {"bill_search", "bill_detail"} <= {t["name"] for t in m["tools"]}
