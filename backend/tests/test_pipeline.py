"""Silver/Gold transformations and the analytics built on them, checked against known answers."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from analytics import pearson, strength
from conftest import TOTAL_TRIPS, UBER_TRIPS
from ingest import local_etl
from settings import Settings, month_range

JAN1, JAN31 = date(2025, 1, 1), date(2025, 1, 31)


def test_month_range_and_window():
    assert month_range("2024-11", "2025-02") == ["2024-11", "2024-12", "2025-01", "2025-02"]
    s = Settings(taxi_start_month="2024-10", taxi_end_month="2026-09", _env_file=None)
    assert s.window() == (date(2024, 10, 1), date(2026, 9, 30))
    assert len(s.taxi_months()) == 24


def test_pearson():
    assert pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    assert pearson([1, 2], [1, 2]) is None          # too few points
    assert pearson([1, 1, 1], [1, 2, 3]) is None     # zero variance
    assert strength(0.6) == "strong positive"
    assert strength(-0.2) == "weak negative"
    assert strength(0.05) == "negligible"


def test_silver_air_parses_openaq_shape(openaq_bronze):
    con = duckdb.connect()
    local_etl.silver_air(con, local_etl.Paths(openaq_bronze), lambda _: None)
    rows = con.execute(
        f"SELECT sensor_id, parameter, value_std, units_std, local_date, local_hour "
        f"FROM '{(openaq_bronze / 'silver' / 'air_quality_hourly.parquet').as_posix()}' ORDER BY sensor_id"
    ).fetchall()
    # duplicate hour removed, -999 sentinel dropped, ppm -> ppb, local (not UTC) date/hour kept
    assert rows == [
        (11, "no2", pytest.approx(21.0), "ppb", date(2025, 12, 1), 0),
        (12, "pm25", pytest.approx(8.5), "µg/m³", date(2025, 12, 1), 0),
    ]
    locs = {r[0]: r[1:] for r in con.execute(
        f"SELECT location_name, borough, zone_id, zone, is_monitor "
        f"FROM '{(openaq_bronze / 'silver' / 'air_locations.parquet').as_posix()}'"
    ).fetchall()}
    assert locs == {"Midtown": ("Manhattan", 161, "Midtown Center", True), "Newark": ("Outside NYC", None, None, True)}


def test_silver_air_without_data_writes_empty_tables(tmp_path):
    (tmp_path / "silver").mkdir()
    con = duckdb.connect()
    local_etl.silver_air(con, local_etl.Paths(tmp_path), lambda _: None)
    n = con.execute(f"SELECT count(*) FROM '{(tmp_path / 'silver' / 'air_quality_hourly.parquet').as_posix()}'").fetchone()
    assert n == (0,)


def test_gold_fx_carries_weekend_rate_forward(analytics):
    rows = {r["FullDate"]: r for r in analytics.q("SELECT FullDate, UsdPerEur, IsCarriedForward FROM gold.DimFX")}
    fri, sat, sun, mon = (f"2025-01-0{d}" for d in (3, 4, 5, 6))
    assert rows[fri]["UsdPerEur"] == pytest.approx(1.03) and not rows[fri]["IsCarriedForward"]
    assert rows[sat]["UsdPerEur"] == pytest.approx(1.03) and rows[sat]["IsCarriedForward"]
    assert rows[sun]["UsdPerEur"] == pytest.approx(1.03) and rows[sun]["IsCarriedForward"]
    assert rows[mon]["UsdPerEur"] == pytest.approx(1.06)
    assert len(rows) == 31


def test_mobility(analytics):
    s = analytics.mobility_summary(JAN1, JAN31, "yellow")
    assert s["trips"] == TOTAL_TRIPS
    assert s["days"] == 31
    assert s["avg_total_usd"] == pytest.approx(20.0)
    assert s["tip_share"] == pytest.approx(0.2)
    zones = analytics.mobility_zones(JAN1, JAN31, limit=2, service="yellow")
    assert [z["zone"] for z in zones] == ["Midtown", "JFK Airport"]
    assert sum(r["trips"] for r in analytics.mobility_daily(JAN1, JAN31, "yellow")) == TOTAL_TRIPS
    one_day = analytics.mobility_summary(date(2025, 1, 10), date(2025, 1, 10), "yellow")
    assert one_day["trips"] == 15 * 10 + 3


def test_service_filters(analytics):
    everything = analytics.mobility_summary(JAN1, JAN31)
    assert everything["trips"] == TOTAL_TRIPS + UBER_TRIPS
    assert everything["avg_total_usd"] == pytest.approx((TOTAL_TRIPS * 20 + UBER_TRIPS * 30) / (TOTAL_TRIPS + UBER_TRIPS))
    assert analytics.mobility_summary(JAN1, JAN31, "rideshare")["trips"] == UBER_TRIPS
    assert analytics.mobility_summary(JAN1, JAN31, "green")["trips"] == 0
    services = analytics.mobility_services(JAN1, JAN31)
    assert [(t["service"], t["trips"]) for t in services["totals"]] == [("yellow", TOTAL_TRIPS), ("uber", UBER_TRIPS)]
    assert services["totals"][1]["avg_total_usd"] == pytest.approx(30.0)
    assert services["monthly"] == [{"month": "2025-01", "yellow": TOTAL_TRIPS, "uber": UBER_TRIPS}]
    hourly = {r["hour"]: r for r in analytics.mobility_hourly(JAN1, JAN31, "rideshare")}
    assert hourly[3]["weekday"] == pytest.approx(1.0) and hourly[1]["weekday"] is None
    assert analytics.economy_fx(JAN1, JAN31, "rideshare")["summary"]["per_trip_usd"] == pytest.approx(30.0)


def test_correlation_uses_nyc_monitors_only(analytics):
    c = analytics.correlation(JAN1, JAN31, "pm25")
    assert c["area"] == "nyc"
    assert c["days_paired"] == 31
    # would drop well below 1 if the Newark monitor or the low-cost sensor were averaged in
    assert c["r"] == pytest.approx(1.0)
    assert c["strength"] == "strong positive"
    manhattan = next(b for b in c["boroughs"] if b["borough"] == "Manhattan")
    assert manhattan["r"] == pytest.approx(1.0)
    assert sum(s["spike"] for s in c["daily"]) >= 3   # top 10% of 31 days
    # zone level: pickups in Midtown (10*d) vs the Midtown monitor; the low-cost sensor is not listed
    assert [(z["station"], z["zone"]) for z in c["zones"]] == [("Midtown monitor", "Midtown")]
    assert c["zones"][0]["r"] == pytest.approx(1.0)
    assert c["zones"][0]["trips_per_day"] == pytest.approx(10 * 16 + 7)  # yellow + Uber in Midtown
    assert analytics.correlation(JAN1, JAN31, "pm25", "yellow")["zones"][0]["trips_per_day"] == pytest.approx(10 * 16)


def test_air_scope_falls_back_when_no_nyc_monitor(analytics):
    no2 = analytics.air_daily(JAN1, JAN31, "no2")
    assert no2["area"] == "metro"
    assert no2["city"][0]["value"] == pytest.approx(20.0)
    assert no2["by_borough"] == []                    # NYC borough series stay NYC-only
    pm = analytics.air_daily(JAN1, JAN31, "pm25")
    assert pm["area"] == "nyc"
    assert {r["borough"] for r in pm["by_borough"]} == {"Manhattan"}
    stations = analytics.air_locations(JAN1, JAN31, "pm25")
    assert {s["name"]: s["is_monitor"] for s in stations} == {
        "Midtown monitor": True, "Newark monitor": True, "Rooftop sensor": False}


def test_economy_converts_with_daily_rate(analytics):
    fx = analytics.economy_fx(JAN1, JAN31)
    jan3 = next(d for d in analytics.economy_fx(JAN1, JAN31, "yellow")["daily"] if d["date"] == "2025-01-03")
    assert jan3["per_trip_eur"] == pytest.approx(20 / 1.03)
    assert fx["summary"]["revenue_usd"] == pytest.approx(TOTAL_TRIPS * 20 + UBER_TRIPS * 30)
    # FX effect sums to ~0 over the period by construction (actual vs average rate)
    assert len(fx["monthly"]) == 1
    yearly = analytics.economy_yearly()["years"]
    assert yearly[0]["year"] == 2025 and yearly[0]["gdp_growth_usa"] == pytest.approx(10.0)
    assert yearly[0]["pm25"] is not None
