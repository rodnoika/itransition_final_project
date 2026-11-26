"""Public-demo settings: read-only jobs and assistant rate limits."""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ratelimit import RateLimiter


def test_rate_limiter_per_client_and_total(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("ratelimit.time.monotonic", lambda: now[0])
    rl = RateLimiter(per_client=2, total=3, window_seconds=60)
    assert rl.check("a") is None and rl.check("a") is None
    assert rl.check("a") == pytest.approx(60)  # third call from "a" waits for the window
    assert rl.check("b") is None  # 3 of 3 total used
    assert rl.check("c") == pytest.approx(60)  # global cap
    now[0] += 61
    assert rl.check("a") is None and rl.check("c") is None
    assert RateLimiter(0, 0).check("x") is None  # 0 = unlimited


@pytest.fixture(scope="module")
def app_module(data_dir):
    mp = pytest.MonkeyPatch()
    for k, v in {
        "DATA_BACKEND": "local",
        "LOCAL_DATA_DIR": str(data_dir),
        "TAXI_START_MONTH": "2025-01",
        "TAXI_END_MONTH": "2025-01",
        "OPENAQ_API_KEY": "",
        "OPENAI_API_KEY": "",
        "READ_ONLY": "true",
        "ASSISTANT_REQUESTS_PER_HOUR": "2",
    }.items():
        mp.setenv(k, v)
    import db
    import settings

    settings.get_settings.cache_clear()
    db._db = None
    import app

    yield importlib.reload(app)
    mp.undo()
    settings.get_settings.cache_clear()
    db._db = None


@pytest.fixture
def client(app_module):
    with TestClient(app_module.app) as c:
        yield c


def test_large_responses_are_gzipped(client):
    r = client.get("/api/mobility/daily", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip"
    assert r.json()["rows"]  # TestClient decodes it transparently


def test_warmup_fills_the_query_cache(app_module):
    from warmup import warm

    a = app_module.analytics
    a.clear_cache()
    done = warm(a)  # no forecaster: one synthetic month is too short to forecast
    assert done >= 50
    before = len(a._cache)
    a.mobility_summary(*a.default_range(), "yellow")  # a dashboard default: already cached
    assert len(a._cache) == before


def test_query_cache_is_bounded(app_module, monkeypatch):
    a = app_module.analytics
    monkeypatch.setattr(type(a), "MAX_ENTRIES", 8)
    a.clear_cache()
    for i in range(20):
        a.q("SELECT ? AS x", (i,))
    assert len(a._cache) <= 8


def test_read_only_blocks_refresh_but_keeps_dashboards(client):
    jobs = client.get("/api/jobs").json()
    assert jobs["read_only"] is True and jobs["jobs"]
    r = client.post(f"/api/jobs/{jobs['jobs'][0]['key']}/run")
    assert r.status_code == 403 and r.json()["code"] == "read_only"
    assert client.get("/api/mobility/summary").status_code == 200
    assert client.get("/api/meta/coverage").json()["read_only"] is True


def test_assistant_limit_per_client(client, app_module, monkeypatch):
    reply = SimpleNamespace(output=[], output_text="ok", usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    fake = SimpleNamespace(responses=SimpleNamespace(create=lambda **_: reply))
    monkeypatch.setattr(app_module.assistant, "_factory", lambda: fake)
    monkeypatch.setattr(app_module.assistant, "_client", None)
    body = {"messages": [{"role": "user", "content": "hi"}]}
    me = {"X-Forwarded-For": "203.0.113.7, 10.0.0.1"}
    assert client.get("/api/assistant/status").json()["requests_per_hour"] == 2
    assert client.post("/api/assistant/chat", json=body, headers=me).status_code == 200
    assert client.post("/api/assistant/chat", json=body, headers=me).status_code == 200
    r = client.post("/api/assistant/chat", json=body, headers=me)
    assert r.status_code == 429 and r.json()["code"] == "assistant_rate_limited"
    assert int(r.headers["retry-after"]) > 0
    other = {"X-Forwarded-For": "198.51.100.9"}
    assert client.post("/api/assistant/chat", json=body, headers=other).status_code == 200
