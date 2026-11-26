/* =====================================================================================
   wh_analytics - Gold star schema (Fabric Warehouse, T-SQL)
   Run once in the Warehouse SQL editor. Same table/column names as the local DuckDB gold,
   so the FastAPI queries run unchanged on both.
   Fabric Warehouse notes: no NVARCHAR/DATETIME/TINYINT; VARCHAR is UTF-8; keys are NOT ENFORCED.
   ===================================================================================== */

IF SCHEMA_ID('gold') IS NULL EXEC('CREATE SCHEMA gold');
GO

-- --------------------------------------------------------------------- dimensions
CREATE TABLE gold.DimDate (
    DateKey         INT          NOT NULL,   -- yyyymmdd
    FullDate        DATE         NOT NULL,
    CalendarYear    INT          NOT NULL,
    CalendarQuarter INT          NOT NULL,
    MonthOfYear     INT          NOT NULL,
    MonthName       VARCHAR(12)  NOT NULL,
    YearMonth       CHAR(7)      NOT NULL,   -- 'YYYY-MM'
    DayOfMonth      INT          NOT NULL,
    DayOfWeek       INT          NOT NULL,   -- 1 = Monday
    DayName         VARCHAR(12)  NOT NULL,
    IsWeekend       BIT          NOT NULL
);
ALTER TABLE gold.DimDate ADD CONSTRAINT PK_DimDate PRIMARY KEY NONCLUSTERED (DateKey) NOT ENFORCED;

CREATE TABLE gold.DimZone (
    ZoneKey     INT          NOT NULL,       -- TLC LocationID
    Borough     VARCHAR(20)  NULL,
    ZoneName    VARCHAR(100) NULL,
    ServiceZone VARCHAR(20)  NULL
);
ALTER TABLE gold.DimZone ADD CONSTRAINT PK_DimZone PRIMARY KEY NONCLUSTERED (ZoneKey) NOT ENFORCED;

CREATE TABLE gold.DimAirLocation (
    LocationKey  BIGINT       NOT NULL,      -- OpenAQ location id
    LocationName VARCHAR(200) NULL,
    Borough      VARCHAR(20)  NULL,          -- from the containing taxi zone, or 'Outside NYC'
    ZoneKey      INT          NULL,          -- TLC LocationID containing the station
    ZoneName     VARCHAR(100) NULL,
    Provider     VARCHAR(100) NULL,
    IsMonitor    INT          NOT NULL,      -- 1 = regulatory monitor (AirNow), 0 = low-cost sensor
    Latitude     FLOAT        NULL,
    Longitude    FLOAT        NULL
);
ALTER TABLE gold.DimAirLocation ADD CONSTRAINT PK_DimAirLocation PRIMARY KEY NONCLUSTERED (LocationKey) NOT ENFORCED;

CREATE TABLE gold.DimFX (
    DateKey          INT   NOT NULL,
    FullDate         DATE  NOT NULL,
    UsdPerEur        FLOAT NULL,             -- ECB reference rate: USD per 1 EUR
    EurPerUsd        FLOAT NULL,
    IsCarriedForward BIT   NOT NULL          -- weekend/holiday: last published rate
);
ALTER TABLE gold.DimFX ADD CONSTRAINT PK_DimFX PRIMARY KEY NONCLUSTERED (DateKey) NOT ENFORCED;

CREATE TABLE gold.DimGDP (
    CountryCode  CHAR(3)      NOT NULL,      -- ISO3 / World Bank aggregate code (EMU = Euro area)
    CountryName  VARCHAR(100) NULL,
    CalendarYear INT          NOT NULL,
    GdpUsd       FLOAT        NULL,          -- current US$
    GdpGrowthPct FLOAT        NULL           -- nominal, in current US$
);

CREATE TABLE gold.DimService (
    ServiceKey   VARCHAR(10)  NOT NULL,      -- yellow | green | uber | lyft | fhv_other
    ServiceName  VARCHAR(40)  NOT NULL,
    ServiceGroup VARCHAR(20)  NOT NULL,      -- Taxi | Ride-hail
    SortOrder    INT          NOT NULL
);
ALTER TABLE gold.DimService ADD CONSTRAINT PK_DimService PRIMARY KEY NONCLUSTERED (ServiceKey) NOT ENFORCED;

-- --------------------------------------------------------------------- facts
CREATE TABLE gold.FactTaxiDaily (
    DateKey        INT    NOT NULL,
    PickupZoneKey  INT    NOT NULL,
    Service        VARCHAR(10) NOT NULL,     -- → DimService
    Trips          BIGINT NOT NULL,
    Passengers     BIGINT NULL,
    TripDistanceMi FLOAT  NULL,
    DurationMin    FLOAT  NULL,
    FareUsd        FLOAT  NULL,
    TipUsd         FLOAT  NULL,
    TotalUsd       FLOAT  NULL
);

CREATE TABLE gold.FactTaxiHourly (
    DateKey       INT         NOT NULL,
    HourOfDay     INT         NOT NULL,
    PickupBorough VARCHAR(20) NOT NULL,
    Service       VARCHAR(10) NOT NULL,
    Trips         BIGINT      NOT NULL,
    TotalUsd      FLOAT       NULL
);

CREATE TABLE gold.FactAirQualityHourly (
    DateKey     INT         NOT NULL,
    HourOfDay   INT         NOT NULL,
    LocationKey BIGINT      NOT NULL,
    Parameter   VARCHAR(10) NOT NULL,        -- pm25 | no2 | o3
    Value       FLOAT       NULL,            -- pm25 µg/m³, gases ppb
    Units       VARCHAR(10) NULL
);

CREATE TABLE gold.FactAirQualityDaily (
    DateKey       INT         NOT NULL,
    LocationKey   BIGINT      NOT NULL,
    Parameter     VARCHAR(10) NOT NULL,
    AvgValue      FLOAT       NULL,
    MaxValue      FLOAT       NULL,
    HoursObserved INT         NOT NULL,
    Units         VARCHAR(10) NULL
);
GO
