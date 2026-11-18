"""Shared fixtures: a small synthetic Silver layer with known answers, built into Gold."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ingest import local_etl  # noqa: E402
from settings import Settings  # noqa: E402

# January 2025, three zones. Yellow trips per day grow linearly: zone 1 = 10*d, zone 2 = 5*d, zone 3 = 3.
TOTAL_TRIPS = sum(10 * d + 5 * d + 3 for d in range(1, 32))  # 7533 yellow
UBER_TRIPS = 7 * 31  # 7 Uber trips a day in zone 1 at $30: keeps daily totals linear in d


def build_silver(root: Path) -> None:
    silver = root / "silver"
    (silver / "trips" / "source=yellow" / "source_month=2025-01").mkdir(parents=True)
    (silver / "trips" / "source=fhvhv" / "source_month=2025-01").mkdir(parents=True)
    con = duckdb.connect()
    q = lambda p: "'" + p.as_posix() + "'"  # noqa: E731
    con.execute(
        f"""COPY (
          WITH per_zone AS (
            SELECT d, z, CASE z WHEN 1 THEN 10 * d WHEN 2 THEN 5 * d ELSE 3 END AS n
            FROM range(1, 32) a(d), range(1, 4) b(z)
          )
          SELECT 'yellow' AS service, 1 AS vendor_id,
                 DATE '2024-12-31' + CAST(d AS INTEGER) AS pickup_date,
                 CAST(i % 24 AS INTEGER) AS pickup_hour,
                 CAST(z AS INTEGER) AS pu_location_id, 1 AS do_location_id,
                 1 AS passenger_count, 2.0 AS trip_distance_mi, 10.0 AS duration_min,
                 15.0 AS fare_amount, 3.0 AS tip_amount, 20.0 AS total_amount
          FROM per_zone, range(0, 1000) c(i) WHERE i < n
        ) TO {q(silver / 'trips' / 'source=yellow' / 'source_month=2025-01' / 'data.parquet')} (FORMAT parquet)"""
    )
    con.execute(
        f"""COPY (
          SELECT 'uber' AS service, NULL::INTEGER AS vendor_id,
                 DATE '2024-12-31' + CAST(d AS INTEGER) AS pickup_date,
                 CAST(i * 3 AS INTEGER) AS pickup_hour,
                 1 AS pu_location_id, 2 AS do_location_id,
                 NULL::INTEGER AS passenger_count, 4.0 AS trip_distance_mi, 20.0 AS duration_min,
                 24.0 AS fare_amount, 2.0 AS tip_amount, 30.0 AS total_amount
          FROM range(1, 32) a(d), range(0, 7) b(i)
        ) TO {q(silver / 'trips' / 'source=fhvhv' / 'source_month=2025-01' / 'data.parquet')} (FORMAT parquet)"""
    )
    con.execute(
        f"""COPY (SELECT * FROM (VALUES (1, 'Manhattan', 'Midtown', 'Yellow Zone'),
                                         (2, 'Queens', 'JFK Airport', 'Airports'),
                                         (3, 'Brooklyn', 'Park Slope', 'Boro Zone'))
                  t(location_id, borough, zone, service_zone))
            TO {q(silver / 'taxi_zones.parquet')} (FORMAT parquet)"""
    )
    # ECB publishes business days only; 2024-12-31 lets Jan 1 resolve.
    con.execute(
        f"""COPY (SELECT DATE '2024-12-31' + CAST(d AS INTEGER) AS rate_date, 1.0 + d / 100.0 AS usd_per_eur
                  FROM range(0, 32) t(d)
                  WHERE isodow(DATE '2024-12-31' + CAST(d AS INTEGER)) < 6)
            TO {q(silver / 'fx_daily.parquet')} (FORMAT parquet)"""
    )
    con.execute(
        f"""COPY (SELECT * FROM (VALUES ('USA', 'United States', 2024, 100.0), ('USA', 'United States', 2025, 110.0))
                  t(country_code, country_name, year, gdp_usd))
            TO {q(silver / 'gdp_yearly.parquet')} (FORMAT parquet)"""
    )
    # Station 101 (Manhattan monitor in zone 1): PM2.5 exactly proportional to daily trips -> r = 1.
    # Station 102 (monitor outside NYC) and 103 (low-cost sensor in Manhattan): unrelated values
    # that must not enter city averages. NO2 exists only at 102, so NO2 falls back to "metro".
    con.execute(
        f"""COPY (
          SELECT location_id, sensor_id, parameter,
                 ts AS ts_utc, ts AS ts_local, CAST(ts AS DATE) AS local_date, CAST(hour(ts) AS INTEGER) AS local_hour,
                 v AS value_raw, units AS units_raw, 100.0 AS coverage_pct, v AS value_std, units AS units_std
          FROM (
            SELECT CASE s WHEN 1 THEN 101 WHEN 2 THEN 102 WHEN 3 THEN 103 ELSE 102 END AS location_id,
                   s AS sensor_id,
                   CASE WHEN s = 4 THEN 'no2' ELSE 'pm25' END AS parameter,
                   CASE WHEN s = 4 THEN 'ppb' ELSE 'µg/m³' END AS units,
                   TIMESTAMP '2025-01-01' + INTERVAL (h) HOUR AS ts,
                   CASE WHEN s = 1 THEN (15 * (h // 24 + 1) + 3) / 10.0
                        WHEN s = 4 THEN 20.0 + (h // 24)
                        ELSE ((h // 24 * 37) % 11) * 50.0 END AS v
            FROM range(0, 31 * 24) a(h), range(1, 5) b(s)
          )
        ) TO {q(silver / 'air_quality_hourly.parquet')} (FORMAT parquet)"""
    )
    con.execute(
        f"""COPY (SELECT * FROM (VALUES
                    (101, 'Midtown monitor', NULL, 'AirNow', true, 40.75, -73.98, 1, 'Midtown', 'Manhattan'),
                    (102, 'Newark monitor', NULL, 'AirNow', true, 40.72, -74.30, NULL, NULL, 'Outside NYC'),
                    (103, 'Rooftop sensor', NULL, 'AirGradient', false, 40.76, -73.99, 1, 'Midtown', 'Manhattan'))
                  t(location_id, location_name, locality, provider, is_monitor, latitude, longitude, zone_id, zone, borough))
            TO {q(silver / 'air_locations.parquet')} (FORMAT parquet)"""
    )
    con.close()


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("data")
    build_silver(root)
    s = Settings(local_data_dir=root, taxi_start_month="2025-01", taxi_end_month="2025-01", _env_file=None)
    built = local_etl.gold(s, lambda _: None)
    os.replace(built, s.duckdb_path)
    return root


@pytest.fixture(scope="session")
def analytics(data_dir):
    from analytics import Analytics
    from db import LocalDatabase

    return Analytics(LocalDatabase(data_dir / "warehouse.duckdb"), cache_seconds=0)


@pytest.fixture
def openaq_bronze(tmp_path) -> Path:
    """Bronze OpenAQ files in the documented v3 response shape."""

    def hour(utc, local, v):
        return {
            "value": v,
            "parameter": {"id": 7, "name": "no2", "units": "ppm"},
            "period": {"label": "1hour", "interval": "01:00:00",
                       "datetimeFrom": {"utc": utc, "local": local}, "datetimeTo": {"utc": utc, "local": local}},
            "coverage": {"percentCoverage": 100.0},
            "summary": None,
        }

    aq = tmp_path / "bronze" / "openaq"
    (aq / "hours" / "sensor_11").mkdir(parents=True)
    (aq / "hours" / "sensor_12").mkdir(parents=True)
    (aq / "locations.json").write_text(json.dumps([
        {"id": 1, "name": "Midtown", "locality": None, "provider": {"id": 1, "name": "AirNow"}, "isMonitor": True,
         "coordinates": {"latitude": 40.75, "longitude": -73.98}, "sensors": []},
        {"id": 2, "name": "Newark", "locality": None, "provider": {"id": 1, "name": "AirNow"}, "isMonitor": True,
         "coordinates": {"latitude": 40.72, "longitude": -74.30}, "sensors": []},
    ]), encoding="utf-8")
    (aq / "hours" / "sensor_11" / "2025-12.json").write_text(json.dumps({
        "location_id": 1, "sensor_id": 11, "parameter": {"id": 7, "name": "no2", "units": "ppm"},
        "results": [
            hour("2025-12-01T05:00:00Z", "2025-12-01T00:00:00-05:00", 0.021),
            hour("2025-12-01T05:00:00Z", "2025-12-01T00:00:00-05:00", 0.021),  # duplicate hour
            hour("2025-12-01T06:00:00Z", "2025-12-01T01:00:00-05:00", -999),   # sentinel
        ],
    }), encoding="utf-8")
    (aq / "hours" / "sensor_12" / "2025-12.json").write_text(json.dumps({
        "location_id": 2, "sensor_id": 12, "parameter": {"id": 2, "name": "pm25", "units": "µg/m³"},
        "results": [hour("2025-12-01T05:00:00Z", "2025-12-01T00:00:00-05:00", 8.5)],
    }), encoding="utf-8")
    write_zone_shapefile(tmp_path / "bronze" / "taxi_zones.zip")
    (tmp_path / "silver").mkdir()
    return tmp_path


def write_zone_shapefile(dest: Path) -> None:
    """One square 'Midtown' zone (~2 km) around 40.75,-73.98 in EPSG:2263, like the TLC file."""
    import io
    import zipfile

    import shapefile
    from pyproj import Transformer

    t = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True)
    x, y = t.transform(-73.98, 40.75)
    d = 3300  # feet
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    w = shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON)
    w.field("LocationID", "N")
    w.field("zone", "C")
    w.field("borough", "C")
    w.poly([[(x - d, y - d), (x - d, y + d), (x + d, y + d), (x + d, y - d), (x - d, y - d)]])
    w.record(161, "Midtown Center", "Manhattan")
    w.close()
    with zipfile.ZipFile(dest, "w") as zf:
        for ext, buf in (("shp", shp), ("shx", shx), ("dbf", dbf)):
            zf.writestr(f"taxi_zones/taxi_zones.{ext}", buf.getvalue())
