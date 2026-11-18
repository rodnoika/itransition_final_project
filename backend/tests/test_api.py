"""HTTP contract of the FastAPI app against the synthetic gold database."""

from __future__ import annotations

import importlib
import time

import pytest
from fastapi.testclient import TestClient

from conftest import TOTAL_TRIPS, UBER_TRIPS


@pytest.fixture(scope="module")
def client(data_dir, tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv("DATA_BACKEND", "local")
    mp.setenv("LOCAL_DATA_DIR", str(data_dir))
    mp.setenv("TAXI_START_MONTH", "2025-01")
    mp.setenv("TAXI_END_MONTH", "2025-01")
    mp.setenv("OPENAQ_API_KEY", "")
    import db
    import settings

    settings.get_settings.cache_clear()
    db._db = None
    import app as app_module

    app_module = importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c
    mp.undo()
    settings.get_settings.cache_clear()
    db._db = None


def test_health_and_coverage(client):
    assert client.get("/api/health").json()["database"] is True
    cov = client.get("/api/meta/coverage").json()
    assert cov["taxi"] == {"first_date": "2025-01-01", "last_date": "2025-01-31"}
    assert cov["air_quality"]["locations"] == 3
    assert cov["air_quality"]["nyc_monitors"] == 1


def test_default_range_is_full_coverage(client):
    body = client.get("/api/mobility/summary").json()
    assert body["range"] == {"start": "2025-01-01", "end": "2025-01-31"}
    assert body["trips"] == TOTAL_TRIPS + UBER_TRIPS
    assert client.get("/api/mobility/summary?service=yellow").json()["trips"] == TOTAL_TRIPS


@pytest.mark.parametrize(
    "path",
    [
        "/api/mobility/daily", "/api/mobility/hourly", "/api/mobility/zones?limit=3", "/api/mobility/boroughs",
        "/api/mobility/monthly", "/api/air/daily?parameter=pm25", "/api/air/hourly", "/api/air/locations",
        "/api/air/monthly", "/api/correlation?parameter=pm25", "/api/economy/fx", "/api/economy/yearly", "/api/jobs",
        "/api/mobility/services", "/api/correlation?service=rideshare", "/api/economy/fx?service=green",
        "/api/economy/yearly?service=yellow",
    ],
)
def test_endpoints_respond(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text


def test_validation(client):
    assert client.get("/api/air/daily?parameter=co").status_code == 422
    assert client.get("/api/mobility/summary?service=bus").status_code == 422
    assert client.get("/api/mobility/summary?start=2025-02-01&end=2025-01-01").status_code == 422
    assert client.get("/api/mobility/summary?start=not-a-date").status_code == 422
    assert client.post("/api/jobs/nope/run").status_code == 404


def test_job_runs_and_reports_status(client):
    # Rebuilding Gold from the synthetic Silver is fast and exercises the swap-in path.
    from jobs import LOCAL_JOBS

    LOCAL_JOBS["test_gold"] = (LOCAL_JOBS["local_transform"][0], ["gold"])
    try:
        started = client.post("/api/jobs/test_gold/run")
        assert started.status_code == 202
        inst = started.json()["id"]
        assert client.post("/api/jobs/test_gold/run").status_code == 409  # one run at a time
        for _ in range(100):
            body = client.get(f"/api/jobs/test_gold/instances/{inst}").json()
            if body["status"] not in ("NotStarted", "InProgress"):
                break
            time.sleep(0.1)
        assert body["status"] == "Completed", body
        assert any("gold swapped in" in line for line in body["log"])
        assert client.get("/api/mobility/summary").json()["trips"] == TOTAL_TRIPS + UBER_TRIPS
    finally:
        LOCAL_JOBS.pop("test_gold")
