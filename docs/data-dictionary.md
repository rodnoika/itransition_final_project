# Data dictionary and lineage

## Lineage

```mermaid
flowchart LR
  subgraph Sources
    TLC[NYC TLC monthly Parquet: yellow, green, fhvhv]
    AQ[OpenAQ v3 API]
    WB[World Bank API]
    ECB[ECB data API]
  end
  subgraph Bronze
    bt[Files/bronze/taxi/{yellow,green,fhvhv}_tripdata_*.parquet]
    bz[Files/bronze/taxi_zone_lookup.csv + taxi_zones.zip]
    ba[Files/bronze/openaq/**.json]
    bg[bronze_worldbank_gdp]
    bf[bronze_ecb_fx]
  end
  subgraph Silver
    st[silver_trips]
    sz[silver_taxi_zones]
    sa[silver_air_quality_hourly]
    sl[silver_air_locations]
    sg[silver_gdp_yearly]
    sf[silver_fx_daily]
    sd[silver_dim_date]
  end
  subgraph Gold["Gold (wh_analytics.gold)"]
    FTD[FactTaxiDaily]
    FTH[FactTaxiHourly]
    FAH[FactAirQualityHourly]
    FAD[FactAirQualityDaily]
    DD[DimDate]
    DZ[DimZone]
    DL[DimAirLocation]
    DF[DimFX]
    DG[DimGDP]
  end
  TLC -->|nb_01| bt & bz
  AQ -->|nb_02| ba
  WB -->|df_worldbank_gdp| bg
  ECB -->|df_ecb_fx| bf
  bt -->|nb_03| st
  bz --> sz
  ba --> sa & sl
  bg --> sg
  bf --> sf
  st -->|usp_load_gold| FTD & FTH
  sz --> DZ
  sa --> FAH --> FAD
  sl --> DL
  sg --> DG
  sf --> DF
  sd --> DD
  Gold --> API[FastAPI] --> UI[Next.js dashboards]
```

Local mode follows the same path: `backend/data/bronze` → `backend/data/silver/*.parquet` →
`backend/data/warehouse.duckdb` (schema `gold`).

## Cleaning rules (Bronze → Silver)

| Dataset | Rule | Why |
|---|---|---|
| Trips | Yellow, green and Uber/Lyft (fhvhv) files mapped to one schema with a `service` column: yellow, green, uber (HV0003), lyft (HV0005), fhv_other | One fact table answers "all traffic" and per-service questions |
| Trips | Uber/Lyft `total_amount` = base fare + tolls + black car fund + sales tax + congestion, airport and CBD fees + tips; `fare_amount` = base fare; distance = `trip_miles` | Comparable with what a cab rider pays (`total_amount`). Driver pay is excluded. Ride-hail trips have no passenger count |
| Taxi | Pickup month must equal the file's month | Each file holds a few stray rows from 2009 or the next month |
| Taxi | 0 < distance ≤ 200 mi | Zero-distance rows are voids or meter errors (~3.8%) |
| Taxi | fare ≥ 0, 0 ≤ total ≤ $1,000 | Negative totals are refunds or voids (~0.4%) |
| Taxi | 1 min ≤ duration ≤ 6 h | Removes meter left running and instant cancels (~2.2%) |
| Taxi | Exact duplicates removed | Re-sent records |
| Taxi | `passenger_count` kept when null | ~30% null in recent files. Totals use non-null values only |
| Air | Value < 0 or ≥ 1000 dropped | OpenAQ sentinel values such as −999 |
| Air | One row per sensor and UTC hour | Overlapping pages |
| Air | Units standardised | PM2.5 µg/m³. NO₂ and O₃ in ppb: ppm × 1000, µg/m³ ÷ 1.88 (NO₂) or ÷ 1.96 (O₃) at 25 °C |
| Air | Local time used for date and hour | Taxi timestamps are NYC local time |
| Air | Station zone = TLC taxi zone whose polygon contains the station (official `taxi_zones.zip`, EPSG:2263); no zone means "Outside NYC" | Lets the zone-level analysis compare a monitor with pickups in its own zone. New Jersey stations close to Manhattan stay outside the city |
| Air | Stations flagged as regulatory monitor or low-cost sensor (OpenAQ `isMonitor`) | 26 AirNow monitors near NYC vs ~50 AirGradient/Clarity sensors that start and stop at different times. Averages use monitors only, so the city level does not shift when sensors join |
| FX | Weekends and holidays carry the last ECB rate forward | ECB publishes business days only |

Measured on the 2024-10 to 2026-09 window: 86,504,944 clean yellow-cab trips.

## Gold tables

### DimDate - one row per calendar day in the window
| Column | Type | Description |
|---|---|---|
| DateKey | int | yyyymmdd, join key for all facts |
| FullDate | date | |
| CalendarYear, CalendarQuarter, MonthOfYear, DayOfMonth | int | |
| MonthName, DayName | varchar | English names |
| YearMonth | char(7) | `YYYY-MM` |
| DayOfWeek | int | 1 = Monday … 7 = Sunday |
| IsWeekend | bit | Saturday or Sunday |

### DimZone - 265 TLC taxi zones
| Column | Type | Description |
|---|---|---|
| ZoneKey | int | TLC `LocationID` |
| Borough | varchar | Manhattan, Brooklyn, Queens, Bronx, Staten Island, EWR, Unknown, N/A |
| ZoneName | varchar | e.g. "JFK Airport" |
| ServiceZone | varchar | Yellow Zone, Boro Zone, Airports, EWR |

### DimAirLocation - OpenAQ stations within 25 km of central Manhattan
| Column | Type | Description |
|---|---|---|
| LocationKey | bigint | OpenAQ location id |
| LocationName | varchar | |
| Borough | varchar | From the containing taxi zone, or "Outside NYC" |
| ZoneKey | int | TLC LocationID containing the station (null outside NYC) |
| ZoneName | varchar | |
| Provider | varchar | AirNow, AirGradient, Clarity |
| IsMonitor | int | 1 = regulatory reference monitor, 0 = low-cost sensor |
| Latitude, Longitude | float | WGS84 |

### DimFX - one row per calendar day
| Column | Type | Description |
|---|---|---|
| DateKey | int | |
| FullDate | date | |
| UsdPerEur | float | ECB reference rate: US dollars per 1 euro |
| EurPerUsd | float | 1 / UsdPerEur |
| IsCarriedForward | bit | Rate taken from the previous business day |

### DimGDP - yearly GDP, USA and Euro area (EMU)
| Column | Type | Description |
|---|---|---|
| CountryCode | char(3) | `USA`, `EMU` |
| CountryName | varchar | |
| CalendarYear | int | |
| GdpUsd | float | Current US$ (nominal) |
| GdpGrowthPct | float | Year-on-year change of GdpUsd. Euro-area figures include EUR/USD moves |

### DimService - trip services
| Column | Type | Description |
|---|---|---|
| ServiceKey | varchar | yellow, green, uber, lyft, fhv_other |
| ServiceName | varchar | Yellow cab, Green cab, Uber, Lyft, Other high-volume for-hire |
| ServiceGroup | varchar | Taxi or Ride-hail |
| SortOrder | int | Display order |

### FactTaxiDaily - grain: day × pickup zone × service
| Column | Type | Description |
|---|---|---|
| DateKey | int | Pickup date |
| PickupZoneKey | int | → DimZone |
| Service | varchar | → DimService |
| Trips | bigint | Clean trips |
| Passengers | bigint | Sum of non-null passenger counts (cabs only) |
| TripDistanceMi | float | Sum, miles |
| DurationMin | float | Sum, minutes |
| FareUsd | float | Sum of metered fare |
| TipUsd | float | Sum of tips (card tips only; cash tips are not recorded) |
| TotalUsd | float | Sum paid by riders including tolls, surcharges, fees |

### FactTaxiHourly - grain: day × hour × pickup borough × service
| Column | Type | Description |
|---|---|---|
| DateKey | int | |
| HourOfDay | int | 0–23, local time |
| PickupBorough | varchar | From DimZone |
| Service | varchar | → DimService |
| Trips | bigint | |
| TotalUsd | float | |

### FactAirQualityHourly - grain: day × hour × station × pollutant
| Column | Type | Description |
|---|---|---|
| DateKey | int | Local date |
| HourOfDay | int | Local hour |
| LocationKey | bigint | → DimAirLocation |
| Parameter | varchar | `pm25`, `no2`, `o3` |
| Value | float | Hourly mean in standard units |
| Units | varchar | `µg/m³` (pm25) or `ppb` |

### FactAirQualityDaily - grain: day × station × pollutant
| Column | Type | Description |
|---|---|---|
| DateKey | int | |
| LocationKey | bigint | |
| Parameter | varchar | |
| AvgValue | float | Mean of hourly values |
| MaxValue | float | Highest hourly value |
| HoursObserved | int | Hours with data (≤ 24) |
| Units | varchar | |

## Measures used by the dashboards

| Measure | Definition |
|---|---|
| Trips per day | Σ Trips ÷ days with data |
| Average fare / total | Σ FareUsd ÷ Σ Trips, Σ TotalUsd ÷ Σ Trips |
| Revenue in EUR | Σ over days of (TotalUsd ÷ UsdPerEur of that day) |
| FX effect (monthly) | EUR revenue at daily rates − EUR revenue at the period's average rate |
| City pollutant level | Mean of daily averages at regulatory monitors inside NYC. When none reports the pollutant (NO₂ today), monitors within 25 km of Manhattan, and the dashboards say so |
| Days above guideline | Days where the city level exceeds the WHO guideline (PM2.5 15 µg/m³ 24 h; NO₂ 25 µg/m³ ≈ 13.3 ppb 24 h; O₃ 100 µg/m³ ≈ 51 ppb 8 h, shown against daily means) |
| Correlation | Pearson r between daily trips and the daily city level. By borough: pickups in the borough vs monitors in the borough. By zone: pickups in the taxi zone containing a monitor vs that monitor. By hour: trips in hour h vs level in hour h, across days |
| Spike days | Days at or above the 90th percentile of the city level |
