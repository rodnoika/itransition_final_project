"""Fill the query cache with what the dashboards ask for by default (full range, each service)."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from analytics import Analytics

log = logging.getLogger(__name__)

SERVICES = ("all", "yellow", "green", "rideshare")
POLLUTANTS = ("pm25", "no2", "o3")


def warm(analytics: Analytics, forecaster: Any = None) -> int:
    t0 = time.perf_counter()
    s, e = analytics.default_range()
    calls: list[Callable[[], Any]] = [analytics.coverage, lambda: analytics.mobility_services(s, e)]
    for sv in SERVICES:
        calls += [
            lambda sv=sv: analytics.mobility_summary(s, e, sv),
            lambda sv=sv: analytics.mobility_daily(s, e, sv),
            lambda sv=sv: analytics.mobility_hourly(s, e, sv),
            lambda sv=sv: analytics.mobility_zones(s, e, 12, sv),
            lambda sv=sv: analytics.mobility_boroughs(s, e, sv),
            lambda sv=sv: analytics.mobility_monthly(s, e, sv),
            lambda sv=sv: analytics.economy_fx(s, e, sv),
            lambda sv=sv: analytics.economy_yearly(sv),
        ]
        for p in POLLUTANTS:
            calls.append(lambda sv=sv, p=p: analytics.correlation(s, e, p, sv))
    for p in POLLUTANTS:
        calls += [
            lambda p=p: analytics.air_daily(s, e, p),
            lambda p=p: analytics.air_hourly(s, e, p),
            lambda p=p: analytics.air_locations(s, e, p),
        ]
    calls.append(lambda: analytics.air_monthly(s, e))
    if forecaster is not None:
        calls += [lambda: forecaster.run("trips", "all"), lambda: forecaster.run("revenue", "all")]
    done = 0
    for call in calls:
        try:
            call()
            done += 1
        except Exception:  # noqa: BLE001 - warm what we can; a failing query also fails on request
            log.warning("cache warm-up call failed", exc_info=True)
    log.info("cache warm-up: %d/%d queries in %.1fs", done, len(calls), time.perf_counter() - t0)
    return done


def warm_in_background(analytics: Analytics, forecaster: Any = None) -> threading.Thread:
    t = threading.Thread(target=warm, args=(analytics, forecaster), name="cache-warmup", daemon=True)
    t.start()
    return t
