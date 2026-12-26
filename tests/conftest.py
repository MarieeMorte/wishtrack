import pytest


@pytest.fixture(autouse=True)
def configure_test_environment(monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "0")
