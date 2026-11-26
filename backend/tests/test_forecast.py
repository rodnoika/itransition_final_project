"""Forecast module on generated series with a known pattern, plus the API contract."""

from __future__ import annotations

import importlib
import math
from datetime import date, timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from forecast import (
    CANDIDATES,
    HORIZON,
    MIN_HISTORY,
    InsufficientHistoryError,
    backtest,
    features,
    forecast,
    us_federal_holidays,
)

START = date(2024, 10, 1)
N = 730
WEEKDAY = [1.0, 1.05, 1.08, 1.1, 1.15, 1.0, 0.8]


def series(noise: float = 0.03, seed: int = 0):
    """Trips with a 4%/year trend, a weekly shape, a yearly wave and dips on holidays."""
    rng = np.random.default_rng(seed)
    days = [START + timedelta(days=i) for i in range(N)]
    hol = set().union(*(us_federal_holidays(y) for y in (2024, 2025, 2026)))
    y = np.array([
        800_000
        * (1 + 0.04 * i / 365)
        * WEEKDAY[d.weekday()]
        * (1 + 0.06 * math.sin(2 * math.pi * d.timetuple().tm_yday / 365.25))
        * (0.7 if d in hol else 1.0)
        * math.exp(rng.normal(0, noise))
        for i, d in enumerate(days)
    ])
    return days, y


def test_holidays_and_features():
    h = us_federal_holidays(2025)
    assert date(2025, 11, 27) in h  # Thanksgiving: fourth Thursday
    assert date(2025, 5, 26) in h  # Memorial Day: last Monday of May
    assert date(2025, 1, 20) in h  # MLK Day: third Monday of January
    X = features([date(2025, 11, 26), date(2025, 11, 27), date(2025, 11, 28)], START)
    assert X.shape == (3, 18)  # trend + 7 weekdays + 3 sin/cos pairs + 4 holiday flags
    hol_col = 1 + 7 + 6
    assert X[:, hol_col].tolist() == [0, 1, 0]
    assert X[:, hol_col + 1].tolist() == [1, 0, 0]  # day before
    assert X[:, hol_col + 2].tolist() == [0, 0, 1]  # day after


def test_learned_models_beat_naive_baselines_on_a_regular_series():
    days, y = series()
    scores = {s.key: s for s in backtest(days, y)}
    assert set(scores) == {c.key for c in CANDIDATES}
    best_learned = min(s.mape for s in scores.values() if s.family != "baseline")
    best_baseline = min(s.mape for s in scores.values() if s.family == "baseline")
    assert best_learned < best_baseline
    assert scores["ridge"].mape < 5  # trend + weekday + season are all in the features
    assert len(scores["ridge"].fold_mape) == 4


def test_forecast_picks_the_best_scored_model_and_the_band_covers_new_data():
    days, y = series(seed=1)
    train_days, train_y = days[: N - HORIZON], y[: N - HORIZON]
    r = forecast(train_days, train_y)
    scores = r["backtest"]["scores"]
    assert r["model"]["key"] == scores[0]["key"]
    assert scores == sorted(scores, key=lambda s: s["mape"])
    assert len(r["daily"]) == HORIZON
    assert r["daily"][0]["date"] == (train_days[-1] + timedelta(days=1)).isoformat()

    # The 80% band should hold most of the held-out quarter (generous bound for one sample).
    actual = dict(zip(days, y))
    inside = [row["low"] <= actual[date.fromisoformat(row["date"])] <= row["high"] for row in r["daily"]]
    assert 0.6 <= sum(inside) / len(inside) <= 1.0
    for row in r["daily"]:
        assert row["low"] <= row["value"] <= row["high"]

    total = sum(row["value"] for row in r["daily"])
    assert sum(m["value"] for m in r["monthly"]) == pytest.approx(total)
    assert sum(m["days"] for m in r["monthly"]) == HORIZON


def test_short_or_broken_history_is_refused():
    days, y = series()
    with pytest.raises(InsufficientHistoryError, match=str(MIN_HISTORY)):
        forecast(days[: MIN_HISTORY - 1], y[: MIN_HISTORY - 1])
    y2 = y.copy()
    y2[100] = 0
    with pytest.raises(InsufficientHistoryError):
        forecast(days, y2)


def test_api_reports_insufficient_history(data_dir):
    mp = pytest.MonkeyPatch()
    mp.setenv("DATA_BACKEND", "local")
    mp.setenv("LOCAL_DATA_DIR", str(data_dir))
    mp.setenv("TAXI_START_MONTH", "2025-01")
    mp.setenv("TAXI_END_MONTH", "2025-01")
    mp.setenv("OPENAQ_API_KEY", "")
    mp.setenv("OPENAI_API_KEY", "")
    import db
    import settings

    settings.get_settings.cache_clear()
    db._db = None
    import app

    try:
        with TestClient(importlib.reload(app).app) as c:
            r = c.get("/api/forecast?target=trips")
            assert r.status_code == 409
            assert r.json()["code"] == "insufficient_history"
            assert c.get("/api/forecast?target=fares").status_code == 422
    finally:
        mp.undo()
        settings.get_settings.cache_clear()
        db._db = None
