from mcst_stat_mcp.cache import ResponseCache, make_cache_key


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_cache_key_is_stable_and_order_independent():
    a = make_cache_key("getStatsList", {"statsType": "01", "statsClsfNo": "STBL-1"})
    b = make_cache_key("getStatsList", {"statsClsfNo": "STBL-1", "statsType": "01"})
    c = make_cache_key("getStatsList", {"statsType": "01", "statsClsfNo": "STBL-2"})
    assert a == b != c
    assert a.startswith("getStatsList_")


def test_set_then_get(tmp_path):
    cache = ResponseCache(tmp_path, ttl_seconds=60)
    cache.set("k", [{"a": "가"}])
    assert cache.get("k") == [{"a": "가"}]


def test_persists_to_disk_for_new_instance(tmp_path):
    clock = FakeClock()
    ResponseCache(tmp_path, 60, clock).set("k", [1, 2])
    assert ResponseCache(tmp_path, 60, clock).get("k") == [1, 2]


def test_expires_after_ttl(tmp_path):
    clock = FakeClock()
    cache = ResponseCache(tmp_path, ttl_seconds=60, clock=clock)
    cache.set("k", [1])
    clock.t += 59
    assert cache.get("k") == [1]
    clock.t += 2
    assert cache.get("k") is None
    assert ResponseCache(tmp_path, 60, clock).get("k") is None


def test_missing_and_corrupted_files_are_ignored(tmp_path):
    cache = ResponseCache(tmp_path, 60)
    assert cache.get("none") is None
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert cache.get("bad") is None


def test_write_failure_does_not_raise(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    cache = ResponseCache(blocker / "sub", 60)  # 파일 아래에 폴더를 만들 수 없음
    cache.set("k", [1])
    assert cache.get("k") == [1]  # 메모리 캐시로는 동작
