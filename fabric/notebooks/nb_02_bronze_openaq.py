# %% [markdown]
# # nb_02_bronze_openaq — land OpenAQ v3 hourly air-quality data in Bronze
#
# Default lakehouse: **lh_mobility**. Writes:
# - `Files/bronze/openaq/locations.json` — all stations within 25 km of central Manhattan
# - `Files/bronze/openaq/hours/sensor_<id>/<YYYY-MM>.json` — raw `/v3/sensors/{id}/hours` pages
#
# Needs an OpenAQ API key (header `X-API-Key`). Store it in Azure Key Vault and set
# `key_vault_url` / `key_vault_secret`, or pass `api_key` from the pipeline as a secure parameter.
# Free tier: 60 requests/minute, 2,000/hour; the client paces itself at ~57/minute.
# One request covers one sensor-month (≤ 744 hours < 1000-row page limit).

# %% tags=["parameters"]
start_month = "2024-10"
end_month = "2026-09"
api_key = ""                       # leave empty to read from Key Vault
key_vault_url = ""                 # e.g. https://kv-mobility.vault.azure.net/
key_vault_secret = "openaq-api-key"
center_lat, center_lon, radius_m = 40.7128, -74.0060, 25000
parameters = "pm25,no2,o3"

# %%
import json
import os
import time
from datetime import date

import requests

BRONZE = "/lakehouse/default/Files/bronze/openaq"
API = "https://api.openaq.org/v3"

if not api_key and key_vault_url:
    from notebookutils import mssparkutils
    api_key = mssparkutils.credentials.getSecret(key_vault_url, key_vault_secret)
if not api_key:
    raise ValueError("No OpenAQ API key: set api_key or key_vault_url/key_vault_secret")

session = requests.Session()
session.headers["X-API-Key"] = api_key
_last = [0.0]


def get(path, params):
    for attempt in range(6):
        wait = 1.05 - (time.monotonic() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
        try:
            r = session.get(API + path, params=params, timeout=(30, 120))
        except (requests.ConnectionError, requests.Timeout):
            time.sleep(5 * 2 ** attempt)   # connection reset or timeout: back off and retry
            continue
        if r.status_code == 401:
            raise PermissionError("OpenAQ rejected the API key (401)")
        if r.status_code in (408, 429) or r.status_code >= 500:
            reset = r.headers.get("x-ratelimit-reset", "")
            time.sleep(min(float(reset) if reset.isdigit() else 5 * 2 ** attempt, 300))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"OpenAQ kept failing for {path} {params}")


def paginate(path, params, limit=1000):
    page = 1
    while True:
        results = get(path, {**params, "limit": limit, "page": page}).get("results") or []
        yield from results
        if len(results) < limit:
            return
        page += 1


def month_range(start, end):
    y, m = map(int, start.split("-"))
    ye, me = map(int, end.split("-"))
    while (y, m) <= (ye, me):
        yield f"{y:04d}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


# %%
os.makedirs(BRONZE, exist_ok=True)
locations = list(paginate("/locations", {"coordinates": f"{center_lat:.4f},{center_lon:.4f}", "radius": radius_m}))
with open(f"{BRONZE}/locations.json", "w", encoding="utf-8") as fh:
    json.dump(locations, fh)

wanted = set(parameters.split(","))
sensors = [(loc, s) for loc in locations for s in loc.get("sensors", []) if s["parameter"]["name"] in wanted]
print(f"{len(locations)} locations, {len(sensors)} sensors for {sorted(wanted)}")

# %%
today = date.today()
months = list(month_range(start_month, end_month))
requests_made = 0
for loc, sensor in sensors:
    first_seen = ((loc.get("datetimeFirst") or {}).get("utc") or "0000")[:7]
    last_seen = ((loc.get("datetimeLast") or {}).get("utc") or "9999")[:7]
    for month in months:
        if month < first_seen or month > last_seen:
            continue
        y, m = map(int, month.split("-"))
        start, end = date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
        dest = f"{BRONZE}/hours/sensor_{sensor['id']}/{month}.json"
        if os.path.exists(dest) and end <= today:
            continue  # completed month already landed
        rows = list(paginate(f"/sensors/{sensor['id']}/hours",
                             {"datetime_from": start.isoformat(), "datetime_to": end.isoformat()}))
        requests_made += 1
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump({"location_id": loc["id"], "sensor_id": sensor["id"],
                       "parameter": sensor["parameter"], "results": rows}, fh)
print(f"fetched {requests_made} sensor-months")
