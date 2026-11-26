"""Daily trip and revenue forecasts with scikit-learn, chosen by a rolling-origin backtest.

Every request for a (target, service) pair:
1. Backtests each candidate model: train on all days before a cutoff, forecast the next
   HORIZON days, score against what happened; repeat for up to four cutoffs 90 days apart.
2. Picks the model with the lowest mean absolute percentage error (MAPE).
3. Refits that model on all loaded days and forecasts the next HORIZON days. The 80% band
   comes from the chosen model's own backtest errors (10th and 90th percentiles).

Features are calendar-only (trend, weekday, three yearly harmonics, US federal holidays and
the days around them, the Christmas week), so any day in the horizon can be predicted
directly without feeding forecasts back in. Linear models work on log(value), so weekday and
season act as percentages.

Why no logistic regression: it predicts the probability of a class (yes/no), not a quantity
such as trips per day. The linear counterpart for numbers is linear / ridge regression.
"""

from __future__ import annotations

import math
import threading
import time
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable, Protocol

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeRegressor

HORIZON = 92  # about three months: Oct 1 - Dec 31 after a Sep 30 data end
FOLDS = 4
FOLD_STEP = 90
YEAR_LAG = 364  # same weekday one year earlier
MIN_HISTORY = YEAR_LAG + HORIZON  # the oldest cutoff needs a full year behind it
BAND = (10, 90)  # percentiles of backtest errors -> 80% band

# --------------------------------------------------------------------------- calendar


def _nth_weekday(y: int, m: int, weekday: int, n: int) -> date:
    d = date(y, m, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(y: int, m: int, weekday: int) -> date:
    d = (date(y, m + 1, 1) if m < 12 else date(y + 1, 1, 1)) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def us_federal_holidays(y: int) -> set[date]:
    return {
        date(y, 1, 1),
        _nth_weekday(y, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(y, 2, 0, 3),  # Presidents' Day
        _last_weekday(y, 5, 0),  # Memorial Day
        date(y, 6, 19),
        date(y, 7, 4),
        _nth_weekday(y, 9, 0, 1),  # Labor Day
        _nth_weekday(y, 10, 0, 2),  # Columbus Day
        date(y, 11, 11),
        _nth_weekday(y, 11, 3, 4),  # Thanksgiving
        date(y, 12, 25),
    }


FEATURE_NAMES = (
    ["trend_years"]
    + [f"weekday_{d}" for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")]
    + [f"{fn}_{k}" for k in (1, 2, 3) for fn in ("sin", "cos")]
    + ["holiday", "day_before_holiday", "day_after_holiday", "christmas_week"]
)


def features(days: list[date], origin: date) -> np.ndarray:
    years = range(min(d.year for d in days) - 1, max(d.year for d in days) + 2)
    hol = set().union(*(us_federal_holidays(y) for y in years))
    out = np.empty((len(days), len(FEATURE_NAMES)))
    for i, d in enumerate(days):
        doy = d.timetuple().tm_yday / 365.25
        row = [(d - origin).days / 365.25]
        row += [1.0 if d.weekday() == k else 0.0 for k in range(7)]
        for k in (1, 2, 3):
            row += [math.sin(2 * math.pi * k * doy), math.cos(2 * math.pi * k * doy)]
        row += [
            float(d in hol),
            float(d + timedelta(days=1) in hol),
            float(d - timedelta(days=1) in hol),
            float((d.month == 12 and d.day >= 24) or (d.month == 1 and d.day == 1)),
        ]
        out[i] = row
    return out


# --------------------------------------------------------------------------- models


class Model(Protocol):
    def fit(self, days: list[date], y: np.ndarray) -> Model: ...
    def predict(self, days: list[date]) -> np.ndarray: ...


class SameWeekdayLastYear:
    """Baseline: the value 364 days earlier (same weekday)."""

    def fit(self, days: list[date], y: np.ndarray) -> SameWeekdayLastYear:
        self.known = dict(zip(days, y))
        return self

    def predict(self, days: list[date]) -> np.ndarray:
        return np.array([self.known[d - timedelta(days=YEAR_LAG)] for d in days])


class RecentWeekdayMean:
    """Baseline: average of the last four weeks, per weekday."""

    def fit(self, days: list[date], y: np.ndarray) -> RecentWeekdayMean:
        by_wd: dict[int, list[float]] = defaultdict(list)
        for d, v in zip(days[-28:], y[-28:]):
            by_wd[d.weekday()].append(v)
        self.mean = {wd: float(np.mean(v)) for wd, v in by_wd.items()}
        return self

    def predict(self, days: list[date]) -> np.ndarray:
        return np.array([self.mean[d.weekday()] for d in days])


class CalendarRegressor:
    """Any scikit-learn regressor on the calendar features, fitted to log(value)."""

    def __init__(self, make: Callable[[], Any]):
        self.make = make

    def fit(self, days: list[date], y: np.ndarray) -> CalendarRegressor:
        self.origin = days[0]
        self.est = self.make().fit(features(days, self.origin), np.log(y))
        return self

    def predict(self, days: list[date]) -> np.ndarray:
        return np.exp(self.est.predict(features(days, self.origin)))


class RidgeWithBoostedResiduals:
    """Ridge captures trend, weekday and season; gradient-boosted trees then learn what is left
    (holiday and weekday x season interactions) from every feature except the trend, which
    trees cannot extrapolate."""

    def fit(self, days: list[date], y: np.ndarray) -> RidgeWithBoostedResiduals:
        self.origin = days[0]
        X, ly = features(days, self.origin), np.log(y)
        self.lin = make_pipeline(StandardScaler(), Ridge(alpha=1.0)).fit(X, ly)
        self.gb = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_depth=3, random_state=0)
        self.gb.fit(X[:, 1:], ly - self.lin.predict(X))
        return self

    def predict(self, days: list[date]) -> np.ndarray:
        X = features(days, self.origin)
        return np.exp(self.lin.predict(X) + self.gb.predict(X[:, 1:]))


@dataclass(frozen=True)
class Candidate:
    key: str
    label: str
    family: str
    make: Callable[[], Model]


CANDIDATES: tuple[Candidate, ...] = (
    Candidate("last_year", "Same weekday last year", "baseline", SameWeekdayLastYear),
    Candidate("recent_weekday", "Last 4 weeks by weekday", "baseline", RecentWeekdayMean),
    Candidate("linear", "Linear regression", "linear",
              lambda: CalendarRegressor(lambda: make_pipeline(StandardScaler(), LinearRegression()))),
    Candidate("ridge", "Ridge regression", "linear",
              lambda: CalendarRegressor(lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0)))),
    Candidate("tree", "Decision tree", "tree",
              lambda: CalendarRegressor(lambda: DecisionTreeRegressor(max_depth=6, min_samples_leaf=5, random_state=0))),
    Candidate("forest", "Random forest", "tree",
              lambda: CalendarRegressor(lambda: RandomForestRegressor(n_estimators=200, min_samples_leaf=3, random_state=0, n_jobs=-1))),
    Candidate("boosting", "Gradient boosting", "tree",
              lambda: CalendarRegressor(lambda: HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, random_state=0))),
    Candidate("hybrid", "Ridge + boosted residuals", "hybrid", RidgeWithBoostedResiduals),
)


# --------------------------------------------------------------------------- backtest + forecast


class InsufficientHistoryError(ValueError):
    pass


@dataclass
class Score:
    key: str
    label: str
    family: str
    mape: float  # mean absolute percentage error over all backtest days
    median_ape: float
    mae: float
    fold_mape: list[float]
    log_errors: np.ndarray = field(repr=False)  # log(actual / forecast), for the band
    monthly_log_errors: list[float] = field(repr=False)


def cutoffs(n: int, horizon: int = HORIZON) -> list[int]:
    if n < MIN_HISTORY:
        raise InsufficientHistoryError(
            f"Forecasting needs at least {MIN_HISTORY} days of history ({n} loaded): a year for the "
            f"seasonal pattern plus {horizon} days to test the models on."
        )
    cs = [n - horizon - FOLD_STEP * k for k in range(FOLDS - 1, -1, -1)]
    return [c for c in cs if c >= YEAR_LAG]


def backtest(days: list[date], y: np.ndarray, horizon: int = HORIZON) -> list[Score]:
    folds = cutoffs(len(days), horizon)
    out = []
    for cand in CANDIDATES:
        ape, ae, logerr, fold_mape, monthly = [], [], [], [], []
        for c in folds:
            test_days, actual = days[c : c + horizon], y[c : c + horizon]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                pred = cand.make().fit(days[:c], y[:c]).predict(test_days)
            err = np.abs(pred - actual)
            ape.extend(err / actual)
            ae.extend(err)
            logerr.extend(np.log(actual / pred))
            fold_mape.append(float(np.mean(err / actual) * 100))
            # Whole calendar months inside the test window, for the monthly band
            sums: dict[tuple[int, int], list[float]] = defaultdict(lambda: [0.0, 0.0, 0])
            for d, a, p in zip(test_days, actual, pred):
                s = sums[(d.year, d.month)]
                s[0] += a
                s[1] += p
                s[2] += 1
            for (yy, mm), (a, p, cnt) in sums.items():
                if cnt == _month_days(yy, mm):
                    monthly.append(math.log(a / p))
        out.append(
            Score(
                cand.key, cand.label, cand.family,
                mape=float(np.mean(ape) * 100),
                median_ape=float(np.median(ape) * 100),
                mae=float(np.mean(ae)),
                fold_mape=fold_mape,
                log_errors=np.array(logerr),
                monthly_log_errors=monthly,
            )
        )
    return sorted(out, key=lambda s: s.mape)


def _month_days(y: int, m: int) -> int:
    return ((date(y + (m == 12), m % 12 + 1, 1)) - date(y, m, 1)).days


def forecast(days: list[date], y: np.ndarray, horizon: int = HORIZON) -> dict[str, Any]:
    """Backtest, pick the best model, refit on everything and forecast `horizon` days."""
    if np.any(y <= 0):
        raise InsufficientHistoryError("Every day needs a positive value to forecast.")
    t0 = time.perf_counter()
    scores = backtest(days, y, horizon)
    best = scores[0]
    cand = next(c for c in CANDIDATES if c.key == best.key)
    future = [days[-1] + timedelta(days=i) for i in range(1, horizon + 1)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pred = cand.make().fit(days, y).predict(future)
    lo, hi = np.percentile(best.log_errors, BAND)
    daily = [
        {"date": d.isoformat(), "value": float(p), "low": float(p * math.exp(lo)), "high": float(p * math.exp(hi))}
        for d, p in zip(future, pred)
    ]

    # Monthly totals. The band comes from whole-month backtest errors when there are enough of
    # them; otherwise from adding up the daily band (wider than reality, since daily errors
    # partly cancel out over a month).
    m_err = best.monthly_log_errors
    m_lo, m_hi = (np.percentile(m_err, BAND) if len(m_err) >= 4 else (None, None))
    months: dict[str, dict[str, Any]] = {}
    for row in daily:
        key = row["date"][:7]
        m = months.setdefault(key, {"month": key, "value": 0.0, "low_sum": 0.0, "high_sum": 0.0, "days": 0})
        m["value"] += row["value"]
        m["low_sum"] += row["low"]
        m["high_sum"] += row["high"]
        m["days"] += 1
    monthly = []
    for key, m in months.items():
        yy, mm = map(int, key.split("-"))
        full = m["days"] == _month_days(yy, mm)
        if m_lo is not None:
            low, high = m["value"] * math.exp(m_lo), m["value"] * math.exp(m_hi)
        else:
            low, high = m["low_sum"], m["high_sum"]
        monthly.append({
            "month": key, "value": m["value"], "low": low, "high": high,
            "per_day": m["value"] / m["days"], "days": m["days"], "complete": full,
        })

    return {
        "trained_through": days[-1].isoformat(),
        "history_days": len(days),
        "horizon_days": horizon,
        "model": {"key": best.key, "label": best.label, "family": best.family},
        "band": {"coverage": BAND[1] - BAND[0], "monthly_from_backtest": m_lo is not None},
        "backtest": {
            "folds": len(cutoffs(len(days), horizon)),
            "test_windows": [
                {"start": days[c].isoformat(), "end": days[min(c + horizon, len(days)) - 1].isoformat()}
                for c in cutoffs(len(days), horizon)
            ],
            "scores": [
                {"key": s.key, "label": s.label, "family": s.family, "mape": s.mape,
                 "median_ape": s.median_ape, "mae": s.mae, "fold_mape": s.fold_mape}
                for s in scores
            ],
        },
        "daily": daily,
        "monthly": monthly,
        "seconds": round(time.perf_counter() - t0, 2),
    }


# --------------------------------------------------------------------------- warehouse series

TARGETS = {"trips": ("trips", "trips per day"), "revenue": ("revenue_usd", "USD per day")}
HISTORY_SHOWN = 182  # days of actuals returned next to the forecast


class TripForecaster:
    """Forecasts for the gold warehouse, cached per (target, service, last loaded day)."""

    def __init__(self, analytics: Any):
        self.a = analytics
        self._cache: dict[tuple[str, str, date], dict[str, Any]] = {}
        self._locks: dict[tuple[str, str], threading.Lock] = defaultdict(threading.Lock)

    def clear(self) -> None:
        self._cache.clear()

    def run(self, target: str, service: str = "all") -> dict[str, Any]:
        if target not in TARGETS:
            raise ValueError(f"target must be one of {list(TARGETS)}")
        col, unit = TARGETS[target]
        d0, d1 = self.a.default_range()
        key = (target, service, d1)
        with self._locks[(target, service)]:
            if key in self._cache:
                return self._cache[key]
            rows = [r for r in self.a.mobility_daily(d0, d1, service) if (r.get(col) or 0) > 0]
            days = [r["date"] if isinstance(r["date"], date) else date.fromisoformat(str(r["date"])) for r in rows]
            y = np.array([float(r[col]) for r in rows])
            if days and (days[-1] - days[0]).days + 1 != len(days):
                raise InsufficientHistoryError("The daily series has gaps; reload the missing months first.")
            result = forecast(days, y)
            # Same calendar days one year earlier (same weekdays), for a like-for-like comparison.
            known = dict(zip(days, y))
            prev = [known.get(date.fromisoformat(r["date"]) - timedelta(days=YEAR_LAG)) for r in result["daily"]]
            prev = [v for v in prev if v is not None]
            result["last_year"] = (
                {"per_day": float(np.mean(prev)), "days": len(prev)} if len(prev) == len(result["daily"]) else None
            )
            result = {
                "target": target,
                "unit": unit,
                "service": service,
                "history": [{"date": d.isoformat(), "value": float(v)} for d, v in zip(days[-HISTORY_SHOWN:], y[-HISTORY_SHOWN:])],
                **result,
            }
            if target == "revenue":
                rate = self.a.q(
                    "SELECT UsdPerEur AS r FROM gold.DimFX WHERE DateKey = "
                    "(SELECT MAX(DateKey) FROM gold.DimFX WHERE UsdPerEur IS NOT NULL)"
                )
                usd_per_eur = float(rate[0]["r"]) if rate else None
                result["usd_per_eur_last"] = usd_per_eur
                if usd_per_eur:
                    for m in result["monthly"]:
                        m["value_eur_at_last_rate"] = m["value"] / usd_per_eur
            self._cache[key] = result
            return result
