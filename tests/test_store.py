"""함께 쓰는 저장소(시범)의 안전 규칙"""
import gzip
import json
import os
from datetime import date, timedelta

import httpx2
import pytest

from mcst_stat_mcp import store
from mcst_stat_mcp.kobis import KobisClient
from mcst_stat_mcp.subsidy import BY_ITEM, SubsidyClient
from mcst_stat_mcp.tourstat import TourStatClient

T = date(2026, 12, 30)
KEY = "SECRETKEY123456"
ROW = {"YM": "202501"}


def xml(n=1, total=None):
    items = "".join(f"<item><ym>202501</ym><num>{i + 1}</num></item>" for i in range(n))
    return f"<response><header><resultCode>0000</resultCode></header><body><items>{items}</items><totalCount>{n if total is None else total}</totalCount></body></response>"


def client(tmp_path, monkeypatch, answer, cls=TourStatClient, on=True):
    monkeypatch.setenv(store.ENV, str(tmp_path / "s")) if on else monkeypatch.setenv(store.ENV, "off")
    calls = []

    def handle(req):
        calls.append(req)
        r = answer(len(calls))
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, httpx2.Response) else httpx2.Response(200, text=r)

    return cls(KEY, transport=httpx2.MockTransport(handle), min_interval=0), calls


def files(tmp_path):
    return sorted((tmp_path / "s").glob("*")) if (tmp_path / "s").exists() else []


def age(tmp_path, days):
    for p in files(tmp_path):
        e = json.loads(gzip.decompress(p.read_bytes()))
        e["saved"] = str(date.today() - timedelta(days))
        p.write_bytes(gzip.compress(json.dumps(e).encode()))


@pytest.mark.parametrize("provider,path,params,want", [
    ("출입국관광통계", "x", {"YM": "202501"}, 30), ("출입국관광통계", "x", {"YM": "202611"}, 1), ("출입국관광통계", "x", {"YM": "나쁨"}, None),
    ("국고보조금", BY_ITEM, {"bsnsyear": "2025"}, 30), ("국고보조금", BY_ITEM, {"bsnsyear": "2026"}, 1),
    ("국고보조금", "T_OPD_PBNS", {"bsnsyear": "2025"}, None), ("KOBIS", "x", {"YM": "202501"}, None), ("KOPIS", "x", {"YM": "202501"}, None),
    ("공공데이터포털", "1360000/AsosDalyInfoService/getWthrDataList", {"endDt": "20241231"}, 30), ("공공데이터포털", "국민연금", {"endDt": "20241231"}, None),
])
def test_only_allowed_data_is_kept(provider, path, params, want):
    assert store.keep_days(provider, path, params, T) == want


@pytest.mark.anyio
async def test_off_by_default(tmp_path, monkeypatch):
    c, _ = client(tmp_path, monkeypatch, lambda n: xml(), on=False)
    await c.fetch_all("op", ROW)
    assert c._store is None and not files(tmp_path)


@pytest.mark.anyio
async def test_another_program_reads_what_one_saved(tmp_path, monkeypatch):
    a, _ = client(tmp_path, monkeypatch, lambda n: xml(3))
    first = await a.fetch_all("op", ROW)
    b, calls = client(tmp_path, monkeypatch, lambda n: xml(9))
    with store.used() as seen:
        assert await b.fetch_all("op", ROW) == first
    assert not calls and seen == [(date.today(), False)]
    assert KEY.encode() not in gzip.decompress(files(tmp_path)[0].read_bytes())


@pytest.mark.anyio
async def test_empty_partial_and_error_are_not_kept(tmp_path, monkeypatch):
    for body in (xml(0), xml(1, total=9999)):
        c, _ = client(tmp_path, monkeypatch, lambda n, b=body: b)
        await c.fetch_all("op", ROW, max_pages=1)
    assert not files(tmp_path)


@pytest.mark.anyio
async def test_old_copy_only_when_server_is_down(tmp_path, monkeypatch):
    c, _ = client(tmp_path, monkeypatch, lambda n: xml(2))
    await c.fetch_all("op", ROW)
    age(tmp_path, 40)
    down, calls = client(tmp_path, monkeypatch, lambda n: httpx2.ConnectError("x"))
    with store.used() as seen:
        assert (await down.fetch_all("op", ROW))["total"] == 2
        n = len(calls)
        await down.fetch_all("op", ROW)  # 멈춘 것을 안 뒤에는 다시 묻지 않는다
    assert len(calls) == n and seen[0][1] and "대신 씀" in store.note(seen)
    fresh, _ = client(tmp_path, monkeypatch, lambda n: xml(5))
    assert (await fresh.fetch_all("op", ROW))["total"] == 5
    age(tmp_path, 400)
    down, _ = client(tmp_path, monkeypatch, lambda n: httpx2.ConnectError("x"))
    with pytest.raises(Exception, match="연결하지 못했습니다"):
        await down.fetch_all("op", ROW)


@pytest.mark.anyio
async def test_wrong_key_is_not_hidden_by_old_copy(tmp_path, monkeypatch):
    c, _ = client(tmp_path, monkeypatch, lambda n: xml(2))
    await c.fetch_all("op", ROW)
    age(tmp_path, 40)
    bad = "<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</errMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>"
    c, _ = client(tmp_path, monkeypatch, lambda n: bad)
    with pytest.raises(Exception):
        await c.fetch_all("op", ROW)


@pytest.mark.anyio
async def test_changed_or_swapped_file_is_ignored(tmp_path, monkeypatch):
    c, _ = client(tmp_path, monkeypatch, lambda n: xml(2))
    await c.fetch_all("op", ROW)
    p = files(tmp_path)[0]
    good = p.read_bytes()
    e = json.loads(gzip.decompress(good))
    e["body"] = e["body"].replace('"num": "1"', '"num": "999"')
    other = tmp_path / "s" / p.name
    for bad in (gzip.compress(json.dumps(e).encode()), b"broken", b""):
        other.write_bytes(bad)
        c, calls = client(tmp_path, monkeypatch, lambda n: xml(2))
        assert (await c.fetch_all("op", ROW))["items"][0]["num"] == "1" and calls
    (tmp_path / "s" / store.Store(tmp_path / "s")._path(store.Store.request("출입국관광통계", "op", {"YM": "202401"})).name).write_bytes(good)
    c, calls = client(tmp_path, monkeypatch, lambda n: xml(1))
    await c.fetch_all("op", {"YM": "202401"})
    assert calls  # 다른 요청의 파일을 옮겨 놓아도 쓰지 않는다


@pytest.mark.anyio
async def test_private_fields_are_dropped(tmp_path, monkeypatch):
    def body(n):
        return json.dumps({"response": {"header": {"resultCode": "00"}, "body": {"totalCount": 1, "items": {"item": [{"BGAMT": "5", "CHARGER_NM": "홍길동", "CHARGER_EMAIL": "a@b.c"}]}}}})
    c, _ = client(tmp_path, monkeypatch, body, SubsidyClient)
    await c.every(BY_ITEM, {"bsnsyear": "2025"})
    text = gzip.decompress(files(tmp_path)[0].read_bytes()).decode()
    assert "BGAMT" in text and "홍길동" not in text and "a@b.c" not in text
    before = files(tmp_path)
    await c.fetch("T_OPD_PBNS", {"bsnsyear": "2025"}, 1, 10)  # 담당자가 섞여 오는 기능
    assert files(tmp_path) == before


class Bucket:
    """흉내 낸 Google Cloud Storage"""

    def __init__(self):
        self.files, self.seen, self.fail = {}, [], None

    def __call__(self, req):
        self.seen.append(req)
        if self.fail:
            return self.fail
        if req.method == "POST":
            self.files[req.url.params["name"]] = req.content
            return httpx2.Response(200, json={})
        name = req.url.path.rsplit("/", 1)[1]
        return httpx2.Response(200, content=self.files[name]) if name in self.files else httpx2.Response(404)


def cloud(bucket, clock=lambda: 0.0, token=lambda http: ("TOKEN", 3600.0)):
    return store.CloudStore("my-bucket", transport=httpx2.MockTransport(bucket), token=token, clock=clock)


def test_cloud_round_trip_and_same_format_as_pc(tmp_path):
    b, d = Bucket(), {"items": [{"a": "가"}], "total": 1}
    assert cloud(b).get("r") is None and cloud(b).put("r", d, T) and cloud(b).get("r") == (T, d)
    assert all(r.url.host == "storage.googleapis.com" and r.headers["authorization"] == "Bearer TOKEN" for r in b.seen)
    (tmp_path / next(iter(b.files))).write_bytes(next(iter(b.files.values())))
    assert store.Store(tmp_path).get("r") == (T, d)


def test_cloud_failure_never_breaks_a_query_and_rests():
    b, t = Bucket(), [0.0]
    c = cloud(b, clock=lambda: t[0])
    c.put("r", {"items": [{"a": 1}], "total": 1}, T)
    for bad in (httpx2.Response(403), httpx2.Response(500), httpx2.Response(302, headers={"location": "https://evil.example"})):
        b.fail = bad
        t[0] += 100
        assert c.get("r") is None
        n = len(b.seen)
        assert c.get("r") is None and len(b.seen) == n  # 1분 동안 다시 묻지 않는다
    assert all(r.url.host == "storage.googleapis.com" for r in b.seen)
    b.fail = None
    t[0] += 100
    assert c.get("r")

    def no_token(http):
        raise httpx2.ConnectError("x")
    assert cloud(b, token=no_token).get("r") is None


def test_cloud_setting(monkeypatch):
    monkeypatch.setenv(store.ENV, "gs://my-bucket/")
    assert store.Store.from_env().bucket == "my-bucket"
    monkeypatch.setenv(store.ENV, "gs://../x?y")
    with pytest.raises(ValueError):
        store.Store.from_env()


def test_key_in_content_is_refused(tmp_path):
    assert not store.Store(tmp_path).put("r", {"items": [{"a": KEY}], "total": 1}, T, KEY) and not list(tmp_path.iterdir())


def test_names_stay_inside_the_folder(tmp_path):
    p = store.Store(tmp_path)._path(store.Store.request("출입국관광통계", "../../나쁜곳", {"YM": "../.."}))
    assert p.parent == tmp_path and store._NAME.fullmatch(p.name)


def test_trim_removes_oldest_and_only_own_files(tmp_path):
    s = store.Store(tmp_path)
    for i in range(3):
        s.put(str(i), {"items": [{"a": i}], "total": 1}, T)
        os.utime(s._path(str(i)), (i + 1, i + 1))
    (tmp_path / "남의파일.txt").write_text("x" * 5000)
    s.trim(s._path("2").stat().st_size)
    assert s.get("2") and not s.get("0") and not s.get("1") and (tmp_path / "남의파일.txt").exists()


def test_switch_file_and_off(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "default_app_dir", lambda: tmp_path)
    monkeypatch.delenv(store.ENV)
    assert store.Store.from_env() is None
    (tmp_path / "store_on.txt").write_text("on")
    assert store.Store.from_env().folder == tmp_path / "store"
    monkeypatch.setenv(store.ENV, "off")
    assert store.Store.from_env() is None


def test_kobis_has_no_way_in(tmp_path, monkeypatch):
    c, _ = client(tmp_path, monkeypatch, lambda n: "{}", KobisClient)
    assert store.keep_days(c.PROVIDER, "boxoffice", {"targetDt": "20250101", "YM": "202501", "bsnsyear": "2025"}, T) is None
