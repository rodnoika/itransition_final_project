# %% [markdown]
# # nb_01_bronze_taxi - land NYC TLC trip Parquet files (yellow, green, Uber/Lyft) in Bronze
#
# Default lakehouse: **lh_mobility**. Writes `Files/bronze/taxi/{yellow,green,fhvhv}_tripdata_YYYY-MM.parquet`
# plus `Files/bronze/taxi_zone_lookup.csv` and `taxi_zones.zip` (zone boundaries). Months already landed are skipped, so the daily
# pipeline run only downloads the newly published month (TLC publishes with ~2 months lag).
#
# This notebook replaces a ForEach + Copy activity: TLC serves plain HTTPS files and a notebook
# avoids creating an HTTP connection object in the workspace. See fabric/README.md for the
# Copy-activity variant.

# %% tags=["parameters"]
start_month = "2024-10"
end_month = "2026-09"   # set to "" to auto-detect the latest published month
trip_services = "yellow,green,fhvhv"   # fhvhv = Uber/Lyft, ~500 MB per month

# %%
import os
import requests

BRONZE = "/lakehouse/default/Files/bronze"
TAXI_URL = "https://d37ci6vzurychx.cloudfront.net/trip-data/{service}_tripdata_{month}.parquet"
ZONES_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
ZONES_SHP_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zones.zip"   # boundaries, EPSG:2263


def month_range(start, end):
    y, m = map(int, start.split("-"))
    ye, me = map(int, end.split("-"))
    while (y, m) <= (ye, me):
        yield f"{y:04d}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def latest_published(start):
    """Walk forward from start until TLC returns 403/404 for a month."""
    last = None
    for month in month_range(start, "2099-12"):
        r = requests.head(TAXI_URL.format(service="yellow", month=month), timeout=30)
        if r.status_code != 200:
            return last
        last = month
    return last


def download(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with requests.get(url, stream=True, timeout=(30, 300)) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    os.replace(tmp, dest)
    return os.path.getsize(dest)


# %%
end = end_month or latest_published(start_month)
landed, skipped = [], []
for service in [x.strip() for x in trip_services.split(",") if x.strip()]:
    for month in month_range(start_month, end):
        dest = f"{BRONZE}/taxi/{service}_tripdata_{month}.parquet"
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            skipped.append(f"{service} {month}")
            continue
        size = download(TAXI_URL.format(service=service, month=month), dest)
        landed.append(f"{service} {month}")
        print(f"{service} {month}: {size / 1e6:.0f} MB")

download(ZONES_URL, f"{BRONZE}/taxi_zone_lookup.csv")
download(ZONES_SHP_URL, f"{BRONZE}/taxi_zones.zip")
print(f"landed {len(landed)} months, skipped {len(skipped)} already present, window {start_month}..{end}")

# %%
# Return the processed window to the calling pipeline (read via @activity('...').output.result.exitValue).
import json
from notebookutils import mssparkutils

mssparkutils.notebook.exit(json.dumps({"start_month": start_month, "end_month": end, "landed": landed}))
