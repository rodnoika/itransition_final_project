"""Local medallion ETL: Bronze (raw files) -> Silver (clean Parquet) -> Gold (DuckDB star schema).

This mirrors the Fabric implementation so the API and UI can run without a Fabric workspace:
  Fabric                                   Local
  Files/bronze/... (Lakehouse)             data/bronze/...
  silver_* Delta tables (PySpark)          data/silver/*.parquet (DuckDB SQL)
  wh_analytics.gold.* (Warehouse T-SQL)    data/gold.duckdb, schema gold
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Callable

import duckdb

from ingest import sources
from ingest.geo import ZoneLocator
from settings import Settings

log = logging.getLogger(__name__)
Progress = Callable[[str], None]

@dataclass
class Paths:
    root: Path

    @property
    def bronze(self) -> Path:
        return self.root / "bronze"

    @property
    def silver(self) -> Path:
        return self.root / "silver"

    @property
    def gold(self) -> Path:
        return self.root / "warehouse.duckdb"  # catalog "warehouse", schema "gold"


def _q(p: Path) -> str:
    """Path as a DuckDB string literal (forward slashes, quotes escaped)."""
    return "'" + p.as_posix().replace("'", "''") + "'"


# =========================================================================== Bronze


def bronze_taxi(s: Settings, progress: Progress) -> None:
    sources.land_taxi_months(s.taxi_months(), Paths(s.local_data_dir).bronze, progress, s.trip_services)


def bronze_reference(s: Settings, progress: Progress) -> None:
    bronze = Paths(s.local_data_dir).bronze
    sources.land_worldbank(s.gdp_countries, bronze, progress)
    start, _ = s.window()
    # Start a month early so the first days of the window can carry a rate forward.
    sources.land_ecb_fx(start - timedelta(days=31), bronze, progress)


def bronze_openaq(s: Settings, progress: Progress) -> None:
    if not s.openaq_api_key:
        progress("openaq: SKIPPED, OPENAQ_API_KEY is not set in backend/.env")
        return
    sources.land_openaq(
        s.openaq_api_key,
        s.openaq_center_lat,
        s.openaq_center_lon,
        s.openaq_radius_m,
        s.taxi_months(),
        Paths(s.local_data_dir).bronze,
        progress,
    )


# =========================================================================== Silver

# Bump when the trip cleaning rules change: existing Silver trip files are then rebuilt.
SILVER_TRIPS_VERSION = "2"

# Ride-hail companies in the high-volume for-hire (fhvhv) files.
FHV_COMPANIES = {"HV0003": "uber", "HV0005": "lyft"}


def _trip_select(source: str, cols: set[str]) -> str:
    """SELECT list that maps one TLC file layout onto the unified Silver trip schema."""

    def c(name: str, typ: str) -> str:
        return f"CAST({name} AS {typ})" if name.lower() in cols else f"CAST(NULL AS {typ})"

    def z(name: str) -> str:  # optional money column, 0 when absent or null
        return f"coalesce(CAST({name} AS DOUBLE), 0)" if name.lower() in cols else "0"

    if source in ("yellow", "green"):
        pre = "tpep" if source == "yellow" else "lpep"
        fields = {
            "service": f"'{source}'",
            "vendor_id": c("VendorID", "INTEGER"),
            "pickup_ts": c(f"{pre}_pickup_datetime", "TIMESTAMP"),
            "dropoff_ts": c(f"{pre}_dropoff_datetime", "TIMESTAMP"),
            "pu_location_id": c("PULocationID", "INTEGER"),
            "do_location_id": c("DOLocationID", "INTEGER"),
            "passenger_count": c("passenger_count", "INTEGER"),
            "trip_distance_mi": c("trip_distance", "DOUBLE"),
            "payment_type": c("payment_type", "INTEGER"),
            "fare_amount": c("fare_amount", "DOUBLE"),
            "tip_amount": c("tip_amount", "DOUBLE"),
            "tolls_amount": c("tolls_amount", "DOUBLE"),
            "congestion_surcharge": c("congestion_surcharge", "DOUBLE"),
            "airport_fee": c("airport_fee", "DOUBLE"),
            "cbd_congestion_fee": c("cbd_congestion_fee", "DOUBLE"),
            "total_amount": c("total_amount", "DOUBLE"),
        }
    elif source == "fhvhv":
        company = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in FHV_COMPANIES.items())
        fields = {
            "service": f"CASE hvfhs_license_num {company} ELSE 'fhv_other' END",
            "vendor_id": "CAST(NULL AS INTEGER)",
            "pickup_ts": c("pickup_datetime", "TIMESTAMP"),
            "dropoff_ts": c("dropoff_datetime", "TIMESTAMP"),
            "pu_location_id": c("PULocationID", "INTEGER"),
            "do_location_id": c("DOLocationID", "INTEGER"),
            "passenger_count": "CAST(NULL AS INTEGER)",      # not reported for ride-hail
            "trip_distance_mi": c("trip_miles", "DOUBLE"),
            "payment_type": "CAST(NULL AS INTEGER)",
            "fare_amount": c("base_passenger_fare", "DOUBLE"),
            "tip_amount": c("tips", "DOUBLE"),
            "tolls_amount": c("tolls", "DOUBLE"),
            "congestion_surcharge": c("congestion_surcharge", "DOUBLE"),
            "airport_fee": c("airport_fee", "DOUBLE"),
            "cbd_congestion_fee": c("cbd_congestion_fee", "DOUBLE"),
            # What the rider paid, comparable to yellow/green total_amount (driver_pay excluded).
            "total_amount": " + ".join([
                z("base_passenger_fare"), z("tolls"), z("bcf"), z("sales_tax"),
                z("congestion_surcharge"), z("airport_fee"), z("tips"), z("cbd_congestion_fee"),
            ]),
        }
    else:
        raise ValueError(f"unknown TLC service {source!r}")
    return ",\n      ".join(f"{expr} AS {name}" for name, expr in fields.items())


SILVER_TRIPS = """
COPY (
  WITH typed AS (
    SELECT
      {select}
    FROM read_parquet({file})
  )
  SELECT DISTINCT
    *,
    CAST(pickup_ts AS DATE)                                        AS pickup_date,
    CAST(hour(pickup_ts) AS INTEGER)                               AS pickup_hour,
    date_diff('second', pickup_ts, dropoff_ts) / 60.0              AS duration_min
  FROM typed
  WHERE strftime(pickup_ts, '%Y-%m') = '{month}'               -- drop stray 2009/next-month rows
    AND trip_distance_mi > 0 AND trip_distance_mi <= 200
    AND fare_amount >= 0 AND total_amount >= 0 AND total_amount <= 1000
    AND date_diff('second', pickup_ts, dropoff_ts) BETWEEN 60 AND 6 * 3600
) TO {dest} (FORMAT parquet)
"""


def silver_trips(con: duckdb.DuckDBPyConnection, s: Settings, p: Paths, progress: Progress) -> None:
    """Bronze trip files -> silver/trips/source=<service>/source_month=<YYYY-MM>/data.parquet.

    One file at a time keeps memory bounded (an Uber/Lyft month is ~20M trips). A month is
    skipped when its Silver file is newer than the Bronze file and the rules version matches.
    """
    root = p.silver / "trips"
    marker = root / "_version"
    if not marker.exists() or marker.read_text().strip() != SILVER_TRIPS_VERSION:
        shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(p.silver / "taxi_trips", ignore_errors=True)  # pre-v2 layout (yellow only)
    root.mkdir(parents=True, exist_ok=True)
    marker.write_text(SILVER_TRIPS_VERSION)

    months = s.taxi_months()
    todo = [(src, m) for src in s.trip_services for m in months]
    missing = [f"{src}_{m}" for src, m in todo if not (p.bronze / "taxi" / f"{src}_tripdata_{m}.parquet").exists()]
    if missing:
        raise RuntimeError(f"Bronze trip files missing, run bronze_taxi first: {missing[:3]}")
    built = skipped = 0
    for i, (src, month) in enumerate(todo, 1):
        bronze = p.bronze / "taxi" / f"{src}_tripdata_{month}.parquet"
        dest = root / f"source={src}" / f"source_month={month}" / "data.parquet"
        if dest.exists() and dest.stat().st_mtime >= bronze.stat().st_mtime:
            skipped += 1
            continue
        cols = {r[0].lower() for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({_q(bronze)})").fetchall()}
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        con.execute(SILVER_TRIPS.format(select=_trip_select(src, cols), file=_q(bronze), month=month, dest=_q(tmp)))
        tmp.replace(dest)
        built += 1
        if src == "fhvhv" or i % 12 == 0:
            progress(f"silver trips {src} {month} ({i}/{len(todo)})")
    for d in root.glob("source=*"):  # services removed from TRIP_SERVICES
        if d.name.split("=", 1)[1] not in s.trip_services:
            shutil.rmtree(d, ignore_errors=True)
    n = con.execute(
        f"SELECT source, count(*) FROM read_parquet({_q(root / '**' / '*.parquet')}, hive_partitioning = true) GROUP BY 1 ORDER BY 1"
    ).fetchall()
    progress(f"silver trips: built {built}, unchanged {skipped}; " + ", ".join(f"{k} {v:,}" for k, v in n))


SILVER_AIR_HOURLY = """
COPY (
  WITH files AS (
    SELECT location_id, sensor_id, parameter, unnest(results) AS r
    FROM read_json({files}, format = 'auto', maximum_object_size = 268435456,
                   columns = {{location_id: 'BIGINT', sensor_id: 'BIGINT',
                              parameter: 'STRUCT(id BIGINT, name VARCHAR, units VARCHAR)',
                              results: 'JSON[]'}})
  ),
  flat AS (
    SELECT
      location_id, sensor_id,
      parameter.name                                                   AS parameter,
      parameter.units                                                  AS units_raw,
      CAST(r ->> '$.value' AS DOUBLE)                                  AS value_raw,
      CAST(left(r ->> '$.period.datetimeFrom.utc', 19) AS TIMESTAMP)   AS ts_utc,
      CAST(left(r ->> '$.period.datetimeFrom.local', 19) AS TIMESTAMP) AS ts_local,
      CAST(r ->> '$.coverage.percentCoverage' AS DOUBLE)               AS coverage_pct
    FROM files
  )
  SELECT DISTINCT ON (sensor_id, ts_utc)
    location_id, sensor_id, parameter, ts_utc, ts_local,
    CAST(ts_local AS DATE)              AS local_date,
    CAST(hour(ts_local) AS INTEGER)     AS local_hour,
    value_raw, units_raw, coverage_pct,
    -- Standard units: PM2.5 in µg/m³, gases in ppb (25 °C conversion factors for µg/m³).
    CASE
      WHEN parameter = 'pm25' THEN value_raw
      WHEN lower(units_raw) = 'ppm' THEN value_raw * 1000
      WHEN lower(units_raw) = 'ppb' THEN value_raw
      WHEN parameter = 'no2' THEN value_raw / 1.88
      WHEN parameter = 'o3'  THEN value_raw / 1.96
    END                                 AS value_std,
    CASE WHEN parameter = 'pm25' THEN 'µg/m³' ELSE 'ppb' END AS units_std
  FROM flat
  WHERE value_raw IS NOT NULL AND value_raw >= 0 AND value_raw < 1000
  ORDER BY sensor_id, ts_utc
) TO {dest} (FORMAT parquet)
"""


AIR_LOCATION_COLUMNS = (
    "location_id BIGINT, location_name VARCHAR, locality VARCHAR, provider VARCHAR, is_monitor BOOLEAN, "
    "latitude DOUBLE, longitude DOUBLE, zone_id INTEGER, zone VARCHAR, borough VARCHAR"
)
AIR_LOCATION_COLUMNS_EMPTY = (
    "SELECT NULL::BIGINT location_id, NULL::VARCHAR location_name, NULL::VARCHAR locality, NULL::VARCHAR provider, "
    "NULL::BOOLEAN is_monitor, NULL::DOUBLE latitude, NULL::DOUBLE longitude, NULL::INTEGER zone_id, "
    "NULL::VARCHAR zone, NULL::VARCHAR borough WHERE false"
)


def _silver_air_locations(con: duckdb.DuckDBPyConnection, p: Paths) -> None:
    """Stations with OpenAQ's monitor flag and the TLC taxi zone that contains them.

    is_monitor = regulatory reference monitor (AirNow); False = low-cost sensor (AirGradient, Clarity).
    Stations outside every taxi zone (New Jersey, Long Island) get borough 'Outside NYC'.
    """
    locator = ZoneLocator(p.bronze / "taxi_zones.zip")
    locations = json.loads((p.bronze / "openaq" / "locations.json").read_text(encoding="utf-8"))
    rows = []
    for loc in locations:
        c = loc.get("coordinates") or {}
        z = locator.locate(c.get("latitude"), c.get("longitude"))
        rows.append((
            int(loc["id"]), loc.get("name"), loc.get("locality"), (loc.get("provider") or {}).get("name"),
            bool(loc.get("isMonitor")), c.get("latitude"), c.get("longitude"),
            z.location_id if z else None, z.zone if z else None, z.borough if z else "Outside NYC",
        ))
    con.execute(f"CREATE OR REPLACE TEMP TABLE _air_locations ({AIR_LOCATION_COLUMNS})")
    if rows:
        con.executemany(f"INSERT INTO _air_locations VALUES ({', '.join('?' * 10)})", rows)
    con.execute(f"COPY _air_locations TO {_q(p.silver / 'air_locations.parquet')} (FORMAT parquet)")



def silver(s: Settings, progress: Progress) -> None:
    p = Paths(s.local_data_dir)
    p.silver.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET preserve_insertion_order = false")

    # An Uber/Lyft month is ~20M rows; DISTINCT over all columns needs room. Fewer threads means
    # smaller per-thread hash tables, and DuckDB spills the rest to temp_directory.
    con.execute("SET memory_limit = '8GB'")
    con.execute("SET threads = 6")
    con.execute(f"SET temp_directory = {_q(p.root / 'duckdb_tmp')}")

    # ---- trips (yellow, green, Uber/Lyft)
    silver_trips(con, s, p, progress)

    # ---- zones
    con.execute(
        f"""COPY (SELECT CAST(LocationID AS INTEGER) AS location_id, Borough AS borough,
                         Zone AS zone, service_zone
                  FROM read_csv({_q(p.bronze / 'taxi_zone_lookup.csv')}, header = true))
            TO {_q(p.silver / 'taxi_zones.parquet')} (FORMAT parquet)"""
    )

    # ---- FX (USD per 1 EUR, business days)
    con.execute(
        f"""COPY (SELECT CAST(TIME_PERIOD AS DATE) AS rate_date, CAST(OBS_VALUE AS DOUBLE) AS usd_per_eur
                  FROM read_csv({_q(p.bronze / 'ecb' / 'usd_eur.csv')}, header = true, all_varchar = true)
                  WHERE OBS_VALUE IS NOT NULL AND OBS_VALUE <> ''
                  ORDER BY 1)
            TO {_q(p.silver / 'fx_daily.parquet')} (FORMAT parquet)"""
    )

    # ---- GDP
    con.execute(
        f"""COPY (SELECT DISTINCT countryiso3code AS country_code, country.value AS country_name,
                         CAST(date AS INTEGER) AS year, CAST(value AS DOUBLE) AS gdp_usd
                  FROM read_json({_q(p.bronze / 'worldbank' / 'gdp.json')}, format = 'array')
                  WHERE value IS NOT NULL)
            TO {_q(p.silver / 'gdp_yearly.parquet')} (FORMAT parquet)"""
    )
    progress("silver reference tables: zones, fx_daily, gdp_yearly")
    silver_air(con, p, progress)
    con.close()


def silver_air(con: duckdb.DuckDBPyConnection, p: Paths, progress: Progress) -> None:
    """OpenAQ Bronze JSON -> silver air_quality_hourly + air_locations (empty tables if no data)."""
    aq = p.bronze / "openaq"
    hour_files = sorted((aq / "hours").glob("sensor_*/*.json")) if aq.exists() else []
    if hour_files:
        con.execute(
            SILVER_AIR_HOURLY.format(
                files=_q(aq / "hours" / "sensor_*" / "*.json"),
                dest=_q(p.silver / "air_quality_hourly.parquet"),
            )
        )
        _silver_air_locations(con, p)
        n = con.execute(f"SELECT count(*) FROM {_q(p.silver / 'air_quality_hourly.parquet')}").fetchone()[0]
        progress(f"silver air_quality_hourly: {n:,} sensor-hours")
    else:
        # Empty tables with the right schema so Gold and the API still work.
        con.execute(
            f"""COPY (SELECT NULL::BIGINT location_id, NULL::BIGINT sensor_id, NULL::VARCHAR parameter,
                             NULL::TIMESTAMP ts_utc, NULL::TIMESTAMP ts_local, NULL::DATE local_date,
                             NULL::INTEGER local_hour, NULL::DOUBLE value_raw, NULL::VARCHAR units_raw,
                             NULL::DOUBLE coverage_pct, NULL::DOUBLE value_std, NULL::VARCHAR units_std
                      WHERE false) TO {_q(p.silver / 'air_quality_hourly.parquet')} (FORMAT parquet)"""
        )
        con.execute(
            f"""COPY (SELECT * FROM ({AIR_LOCATION_COLUMNS_EMPTY}))
                TO {_q(p.silver / 'air_locations.parquet')} (FORMAT parquet)"""
        )
        progress("silver air quality: no bronze OpenAQ data, wrote empty tables")


# =========================================================================== Gold

GOLD_SQL = """
CREATE SCHEMA gold;

CREATE TABLE gold.DimDate AS
SELECT
  CAST(strftime(d, '%Y%m%d') AS INTEGER) AS DateKey,
  CAST(d AS DATE)                        AS FullDate,
  CAST(year(d) AS INTEGER)               AS CalendarYear,
  CAST(quarter(d) AS INTEGER)            AS CalendarQuarter,
  CAST(month(d) AS INTEGER)              AS MonthOfYear,
  strftime(d, '%B')                      AS MonthName,
  strftime(d, '%Y-%m')                   AS YearMonth,
  CAST(day(d) AS INTEGER)                AS DayOfMonth,
  CAST(isodow(d) AS INTEGER)             AS DayOfWeek,
  strftime(d, '%A')                      AS DayName,
  isodow(d) >= 6                         AS IsWeekend
FROM range(DATE '{start}', DATE '{end}' + INTERVAL 1 DAY, INTERVAL 1 DAY) t(d);

CREATE TABLE gold.DimZone AS
SELECT location_id AS ZoneKey, borough AS Borough, zone AS ZoneName, service_zone AS ServiceZone
FROM read_parquet({zones});

CREATE TABLE gold.DimAirLocation AS
SELECT location_id AS LocationKey, location_name AS LocationName, borough AS Borough,
       zone_id AS ZoneKey, zone AS ZoneName, provider AS Provider,
       CAST(is_monitor AS INTEGER) AS IsMonitor,       -- 1 = regulatory monitor, 0 = low-cost sensor
       latitude AS Latitude, longitude AS Longitude
FROM read_parquet({air_locations});

-- One row per calendar day; weekends/holidays carry the last published ECB rate forward.
CREATE TABLE gold.DimFX AS
SELECT dd.DateKey, dd.FullDate,
       fx.usd_per_eur            AS UsdPerEur,
       1.0 / fx.usd_per_eur      AS EurPerUsd,
       fx.rate_date <> dd.FullDate AS IsCarriedForward
FROM gold.DimDate dd
ASOF LEFT JOIN read_parquet({fx}) fx ON dd.FullDate >= fx.rate_date;

CREATE TABLE gold.DimGDP AS
SELECT country_code AS CountryCode, country_name AS CountryName, year AS CalendarYear,
       gdp_usd AS GdpUsd,
       100.0 * (gdp_usd / lag(gdp_usd) OVER (PARTITION BY country_code ORDER BY year) - 1) AS GdpGrowthPct
FROM read_parquet({gdp});

-- Trip services: yellow and green cabs, Uber and Lyft (TLC high-volume for-hire records).
CREATE TABLE gold.DimService AS
SELECT * FROM (VALUES
  ('yellow',    'Yellow cab', 'Taxi',      1),
  ('green',     'Green cab',  'Taxi',      2),
  ('uber',      'Uber',       'Ride-hail', 3),
  ('lyft',      'Lyft',       'Ride-hail', 4),
  ('fhv_other', 'Other high-volume for-hire', 'Ride-hail', 5)
) t(ServiceKey, ServiceName, ServiceGroup, SortOrder);

CREATE TABLE gold.FactTaxiDaily AS
SELECT CAST(strftime(pickup_date, '%Y%m%d') AS INTEGER) AS DateKey,
       pu_location_id                AS PickupZoneKey,
       service                       AS Service,
       count(*)                      AS Trips,
       sum(passenger_count)          AS Passengers,
       sum(trip_distance_mi)         AS TripDistanceMi,
       sum(duration_min)             AS DurationMin,
       sum(fare_amount)              AS FareUsd,
       sum(tip_amount)               AS TipUsd,
       sum(total_amount)             AS TotalUsd
FROM read_parquet({trips}, hive_partitioning = true)
GROUP BY ALL;

CREATE TABLE gold.FactTaxiHourly AS
SELECT CAST(strftime(t.pickup_date, '%Y%m%d') AS INTEGER) AS DateKey,
       t.pickup_hour                 AS HourOfDay,
       coalesce(z.borough, 'Unknown') AS PickupBorough,
       t.service                     AS Service,
       count(*)                      AS Trips,
       sum(t.total_amount)           AS TotalUsd
FROM read_parquet({trips}, hive_partitioning = true) t
LEFT JOIN read_parquet({zones}) z ON z.location_id = t.pu_location_id
GROUP BY ALL;

CREATE TABLE gold.FactAirQualityHourly AS
SELECT CAST(strftime(local_date, '%Y%m%d') AS INTEGER) AS DateKey,
       local_hour                    AS HourOfDay,
       location_id                   AS LocationKey,
       parameter                     AS Parameter,
       avg(value_std)                AS Value,
       any_value(units_std)          AS Units
FROM read_parquet({air})
WHERE local_date BETWEEN DATE '{start}' AND DATE '{end}'
GROUP BY ALL;

CREATE TABLE gold.FactAirQualityDaily AS
SELECT DateKey, LocationKey, Parameter,
       avg(Value)                    AS AvgValue,
       max(Value)                    AS MaxValue,
       count(*)                      AS HoursObserved,
       any_value(Units)              AS Units
FROM gold.FactAirQualityHourly
GROUP BY ALL;
"""


def gold(s: Settings, progress: Progress) -> Path:
    """Build the star schema into a temp file, then swap it in atomically."""
    p = Paths(s.local_data_dir)
    start, end = s.window()
    tmp = p.root / "warehouse_building.duckdb"
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    # ~580M Silver trips are aggregated here; cap memory and let DuckDB spill.
    con.execute("SET memory_limit = '8GB'")
    con.execute("SET threads = 6")
    con.execute("SET preserve_insertion_order = false")
    con.execute(f"SET temp_directory = {_q(p.root / 'duckdb_tmp')}")
    con.execute(
        GOLD_SQL.format(
            start=start.isoformat(),
            end=end.isoformat(),
            zones=_q(p.silver / "taxi_zones.parquet"),
            air_locations=_q(p.silver / "air_locations.parquet"),
            fx=_q(p.silver / "fx_daily.parquet"),
            gdp=_q(p.silver / "gdp_yearly.parquet"),
            trips=_q(p.silver / "trips" / "**" / "*.parquet"),
            air=_q(p.silver / "air_quality_hourly.parquet"),
        )
    )
    counts = {
        t: con.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0]
        for t in ("FactTaxiDaily", "FactTaxiHourly", "FactAirQualityDaily", "DimFX", "DimGDP")
    }
    con.close()
    progress("gold: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()))
    return tmp


STEPS: dict[str, Callable[[Settings, Progress], object]] = {
    "bronze_taxi": bronze_taxi,
    "bronze_reference": bronze_reference,
    "bronze_openaq": bronze_openaq,
    "silver": silver,
    "gold": gold,
}
