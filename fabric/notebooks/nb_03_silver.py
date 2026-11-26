# %% [markdown]
# # nb_03_silver - standardize, clean, deduplicate and enrich Bronze into Silver Delta tables
#
# Default lakehouse: **lh_mobility**. Reads `Files/bronze/...` and the Dataflow Gen2 tables
# `bronze_worldbank_gdp` and `bronze_ecb_fx`; writes:
#
# | table                      | grain                         |
# |----------------------------|-------------------------------|
# | silver_trips               | one clean trip: yellow, green, Uber, Lyft (partitioned by source, source_month) |
# | silver_taxi_zones          | TLC zone                      |
# | silver_air_quality_hourly  | sensor × hour (standard units)|
# | silver_air_locations       | OpenAQ station + taxi zone, monitor flag |
# | silver_fx_daily            | calendar day (rate carried forward over weekends) |
# | silver_gdp_yearly          | country × year                |
# | silver_dim_date            | calendar day                  |
#
# The cleaning rules match backend/src/ingest/local_etl.py; keep both in sync.

# %% tags=["parameters"]
start_month = "2024-10"
end_month = "2026-09"
months_to_process = ""   # comma list (e.g. "2026-09") to rebuild only those trip partitions; "" = all
trip_services = "yellow,green,fhvhv"   # TLC files to read: yellow cabs, green cabs, Uber/Lyft

# %%
from functools import reduce

from pyspark.sql import Window
from pyspark.sql import functions as F

spark.conf.set("spark.sql.session.timeZone", "UTC")   # keep TLC wall-clock times as-is

BRONZE = "Files/bronze"


def month_range(start, end):
    y, m = map(int, start.split("-"))
    ye, me = map(int, end.split("-"))
    while (y, m) <= (ye, me):
        yield f"{y:04d}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def datekey(col):
    return (F.year(col) * 10000 + F.month(col) * 100 + F.dayofmonth(col)).cast("int")


# %% [markdown]
# ## Trips: yellow cabs, green cabs, Uber and Lyft
# One unified schema for all TLC services (`service` = yellow | green | uber | lyft | fhv_other).
# Files are read one by one: column names and types drift across years and services.
# For Uber/Lyft (fhvhv files) `total_amount` is what the rider paid: base fare + tolls + black car
# fund + sales tax + congestion/airport/CBD fees + tips (driver pay excluded). Same rules as
# `backend/src/ingest/local_etl.py::_trip_select`.

# %%
months = [m.strip() for m in months_to_process.split(",") if m.strip()] or list(month_range(start_month, end_month))
services = [x.strip() for x in trip_services.split(",") if x.strip()]
FHV_COMPANIES = {"HV0003": "uber", "HV0005": "lyft"}


def read_month(source, month):
    df = spark.read.parquet(f"{BRONZE}/taxi/{source}_tripdata_{month}.parquet")
    cols = {c.lower(): c for c in df.columns}

    def c(name, typ):
        return F.col(cols[name.lower()]).cast(typ) if name.lower() in cols else F.lit(None).cast(typ)

    def z(name):
        return F.coalesce(c(name, "double"), F.lit(0.0))

    if source in ("yellow", "green"):
        pre = "tpep" if source == "yellow" else "lpep"
        fields = [
            F.lit(source).alias("service"),
            c("VendorID", "int").alias("vendor_id"),
            c(f"{pre}_pickup_datetime", "timestamp").alias("pickup_ts"),
            c(f"{pre}_dropoff_datetime", "timestamp").alias("dropoff_ts"),
            c("PULocationID", "int").alias("pu_location_id"),
            c("DOLocationID", "int").alias("do_location_id"),
            c("passenger_count", "int").alias("passenger_count"),
            c("trip_distance", "double").alias("trip_distance_mi"),
            c("payment_type", "int").alias("payment_type"),
            c("fare_amount", "double").alias("fare_amount"),
            c("tip_amount", "double").alias("tip_amount"),
            c("tolls_amount", "double").alias("tolls_amount"),
            c("congestion_surcharge", "double").alias("congestion_surcharge"),
            c("airport_fee", "double").alias("airport_fee"),
            c("cbd_congestion_fee", "double").alias("cbd_congestion_fee"),
            c("total_amount", "double").alias("total_amount"),
        ]
    else:  # fhvhv
        company = F.col(cols["hvfhs_license_num"])
        service = F.lit("fhv_other")
        for code, name in FHV_COMPANIES.items():
            service = F.when(company == code, F.lit(name)).otherwise(service)
        fields = [
            service.alias("service"),
            F.lit(None).cast("int").alias("vendor_id"),
            c("pickup_datetime", "timestamp").alias("pickup_ts"),
            c("dropoff_datetime", "timestamp").alias("dropoff_ts"),
            c("PULocationID", "int").alias("pu_location_id"),
            c("DOLocationID", "int").alias("do_location_id"),
            F.lit(None).cast("int").alias("passenger_count"),
            c("trip_miles", "double").alias("trip_distance_mi"),
            F.lit(None).cast("int").alias("payment_type"),
            c("base_passenger_fare", "double").alias("fare_amount"),
            c("tips", "double").alias("tip_amount"),
            c("tolls", "double").alias("tolls_amount"),
            c("congestion_surcharge", "double").alias("congestion_surcharge"),
            c("airport_fee", "double").alias("airport_fee"),
            c("cbd_congestion_fee", "double").alias("cbd_congestion_fee"),
            (z("base_passenger_fare") + z("tolls") + z("bcf") + z("sales_tax") + z("congestion_surcharge")
             + z("airport_fee") + z("tips") + z("cbd_congestion_fee")).alias("total_amount"),
        ]
    return df.select(*fields).withColumn("source", F.lit(source)).withColumn("source_month", F.lit(month))


raw = reduce(lambda a, b: a.unionByName(b), [read_month(src, m) for src in services for m in months])
duration_s = F.col("dropoff_ts").cast("long") - F.col("pickup_ts").cast("long")
trips = (
    raw.where(F.date_format("pickup_ts", "yyyy-MM") == F.col("source_month"))   # stray 2009/next-month rows
    .where((F.col("trip_distance_mi") > 0) & (F.col("trip_distance_mi") <= 200))
    .where((F.col("fare_amount") >= 0) & (F.col("total_amount") >= 0) & (F.col("total_amount") <= 1000))
    .where(duration_s.between(60, 6 * 3600))
    .dropDuplicates()
    .withColumn("pickup_date", F.to_date("pickup_ts"))
    .withColumn("pickup_datekey", datekey(F.col("pickup_ts")))
    .withColumn("pickup_hour", F.hour("pickup_ts"))
    .withColumn("duration_min", duration_s / 60.0)
)

writer = trips.write.format("delta").mode("overwrite").partitionBy("source", "source_month")
if months_to_process:
    writer = writer.option("partitionOverwriteMode", "dynamic")
writer.option("overwriteSchema", "true" if not months_to_process else "false").saveAsTable("silver_trips")
spark.table("silver_trips").groupBy("service").count().show()

# %%
(
    spark.read.option("header", True).csv(f"{BRONZE}/taxi_zone_lookup.csv")
    .select(
        F.col("LocationID").cast("int").alias("location_id"),
        F.col("Borough").alias("borough"),
        F.col("Zone").alias("zone"),
        F.col("service_zone"),
    )
    .write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_taxi_zones")
)

# %% [markdown]
# ## Date dimension and FX (USD per 1 EUR, carried forward over weekends/holidays)

# %%
first_day = f"{start_month}-01"
y, m = map(int, end_month.split("-"))
last_day = F.date_sub(F.to_date(F.lit(f"{y + (m == 12):04d}-{m % 12 + 1:02d}-01")), 1)

dim_date = (
    spark.range(1)
    .select(F.explode(F.sequence(F.to_date(F.lit(first_day)), last_day)).alias("full_date"))
    .select(
        datekey(F.col("full_date")).alias("date_key"),
        "full_date",
        F.year("full_date").alias("calendar_year"),
        F.quarter("full_date").alias("calendar_quarter"),
        F.month("full_date").alias("month_of_year"),
        F.date_format("full_date", "MMMM").alias("month_name"),
        F.date_format("full_date", "yyyy-MM").alias("year_month"),
        F.dayofmonth("full_date").alias("day_of_month"),
        ((F.dayofweek("full_date") + 5) % 7 + 1).alias("day_of_week"),   # 1 = Monday
        F.date_format("full_date", "EEEE").alias("day_name"),
        F.dayofweek("full_date").isin(1, 7).alias("is_weekend"),
    )
)
dim_date.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_dim_date")

fx = (
    spark.table("bronze_ecb_fx")
    .select(F.to_date("rate_date").alias("rate_date"), F.col("usd_per_eur").cast("double").alias("usd_per_eur"))
    .where(F.col("usd_per_eur").isNotNull())
    .dropDuplicates(["rate_date"])
)
w = Window.orderBy("full_date").rowsBetween(Window.unboundedPreceding, 0)
fx_daily = (
    dim_date.select("date_key", "full_date")
    .join(fx, F.col("full_date") == F.col("rate_date"), "left")
    .withColumn("usd_per_eur_ff", F.last("usd_per_eur", ignorenulls=True).over(w))
    .select(
        "date_key", "full_date",
        F.col("usd_per_eur_ff").alias("usd_per_eur"),
        (1.0 / F.col("usd_per_eur_ff")).alias("eur_per_usd"),
        F.col("rate_date").isNull().alias("is_carried_forward"),
    )
)
# Note: the first days of the window need an ECB rate on or before start_month-01; the
# Dataflow loads from one month earlier for that reason.
fx_daily.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_fx_daily")

# %%
gw = Window.partitionBy("country_code").orderBy("year")
(
    spark.table("bronze_worldbank_gdp")
    .select(
        F.col("country_code"), F.col("country_name"),
        F.col("year").cast("int").alias("year"), F.col("gdp_usd").cast("double").alias("gdp_usd"),
    )
    .where(F.col("gdp_usd").isNotNull())
    .dropDuplicates(["country_code", "year"])
    .withColumn("gdp_growth_pct", 100 * (F.col("gdp_usd") / F.lag("gdp_usd").over(gw) - 1))
    .write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_gdp_yearly")
)

# %% [markdown]
# ## Air quality
# Standard units: PM2.5 in µg/m³; NO₂ and O₃ in ppb (ppm × 1000, or µg/m³ ÷ 1.88 / 1.96 at 25 °C).
# Each station is placed in the TLC taxi zone that contains it (point in polygon on the official
# shapefile); stations outside every zone (New Jersey, Long Island) get "Outside NYC".
# `is_monitor` is OpenAQ's flag for regulatory reference monitors (AirNow); low-cost sensors
# (AirGradient, Clarity) are kept but the API leaves them out of averages.
# The zone lookup uses only the Python standard library, so no Environment is needed.

# %%
aq_raw = spark.read.option("multiLine", True).json(f"{BRONZE}/openaq/hours/*/*.json")
r = F.col("r")
aq = (
    aq_raw.select("location_id", "sensor_id", F.col("parameter.name").alias("parameter"),
                  F.col("parameter.units").alias("units_raw"), F.explode("results").alias("r"))
    .select(
        F.col("location_id").cast("long"), F.col("sensor_id").cast("long"), "parameter", "units_raw",
        r["value"].cast("double").alias("value_raw"),
        F.to_timestamp(F.substring(r["period"]["datetimeFrom"]["utc"], 1, 19)).alias("ts_utc"),
        F.to_timestamp(F.substring(r["period"]["datetimeFrom"]["local"], 1, 19)).alias("ts_local"),
        r["coverage"]["percentCoverage"].cast("double").alias("coverage_pct"),
    )
    .where(F.col("value_raw").isNotNull() & (F.col("value_raw") >= 0) & (F.col("value_raw") < 1000))
    .dropDuplicates(["sensor_id", "ts_utc"])
    .withColumn("local_date", F.to_date("ts_local"))
    .withColumn("local_datekey", datekey(F.col("ts_local")))
    .withColumn("local_hour", F.hour("ts_local"))
    .withColumn(
        "value_std",
        F.when(F.col("parameter") == "pm25", F.col("value_raw"))
        .when(F.lower("units_raw") == "ppm", F.col("value_raw") * 1000)
        .when(F.lower("units_raw") == "ppb", F.col("value_raw"))
        .when(F.col("parameter") == "no2", F.col("value_raw") / 1.88)
        .when(F.col("parameter") == "o3", F.col("value_raw") / 1.96),
    )
    .withColumn("units_std", F.when(F.col("parameter") == "pm25", F.lit("µg/m³")).otherwise(F.lit("ppb")))
)
aq.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_air_quality_hourly")

# %%
import json
import math
import os
import struct
import zipfile

# Station -> taxi zone with the standard library only (no Environment needed).
# Matches pyshp + pyproj + shapely on all OpenAQ stations and 20,000 random points.
FILES = "/lakehouse/default/Files/bronze" if os.path.exists("/lakehouse/default/Files") else BRONZE


def read_zones(zip_path):
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        member = lambda ext: zf.read(next(n for n in names if n.lower().endswith(ext)))  # noqa: E731
        shp, dbf = member(".shp"), member(".dbf")
    n_rec, hdr_len, rec_len = struct.unpack("<IHH", dbf[4:12])
    fields, pos = [], 32
    while dbf[pos] != 0x0D:
        fields.append((dbf[pos:pos + 11].split(b"\0")[0].decode(), dbf[pos + 16]))
        pos += 32
    records = []
    for i in range(n_rec):
        row, off, rec = dbf[hdr_len + i * rec_len + 1:hdr_len + (i + 1) * rec_len], 0, {}
        for name, width in fields:
            rec[name] = row[off:off + width].decode("latin-1").strip()
            off += width
        records.append(rec)
    shapes, pos = [], 100
    while pos < len(shp):
        size = struct.unpack(">i", shp[pos + 4:pos + 8])[0] * 2
        body = shp[pos + 8:pos + 8 + size]
        pos += 8 + size
        if struct.unpack("<i", body[:4])[0] != 5:  # 5 = polygon
            shapes.append(([], None))
            continue
        bbox = struct.unpack("<4d", body[4:36])
        n_parts, n_points = struct.unpack("<2i", body[36:44])
        parts = list(struct.unpack(f"<{n_parts}i", body[44:44 + 4 * n_parts])) + [n_points]
        pts = struct.unpack(f"<{2 * n_points}d", body[44 + 4 * n_parts:44 + 4 * n_parts + 16 * n_points])
        shapes.append(([[(pts[2 * k], pts[2 * k + 1]) for k in range(parts[j], parts[j + 1])] for j in range(n_parts)], bbox))
    return list(zip(records, shapes))


# EPSG:2263, the TLC shapefile CRS: NAD83 / New York Long Island (US feet), Lambert conformal conic on GRS80
_A, _F = 6378137.0, 1 / 298.257222101
_E = math.sqrt(2 * _F - _F * _F)
_LAT1, _LAT2, _LAT0, _LON0 = map(math.radians, (41 + 2 / 60, 40 + 40 / 60, 40 + 10 / 60, -74.0))
_m = lambda p: math.cos(p) / math.sqrt(1 - (_E * math.sin(p)) ** 2)  # noqa: E731
_t = lambda p: math.tan(math.pi / 4 - p / 2) / ((1 - _E * math.sin(p)) / (1 + _E * math.sin(p))) ** (_E / 2)  # noqa: E731
_N = (math.log(_m(_LAT1)) - math.log(_m(_LAT2))) / (math.log(_t(_LAT1)) - math.log(_t(_LAT2)))
_FF = _m(_LAT1) / (_N * _t(_LAT1) ** _N)
_RHO0 = _A * _FF * _t(_LAT0) ** _N
_US_FT = 1200 / 3937


def to_stateplane(lon, lat):
    rho = _A * _FF * _t(math.radians(lat)) ** _N
    theta = _N * (math.radians(lon) - _LON0)
    return (300000.0 + rho * math.sin(theta)) / _US_FT, (_RHO0 - rho * math.cos(theta)) / _US_FT


def inside(x, y, rings):
    hit = False  # even-odd rule over all rings handles holes and multi-part zones
    for ring in rings:
        j = len(ring) - 1
        for i in range(len(ring)):
            (xi, yi), (xj, yj) = ring[i], ring[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                hit = not hit
            j = i
    return hit


zones = read_zones(f"{FILES}/taxi_zones.zip")


def locate(lat, lon):
    if lat is None or lon is None:
        return None
    x, y = to_stateplane(lon, lat)
    return next(
        (rec for rec, (rings, b) in zones if b and b[0] <= x <= b[2] and b[1] <= y <= b[3] and inside(x, y, rings)),
        None,
    )


with open(f"{FILES}/openaq/locations.json", encoding="utf-8") as fh:
    locations = json.load(fh)
rows = []
for loc in locations:
    c = loc.get("coordinates") or {}
    z = locate(c.get("latitude"), c.get("longitude"))
    rows.append((
        int(loc["id"]), loc.get("name"), loc.get("locality"), (loc.get("provider") or {}).get("name"),
        bool(loc.get("isMonitor")), c.get("latitude"), c.get("longitude"),
        int(z["LocationID"]) if z else None, z["zone"] if z else None, z["borough"] if z else "Outside NYC",
    ))
(
    spark.createDataFrame(
        rows,
        "location_id long, location_name string, locality string, provider string, is_monitor boolean, "
        "latitude double, longitude double, zone_id int, zone string, borough string",
    )
    .write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable("silver_air_locations")
)
print("silver_air_quality_hourly:", spark.table("silver_air_quality_hourly").count())
