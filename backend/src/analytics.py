"""Dashboard queries over the gold star schema, plus the correlation maths.

Date filters use DateKey integers (yyyymmdd) so both drivers bind them the same way.
Aggregations that need ranking, ratios or statistics happen in Python on small results.
"""

from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Sequence

from db import Database, Row

NYC_BOROUGHS = ("Manhattan", "Brooklyn", "Queens", "Bronx", "Staten Island")
PARAMETERS = {
    "pm25": {"label": "PM2.5", "units": "µg/m³", "guideline": 15.0, "guideline_label": "WHO 24-h guideline"},
    "no2": {"label": "NO₂", "units": "ppb", "guideline": 13.3, "guideline_label": "WHO 24-h guideline (25 µg/m³)"},
    "o3": {"label": "O₃", "units": "ppb", "guideline": 51.0, "guideline_label": "WHO 8-h guideline (100 µg/m³)"},
}


# API service filter -> gold Service codes. Codes are inlined from this whitelist, never from input.
SERVICES: dict[str, tuple[str, ...] | None] = {
    "all": None,
    "yellow": ("yellow",),
    "green": ("green",),
    "rideshare": ("uber", "lyft", "fhv_other"),
}


def _svc(alias: str, service: str) -> str:
    codes = SERVICES[service]
    return "" if codes is None else f" AND {alias}.Service IN ({', '.join(repr(c) for c in codes)})"


def datekey(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _clean(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(sxx * syy)


def strength(r: float | None) -> str:
    if r is None:
        return "insufficient data"
    a = abs(r)
    label = "negligible" if a < 0.1 else "weak" if a < 0.3 else "moderate" if a < 0.5 else "strong"
    return f"{label} {'positive' if r > 0 else 'negative'}" if a >= 0.1 else label


class Analytics:
    MAX_ENTRIES = 2000

    def __init__(self, db: Database, cache_seconds: int = 300):
        self.db = db
        self.ttl = cache_seconds
        self._cache: dict[tuple, tuple[float, list[Row]]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ plumbing

    def q(self, sql: str, params: Iterable[Any] = ()) -> list[Row]:
        key = (sql, tuple(params))
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        rows = [{k: _clean(v) for k, v in r.items()} for r in self.db.query(sql, key[1])]
        with self._lock:
            self._cache[key] = (now, rows)
            if len(self._cache) > self.MAX_ENTRIES:  # custom date ranges are unbounded: drop the oldest quarter
                for old in sorted(self._cache, key=lambda k: self._cache[k][0])[: self.MAX_ENTRIES // 4]:
                    del self._cache[old]
        return rows

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    # ------------------------------------------------------------------ metadata

    def coverage(self) -> dict[str, Any]:
        taxi = self.q(
            "SELECT MIN(d.FullDate) AS first_date, MAX(d.FullDate) AS last_date "
            "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey"
        )[0]
        air = self.q(
            "SELECT MIN(d.FullDate) AS first_date, MAX(d.FullDate) AS last_date, "
            "COUNT(DISTINCT a.LocationKey) AS locations, "
            "COUNT(DISTINCT CASE WHEN l.IsMonitor = 1 AND l.Borough <> 'Outside NYC' THEN a.LocationKey END) AS nyc_monitors "
            "FROM gold.FactAirQualityDaily a JOIN gold.DimDate d ON d.DateKey = a.DateKey "
            "JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey"
        )[0]
        fx = self.q(
            "SELECT MIN(FullDate) AS first_date, MAX(FullDate) AS last_date "
            "FROM gold.DimFX WHERE UsdPerEur IS NOT NULL"
        )[0]
        gdp = self.q(
            "SELECT CountryCode AS country, MIN(CalendarYear) AS first_year, MAX(CalendarYear) AS last_year "
            "FROM gold.DimGDP GROUP BY CountryCode"
        )
        return {"taxi": taxi, "air_quality": air, "fx": fx, "gdp": gdp, "parameters": PARAMETERS}

    def default_range(self) -> tuple[date, date]:
        c = self.coverage()["taxi"]
        if not c["first_date"]:
            today = date.today()
            return today, today
        return date.fromisoformat(c["first_date"]), date.fromisoformat(c["last_date"])

    # ------------------------------------------------------------------ mobility

    def mobility_summary(self, start: date, end: date, service: str = "all") -> dict[str, Any]:
        r = self.q(
            "SELECT SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd, SUM(f.FareUsd) AS fare_usd, "
            "SUM(f.TipUsd) AS tip_usd, SUM(f.TripDistanceMi) AS distance_mi, SUM(f.DurationMin) AS duration_min, "
            "COUNT(DISTINCT f.DateKey) AS days "
            f"FROM gold.FactTaxiDaily f WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)}",
            (datekey(start), datekey(end)),
        )[0]
        trips = _num(r["trips"]) or 0
        days = r["days"] or 0
        return {
            "trips": trips,
            "days": days,
            "trips_per_day": trips / days if days else None,
            "revenue_usd": _num(r["revenue_usd"]),
            "avg_fare_usd": (_num(r["fare_usd"]) or 0) / trips if trips else None,
            "avg_total_usd": (_num(r["revenue_usd"]) or 0) / trips if trips else None,
            "avg_distance_mi": (_num(r["distance_mi"]) or 0) / trips if trips else None,
            "avg_duration_min": (_num(r["duration_min"]) or 0) / trips if trips else None,
            "tip_share": (_num(r["tip_usd"]) or 0) / (_num(r["fare_usd"]) or 1) if trips else None,
        }

    def mobility_daily(self, start: date, end: date, service: str = "all") -> list[Row]:
        rows = self.q(
            "SELECT d.FullDate AS date, d.IsWeekend AS is_weekend, SUM(f.Trips) AS trips, "
            "SUM(f.TotalUsd) AS revenue_usd, SUM(f.FareUsd) AS fare_usd "
            "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey "
            f"WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)} GROUP BY d.FullDate, d.IsWeekend ORDER BY d.FullDate",
            (datekey(start), datekey(end)),
        )
        return [
            {**r, "is_weekend": bool(r["is_weekend"]), "avg_fare_usd": r["fare_usd"] / r["trips"] if r["trips"] else None}
            for r in rows
        ]

    def mobility_hourly(self, start: date, end: date, service: str = "all") -> list[Row]:
        rows = self.q(
            "SELECT h.HourOfDay AS hour, d.IsWeekend AS is_weekend, SUM(h.Trips) AS trips, "
            "COUNT(DISTINCT h.DateKey) AS days "
            "FROM gold.FactTaxiHourly h JOIN gold.DimDate d ON d.DateKey = h.DateKey "
            f"WHERE h.DateKey BETWEEN ? AND ?{_svc('h', service)} GROUP BY h.HourOfDay, d.IsWeekend",
            (datekey(start), datekey(end)),
        )
        out = {h: {"hour": h, "weekday": None, "weekend": None} for h in range(24)}
        for r in rows:
            out[r["hour"]]["weekend" if r["is_weekend"] else "weekday"] = r["trips"] / r["days"]
        return list(out.values())

    def mobility_zones(self, start: date, end: date, limit: int = 15, service: str = "all") -> list[Row]:
        rows = self.q(
            "SELECT z.ZoneKey AS zone_id, z.ZoneName AS zone, z.Borough AS borough, "
            "SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd "
            "FROM gold.FactTaxiDaily f JOIN gold.DimZone z ON z.ZoneKey = f.PickupZoneKey "
            f"WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)} GROUP BY z.ZoneKey, z.ZoneName, z.Borough",
            (datekey(start), datekey(end)),
        )
        total = sum(r["trips"] for r in rows) or 1
        rows.sort(key=lambda r: r["trips"], reverse=True)
        return [{**r, "share": r["trips"] / total} for r in rows[:limit]]

    def mobility_boroughs(self, start: date, end: date, service: str = "all") -> list[Row]:
        rows = self.q(
            "SELECT z.Borough AS borough, SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd "
            "FROM gold.FactTaxiDaily f JOIN gold.DimZone z ON z.ZoneKey = f.PickupZoneKey "
            f"WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)} GROUP BY z.Borough",
            (datekey(start), datekey(end)),
        )
        return sorted(rows, key=lambda r: r["trips"], reverse=True)

    def mobility_monthly(self, start: date, end: date, service: str = "all") -> list[Row]:
        return self.q(
            "SELECT d.YearMonth AS month, SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd, "
            "COUNT(DISTINCT f.DateKey) AS days "
            "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey "
            f"WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)} GROUP BY d.YearMonth ORDER BY d.YearMonth",
            (datekey(start), datekey(end)),
        )

    def mobility_services(self, start: date, end: date) -> dict[str, Any]:
        """Trips and money per service (yellow, green, Uber, Lyft), in total and per month."""
        totals = self.q(
            "SELECT s.ServiceKey AS service, s.ServiceName AS name, s.ServiceGroup AS service_group, "
            "MIN(s.SortOrder) AS sort_order, SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd, "
            "SUM(f.FareUsd) AS fare_usd, SUM(f.TripDistanceMi) AS distance_mi, SUM(f.DurationMin) AS duration_min "
            "FROM gold.FactTaxiDaily f JOIN gold.DimService s ON s.ServiceKey = f.Service "
            "WHERE f.DateKey BETWEEN ? AND ? GROUP BY s.ServiceKey, s.ServiceName, s.ServiceGroup",
            (datekey(start), datekey(end)),
        )
        all_trips = sum(r["trips"] for r in totals) or 1
        totals = sorted(
            (
                {
                    "service": r["service"], "name": r["name"], "group": r["service_group"],
                    "trips": r["trips"], "share": r["trips"] / all_trips, "revenue_usd": r["revenue_usd"],
                    "avg_total_usd": r["revenue_usd"] / r["trips"], "avg_fare_usd": r["fare_usd"] / r["trips"],
                    "avg_distance_mi": r["distance_mi"] / r["trips"], "avg_duration_min": r["duration_min"] / r["trips"],
                    "sort_order": r["sort_order"],
                }
                for r in totals if r["trips"]
            ),
            key=lambda r: r["sort_order"],
        )
        monthly_rows = self.q(
            "SELECT d.YearMonth AS month, f.Service AS service, SUM(f.Trips) AS trips "
            "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey "
            "WHERE f.DateKey BETWEEN ? AND ? GROUP BY d.YearMonth, f.Service ORDER BY d.YearMonth",
            (datekey(start), datekey(end)),
        )
        months: dict[str, dict[str, Any]] = {}
        for r in monthly_rows:
            months.setdefault(r["month"], {"month": r["month"]})[r["service"]] = r["trips"]
        return {"totals": totals, "monthly": list(months.values())}

    # ------------------------------------------------------------------ air quality

    def air_scope(self, start: date, end: date, parameter: str) -> dict[str, str]:
        """Which stations make up the "city" level for a pollutant.

        Regulatory monitors inside NYC when any report the pollutant in the range; otherwise
        (NO2 in OpenAQ today) regulatory monitors within the 25 km search radius. Low-cost
        sensors never enter averages: their network changes month to month.
        """
        n = self.q(
            "SELECT COUNT(DISTINCT a.LocationKey) AS n FROM gold.FactAirQualityDaily a "
            "JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey "
            "WHERE a.Parameter = ? AND a.DateKey BETWEEN ? AND ? AND l.IsMonitor = 1 AND l.Borough <> 'Outside NYC'",
            (parameter, datekey(start), datekey(end)),
        )[0]["n"]
        if n:
            return {"area": "nyc", "where": "l.IsMonitor = 1 AND l.Borough <> 'Outside NYC'",
                    "label": f"{n} regulatory monitors inside NYC"}
        return {"area": "metro", "where": "l.IsMonitor = 1",
                "label": "regulatory monitors within 25 km of Manhattan, because no monitor inside NYC reports this pollutant"}

    def air_locations(self, start: date, end: date, parameter: str) -> list[Row]:
        rows = self.q(
            "SELECT l.LocationKey AS location_id, l.LocationName AS name, l.Borough AS borough, "
            "l.ZoneName AS zone, l.IsMonitor AS is_monitor, "
            "l.Provider AS provider, l.Latitude AS lat, l.Longitude AS lon, "
            "AVG(a.AvgValue) AS avg_value, MAX(a.MaxValue) AS max_hourly, COUNT(*) AS days "
            "FROM gold.FactAirQualityDaily a JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey "
            "WHERE a.Parameter = ? AND a.DateKey BETWEEN ? AND ? "
            "GROUP BY l.LocationKey, l.LocationName, l.Borough, l.ZoneName, l.IsMonitor, l.Provider, l.Latitude, l.Longitude",
            (parameter, datekey(start), datekey(end)),
        )
        rows = [{**r, "is_monitor": bool(r["is_monitor"])} for r in rows]
        return sorted(rows, key=lambda r: r["avg_value"] or 0, reverse=True)

    def _air_city_daily(self, start: date, end: date, parameter: str) -> list[Row]:
        """Daily mean across the stations in air_scope()."""
        scope = self.air_scope(start, end, parameter)
        return self.q(
            "SELECT d.FullDate AS date, AVG(a.AvgValue) AS value, MAX(a.MaxValue) AS max_hourly, "
            "COUNT(DISTINCT a.LocationKey) AS stations "
            "FROM gold.FactAirQualityDaily a "
            "JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey "
            "JOIN gold.DimDate d ON d.DateKey = a.DateKey "
            f"WHERE a.Parameter = ? AND a.DateKey BETWEEN ? AND ? AND {scope['where']} "
            "GROUP BY d.FullDate ORDER BY d.FullDate",
            (parameter, datekey(start), datekey(end)),
        )

    def _air_borough_daily(self, start: date, end: date, parameter: str) -> list[Row]:
        """Daily mean per borough, regulatory monitors inside NYC only."""
        return self.q(
            "SELECT d.FullDate AS date, l.Borough AS borough, AVG(a.AvgValue) AS value "
            "FROM gold.FactAirQualityDaily a "
            "JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey "
            "JOIN gold.DimDate d ON d.DateKey = a.DateKey "
            "WHERE a.Parameter = ? AND a.DateKey BETWEEN ? AND ? AND l.IsMonitor = 1 AND l.Borough <> 'Outside NYC' "
            "GROUP BY d.FullDate, l.Borough ORDER BY d.FullDate",
            (parameter, datekey(start), datekey(end)),
        )

    def air_daily(self, start: date, end: date, parameter: str) -> dict[str, Any]:
        scope = self.air_scope(start, end, parameter)
        city = self._air_city_daily(start, end, parameter)
        meta = PARAMETERS[parameter]
        values = [r["value"] for r in city if r["value"] is not None]
        return {
            "parameter": parameter,
            **meta,
            "area": scope["area"],
            "area_label": scope["label"],
            "city": city,
            "by_borough": self._air_borough_daily(start, end, parameter),
            "summary": {
                "days": len(values),
                "mean": sum(values) / len(values) if values else None,
                "max_daily": max(values) if values else None,
                "days_over_guideline": sum(v > meta["guideline"] for v in values),
            },
        }

    def air_hourly(self, start: date, end: date, parameter: str) -> list[Row]:
        scope = self.air_scope(start, end, parameter)
        return self.q(
            "SELECT h.HourOfDay AS hour, AVG(h.Value) AS value "
            "FROM gold.FactAirQualityHourly h JOIN gold.DimAirLocation l ON l.LocationKey = h.LocationKey "
            f"WHERE h.Parameter = ? AND h.DateKey BETWEEN ? AND ? AND {scope['where']} "
            "GROUP BY h.HourOfDay ORDER BY h.HourOfDay",
            (parameter, datekey(start), datekey(end)),
        )

    def _air_by(self, group: str, start: date, end: date, parameter: str) -> list[Row]:
        """Average level per DimDate attribute (YearMonth, CalendarYear) for one pollutant."""
        scope = self.air_scope(start, end, parameter)
        return self.q(
            f"SELECT d.{group} AS period, AVG(a.AvgValue) AS value "
            "FROM gold.FactAirQualityDaily a "
            "JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey "
            "JOIN gold.DimDate d ON d.DateKey = a.DateKey "
            f"WHERE a.Parameter = ? AND a.DateKey BETWEEN ? AND ? AND {scope['where']} "
            f"GROUP BY d.{group} ORDER BY d.{group}",
            (parameter, datekey(start), datekey(end)),
        )

    def air_monthly(self, start: date, end: date) -> list[Row]:
        return [
            {"month": r["period"], "parameter": p, "value": r["value"]}
            for p in PARAMETERS
            for r in self._air_by("YearMonth", start, end, p)
        ]

    # ------------------------------------------------------------------ correlation

    def correlation(self, start: date, end: date, parameter: str, service: str = "all") -> dict[str, Any]:
        scope = self.air_scope(start, end, parameter)
        trips = {r["date"]: r for r in self.mobility_daily(start, end, service)}
        air = {r["date"]: r["value"] for r in self._air_city_daily(start, end, parameter)}
        series = [
            {"date": d, "trips": t["trips"], "value": air.get(d), "is_weekend": t["is_weekend"]}
            for d, t in sorted(trips.items())
        ]
        paired = [(s["trips"], s["value"]) for s in series if s["value"] is not None]
        weekday = [(s["trips"], s["value"]) for s in series if s["value"] is not None and not s["is_weekend"]]
        r_all = pearson([p[0] for p in paired], [p[1] for p in paired])
        r_wd = pearson([p[0] for p in weekday], [p[1] for p in weekday])
        vals = sorted(v for _, v in paired)
        p90 = vals[int(0.9 * (len(vals) - 1))] if vals else None
        for s in series:
            s["spike"] = p90 is not None and s["value"] is not None and s["value"] >= p90
        spike_trips = [s["trips"] for s in series if s["spike"]]
        other_trips = [s["trips"] for s in series if s["value"] is not None and not s["spike"]]

        # Per pickup borough: daily trips in the borough vs daily mean at monitors in that borough.
        borough_trips = self.q(
            "SELECT d.FullDate AS date, h.PickupBorough AS borough, SUM(h.Trips) AS trips "
            "FROM gold.FactTaxiHourly h JOIN gold.DimDate d ON d.DateKey = h.DateKey "
            f"WHERE h.DateKey BETWEEN ? AND ?{_svc('h', service)} GROUP BY d.FullDate, h.PickupBorough",
            (datekey(start), datekey(end)),
        )
        borough_air = self._air_borough_daily(start, end, parameter)
        bt = {(r["date"], r["borough"]): r["trips"] for r in borough_trips}
        boroughs = []
        for b in NYC_BOROUGHS:
            pairs = [(bt.get((r["date"], b), 0), r["value"]) for r in borough_air if r["borough"] == b]
            r = pearson([p[0] for p in pairs], [p[1] for p in pairs])
            boroughs.append({"borough": b, "r": r, "strength": strength(r), "days": len(pairs)})

        # Per taxi zone: pickups in the zone that contains a monitor vs that monitor's daily mean.
        zone_air = self.q(
            "SELECT d.FullDate AS date, l.LocationKey AS location_id, l.LocationName AS station, "
            "l.ZoneKey AS zone_id, l.ZoneName AS zone, l.Borough AS borough, a.AvgValue AS value "
            "FROM gold.FactAirQualityDaily a "
            "JOIN gold.DimAirLocation l ON l.LocationKey = a.LocationKey "
            "JOIN gold.DimDate d ON d.DateKey = a.DateKey "
            "WHERE a.Parameter = ? AND a.DateKey BETWEEN ? AND ? AND l.IsMonitor = 1 AND l.ZoneKey IS NOT NULL",
            (parameter, datekey(start), datekey(end)),
        )
        zone_ids = sorted({r["zone_id"] for r in zone_air})
        zt: dict[tuple[str, int], float] = {}
        if zone_ids:
            marks = ", ".join("?" * len(zone_ids))
            for r in self.q(
                "SELECT d.FullDate AS date, f.PickupZoneKey AS zone_id, SUM(f.Trips) AS trips "
                "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey "
                f"WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)} AND f.PickupZoneKey IN ({marks}) "
                "GROUP BY d.FullDate, f.PickupZoneKey",
                (datekey(start), datekey(end), *zone_ids),
            ):
                zt[(r["date"], r["zone_id"])] = r["trips"]
        stations: dict[int, dict[str, Any]] = {}
        for r in zone_air:
            st = stations.setdefault(
                r["location_id"],
                {**{k: r[k] for k in ("location_id", "station", "zone_id", "zone", "borough")}, "pairs": []},
            )
            st["pairs"].append((zt.get((r["date"], r["zone_id"]), 0), r["value"]))
        zones = []
        for st in stations.values():
            pairs = st.pop("pairs")
            r = pearson([p[0] for p in pairs], [p[1] for p in pairs])
            zones.append({
                **st, "r": r, "strength": strength(r), "days": len(pairs),
                "trips_per_day": sum(p[0] for p in pairs) / len(pairs) if pairs else None,
            })
        zones.sort(key=lambda z: -abs(z["r"]) if z["r"] is not None else 0)

        # Per hour of day: across days, trips in hour h vs pollutant in hour h.
        hourly_trips = self.q(
            "SELECT h.DateKey AS datekey, h.HourOfDay AS hour, SUM(h.Trips) AS trips "
            f"FROM gold.FactTaxiHourly h WHERE h.DateKey BETWEEN ? AND ?{_svc('h', service)} GROUP BY h.DateKey, h.HourOfDay",
            (datekey(start), datekey(end)),
        )
        hourly_air = self.q(
            "SELECT h.DateKey AS datekey, h.HourOfDay AS hour, AVG(h.Value) AS value "
            "FROM gold.FactAirQualityHourly h JOIN gold.DimAirLocation l ON l.LocationKey = h.LocationKey "
            f"WHERE h.Parameter = ? AND h.DateKey BETWEEN ? AND ? AND {scope['where']} "
            "GROUP BY h.DateKey, h.HourOfDay",
            (parameter, datekey(start), datekey(end)),
        )
        ht = {(r["datekey"], r["hour"]): r["trips"] for r in hourly_trips}
        by_hour: dict[int, list[tuple[float, float]]] = {h: [] for h in range(24)}
        for r in hourly_air:
            k = (r["datekey"], r["hour"])
            if k in ht and r["value"] is not None:
                by_hour[r["hour"]].append((ht[k], r["value"]))
        hours = []
        for h, pairs in by_hour.items():
            r = pearson([p[0] for p in pairs], [p[1] for p in pairs])
            hours.append({
                "hour": h, "r": r,
                "avg_trips": sum(p[0] for p in pairs) / len(pairs) if pairs else None,
                "avg_value": sum(p[1] for p in pairs) / len(pairs) if pairs else None,
                "days": len(pairs),
            })

        return {
            "parameter": parameter,
            **PARAMETERS[parameter],
            "area": scope["area"],
            "area_label": scope["label"],
            "service": service,
            "daily": series,
            "r": r_all,
            "r_weekday": r_wd,
            "strength": strength(r_all),
            "days_paired": len(paired),
            "spike_threshold": p90,
            "avg_trips_spike_days": sum(spike_trips) / len(spike_trips) if spike_trips else None,
            "avg_trips_other_days": sum(other_trips) / len(other_trips) if other_trips else None,
            "boroughs": boroughs,
            "zones": zones,
            "hours": hours,
        }

    # ------------------------------------------------------------------ economy

    def economy_fx(self, start: date, end: date, service: str = "all") -> dict[str, Any]:
        rows = self.q(
            "SELECT d.FullDate AS date, d.YearMonth AS month, SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd, "
            "MAX(fx.UsdPerEur) AS usd_per_eur "
            "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey "
            "JOIN gold.DimFX fx ON fx.DateKey = f.DateKey "
            f"WHERE f.DateKey BETWEEN ? AND ?{_svc('f', service)} GROUP BY d.FullDate, d.YearMonth ORDER BY d.FullDate",
            (datekey(start), datekey(end)),
        )
        rated = [r for r in rows if r["usd_per_eur"]]
        avg_rate = sum(r["usd_per_eur"] for r in rated) / len(rated) if rated else None
        daily, months = [], {}
        for r in rated:
            eur = r["revenue_usd"] / r["usd_per_eur"]
            daily.append({
                "date": r["date"], "trips": r["trips"], "usd_per_eur": r["usd_per_eur"],
                "revenue_usd": r["revenue_usd"], "revenue_eur": eur,
                "per_trip_usd": r["revenue_usd"] / r["trips"], "per_trip_eur": eur / r["trips"],
            })
            m = months.setdefault(r["month"], {"month": r["month"], "trips": 0, "revenue_usd": 0.0, "revenue_eur": 0.0, "revenue_eur_const": 0.0, "rate_sum": 0.0, "days": 0})
            m["trips"] += r["trips"]
            m["revenue_usd"] += r["revenue_usd"]
            m["revenue_eur"] += eur
            m["revenue_eur_const"] += r["revenue_usd"] / avg_rate
            m["rate_sum"] += r["usd_per_eur"]
            m["days"] += 1
        monthly = [
            {
                "month": m["month"], "trips": m["trips"], "revenue_usd": m["revenue_usd"], "revenue_eur": m["revenue_eur"],
                "per_trip_usd": m["revenue_usd"] / m["trips"], "per_trip_eur": m["revenue_eur"] / m["trips"],
                "usd_per_eur": m["rate_sum"] / m["days"],
                # EUR revenue minus what it would be at the period-average rate: the pure FX effect.
                "fx_effect_eur": m["revenue_eur"] - m["revenue_eur_const"],
            }
            for m in months.values()
        ]
        tot_usd = sum(d["revenue_usd"] for d in daily)
        tot_eur = sum(d["revenue_eur"] for d in daily)
        tot_trips = sum(d["trips"] for d in daily)
        rates = [d["usd_per_eur"] for d in daily]
        return {
            "daily": daily,
            "monthly": monthly,
            "summary": {
                "revenue_usd": tot_usd,
                "revenue_eur": tot_eur,
                "per_trip_usd": tot_usd / tot_trips if tot_trips else None,
                "per_trip_eur": tot_eur / tot_trips if tot_trips else None,
                "avg_usd_per_eur": avg_rate,
                "min_usd_per_eur": min(rates) if rates else None,
                "max_usd_per_eur": max(rates) if rates else None,
                "rate_change_pct": 100 * (rates[-1] / rates[0] - 1) if len(rates) > 1 else None,
            },
        }

    def economy_yearly(self, service: str = "all") -> dict[str, Any]:
        taxi = self.q(
            "SELECT d.CalendarYear AS year, SUM(f.Trips) AS trips, SUM(f.TotalUsd) AS revenue_usd, "
            "COUNT(DISTINCT f.DateKey) AS days "
            "FROM gold.FactTaxiDaily f JOIN gold.DimDate d ON d.DateKey = f.DateKey "
            f"WHERE 1 = 1{_svc('f', service)} GROUP BY d.CalendarYear"
        )
        lo, hi = self.default_range()
        air = [
            {"year": r["period"], "parameter": p, "value": r["value"]}
            for p in PARAMETERS
            for r in self._air_by("CalendarYear", lo, hi, p)
        ]
        gdp = self.q(
            "SELECT CountryCode AS country, CountryName AS country_name, CalendarYear AS year, "
            "GdpUsd AS gdp_usd, GdpGrowthPct AS growth_pct FROM gold.DimGDP ORDER BY CalendarYear"
        )
        years = sorted({r["year"] for r in taxi})
        out = []
        for y in years:
            t = next(r for r in taxi if r["year"] == y)
            row = {
                "year": y, "days": t["days"], "trips": t["trips"], "revenue_usd": t["revenue_usd"],
                "trips_per_day": t["trips"] / t["days"],
                "revenue_per_day_usd": t["revenue_usd"] / t["days"],
            }
            for a in air:
                if a["year"] == y:
                    row[a["parameter"]] = a["value"]
            for g in gdp:
                if g["year"] == y:
                    row[f"gdp_{g['country'].lower()}"] = g["gdp_usd"]
                    row[f"gdp_growth_{g['country'].lower()}"] = g["growth_pct"]
            out.append(row)
        return {"years": out, "gdp": gdp}
