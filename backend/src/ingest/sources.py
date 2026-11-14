"""Clients for the four public sources. Each function lands raw data (Bronze) unchanged.

The Fabric notebooks in /fabric/notebooks contain the same logic; keep them in sync.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

log = logging.getLogger(__name__)

TRIP_URL = "https://d37ci6vzurychx.cloudfront.net/trip-data/{service}_tripdata_{month}.parquet"
# TLC trip record services: yellow cabs, green (boro) cabs, high-volume for-hire (Uber, Lyft).
TRIP_SERVICES = ("yellow", "green", "fhvhv")
ZONES_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
ZONES_SHP_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zones.zip"  # EPSG:2263 shapefile
WORLDBANK_URL = "https://api.worldbank.org/v2/country/{country}/indicator/NY.GDP.MKTP.CD"
ECB_URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A"
OPENAQ_URL = "https://api.openaq.org/v3"

# OpenAQ parameter names we keep (pm25 µg/m³, no2/o3 in ppm or µg/m³ depending on provider).
OPENAQ_PARAMETERS = ("pm25", "no2", "o3")

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    pass


def _download(client: httpx.Client, url: str, dest: Path) -> int:
    """Stream url to dest atomically. Returns bytes written."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    size = 0
    with client.stream("GET", url) as r:
        r.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)
                size += len(chunk)
    for attempt in range(5):  # Windows refuses the rename while another process reads dest
        try:
            tmp.replace(dest)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(2)
    return size


def _fresh(path: Path, max_age_days: int = 30) -> bool:
    return path.exists() and path.stat().st_size > 0 and time.time() - path.stat().st_mtime < max_age_days * 86400


# --------------------------------------------------------------------------- NYC TLC


def land_taxi_months(
    months: list[str],
    bronze_dir: Path,
    progress: Progress = _noop,
    services: tuple[str, ...] | list[str] = TRIP_SERVICES,
) -> list[Path]:
    """Download monthly TLC trip Parquet files per service. Existing files are kept (idempotent)."""
    out: list[Path] = []
    with httpx.Client(timeout=httpx.Timeout(30, read=600), follow_redirects=True) as client:
        for service in services:
            for i, month in enumerate(months, 1):
                dest = bronze_dir / "taxi" / f"{service}_tripdata_{month}.parquet"
                if dest.exists() and dest.stat().st_size > 0:
                    progress(f"{service} {month}: already landed ({i}/{len(months)})")
                else:
                    size = _download(client, TRIP_URL.format(service=service, month=month), dest)
                    progress(f"{service} {month}: downloaded {size / 1e6:.0f} MB ({i}/{len(months)})")
                out.append(dest)
        # Zone reference files change rarely: refresh them monthly.
        for url, name in ((ZONES_URL, "taxi_zone_lookup.csv"), (ZONES_SHP_URL, "taxi_zones.zip")):
            if not _fresh(bronze_dir / name):
                _download(client, url, bronze_dir / name)
        progress("taxi zone lookup and boundaries: up to date")
    return out


# --------------------------------------------------------------------------- World Bank


def fetch_worldbank_gdp(country: str) -> list[dict[str, Any]]:
    """All yearly GDP (current US$) observations for one country, newest first."""
    rows: list[dict[str, Any]] = []
    page, pages = 1, 1
    with httpx.Client(timeout=60) as client:
        while page <= pages:
            r = client.get(
                WORLDBANK_URL.format(country=country),
                params={"format": "json", "per_page": 100, "page": page},
            )
            r.raise_for_status()
            meta, data = r.json()
            pages = int(meta["pages"])
            rows.extend(data or [])
            page += 1
    return rows


def land_worldbank(countries: list[str], bronze_dir: Path, progress: Progress = _noop) -> Path:
    rows = [row for c in countries for row in fetch_worldbank_gdp(c)]
    dest = bronze_dir / "worldbank" / "gdp.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(rows), encoding="utf-8")
    progress(f"world bank GDP: {len(rows)} rows for {', '.join(countries)}")
    return dest


# --------------------------------------------------------------------------- ECB


def land_ecb_fx(start: date, bronze_dir: Path, progress: Progress = _noop) -> Path:
    """ECB reference rate: USD per 1 EUR, business days only."""
    with httpx.Client(timeout=60) as client:
        r = client.get(ECB_URL, params={"format": "csvdata", "startPeriod": start.isoformat()})
        r.raise_for_status()
    dest = bronze_dir / "ecb" / "usd_eur.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(r.content)  # raw bytes: write_text would turn CRLF into CR CR LF on Windows
    n = sum(1 for _ in csv.DictReader(io.StringIO(r.text)))
    progress(f"ECB FX: {n} daily rates since {start}")
    return dest


# --------------------------------------------------------------------------- OpenAQ


class OpenAQError(RuntimeError):
    pass


class OpenAQClient:
    """Minimal OpenAQ v3 client with pagination and rate-limit backoff.

    Free tier: 60 requests/minute, 2000/hour. Pages hold up to 1000 rows.
    """

    def __init__(self, api_key: str, *, min_interval_s: float = 1.05):
        if not api_key:
            raise OpenAQError(
                "OPENAQ_API_KEY is not set. Create a key at https://explore.openaq.org/register "
                "and add OPENAQ_API_KEY=... to backend/.env"
            )
        self._client = httpx.Client(
            base_url=OPENAQ_URL, headers={"X-API-Key": api_key}, timeout=httpx.Timeout(30, read=120)
        )
        self._min_interval = min_interval_s
        self._last = 0.0

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "OpenAQClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(6):
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self._client.get(path, params=params)
            except httpx.TransportError as exc:  # connection reset, timeout, DNS blip
                delay = 2 ** attempt * 5
                log.warning("OpenAQ %s on %s, retrying in %.0fs", type(exc).__name__, path, delay)
                time.sleep(delay)
                continue
            if r.status_code == 401:
                raise OpenAQError("OpenAQ rejected the API key (HTTP 401). Check OPENAQ_API_KEY.")
            if r.status_code == 429 or r.status_code >= 500 or r.status_code == 408:
                reset = r.headers.get("x-ratelimit-reset") or r.headers.get("retry-after")
                delay = float(reset) if reset and reset.isdigit() else 2 ** attempt * 5
                log.warning("OpenAQ %s on %s, retrying in %.0fs", r.status_code, path, delay)
                time.sleep(min(delay, 300))
                continue
            r.raise_for_status()
            return r.json()
        raise OpenAQError(f"OpenAQ request kept failing: {path} {params}")

    def paginate(self, path: str, params: dict[str, Any], limit: int = 1000) -> Iterator[dict]:
        page = 1
        while True:
            body = self.get(path, {**params, "limit": limit, "page": page})
            results = body.get("results") or []
            yield from results
            if len(results) < limit:
                return
            page += 1

    def locations(self, lat: float, lon: float, radius_m: int) -> list[dict]:
        return list(
            self.paginate(
                "/locations",
                {"coordinates": f"{lat:.4f},{lon:.4f}", "radius": min(radius_m, 25_000)},
            )
        )


def land_openaq(
    api_key: str | None,
    lat: float,
    lon: float,
    radius_m: int,
    months: list[str],
    bronze_dir: Path,
    progress: Progress = _noop,
) -> Path:
    """Land station metadata and hourly averages (one raw JSON file per sensor-month).

    Completed months already on disk are skipped, so re-runs only fetch new data.
    """
    root = bronze_dir / "openaq"
    root.mkdir(parents=True, exist_ok=True)
    today = date.today()
    with OpenAQClient(api_key or "") as aq:
        locations = aq.locations(lat, lon, radius_m)
        (root / "locations.json").write_text(json.dumps(locations), encoding="utf-8")
        sensors = [
            (loc, s)
            for loc in locations
            for s in loc.get("sensors", [])
            if s["parameter"]["name"] in OPENAQ_PARAMETERS
        ]
        progress(f"openaq: {len(locations)} locations, {len(sensors)} pm25/no2/o3 sensors")
        first = months[0]
        for n, (loc, sensor) in enumerate(sensors, 1):
            last_seen = ((loc.get("datetimeLast") or {}).get("utc") or "9999")[:7]
            first_seen = ((loc.get("datetimeFirst") or {}).get("utc") or "0000")[:7]
            fetched = 0
            for month in months:
                if month < first_seen or month > last_seen or month < first:
                    continue
                y, m = map(int, month.split("-"))
                start = date(y, m, 1)
                end = date(y + (m == 12), m % 12 + 1, 1)
                dest = root / "hours" / f"sensor_{sensor['id']}" / f"{month}.json"
                if dest.exists() and end <= today:
                    continue
                rows = list(
                    aq.paginate(
                        f"/sensors/{sensor['id']}/hours",
                        {"datetime_from": start.isoformat(), "datetime_to": end.isoformat()},
                    )
                )
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(
                    json.dumps(
                        {
                            "location_id": loc["id"],
                            "sensor_id": sensor["id"],
                            "parameter": sensor["parameter"],
                            "results": rows,
                        }
                    ),
                    encoding="utf-8",
                )
                fetched += 1
            progress(f"openaq sensor {sensor['id']} ({loc['name']}): {fetched} new months ({n}/{len(sensors)})")
    return root
