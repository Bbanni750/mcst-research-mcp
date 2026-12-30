import pytest


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def store_off(monkeypatch):
    monkeypatch.setenv("MCST_STORE_DIR", "off")  # PC에 켜 둔 저장소가 테스트에 섞이지 않게
