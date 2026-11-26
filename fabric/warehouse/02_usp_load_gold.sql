/* =====================================================================================
   gold.usp_load_gold - rebuild the Gold star schema from the Silver lakehouse tables.
   Uses cross-database queries to the lakehouse SQL analytics endpoint (lh_mobility.dbo.*),
   which must be in the same workspace. Called as the last activity of pl_daily_refresh.
   Full rebuild inside one transaction (DELETE+INSERT): Gold is aggregated and small
   (~275k fact rows for 2 years), so readers never see a half-loaded schema.
   ===================================================================================== */
CREATE OR ALTER PROCEDURE gold.usp_load_gold
AS
BEGIN
    SET NOCOUNT ON;

    BEGIN TRY
    BEGIN TRANSACTION;

    -- ----------------------------------------------------------------- dimensions
    DELETE FROM gold.DimDate;
    INSERT INTO gold.DimDate
    SELECT date_key, full_date, calendar_year, calendar_quarter, month_of_year, month_name,
           year_month, day_of_month, day_of_week, day_name, is_weekend
    FROM lh_mobility.dbo.silver_dim_date;

    DELETE FROM gold.DimZone;
    INSERT INTO gold.DimZone
    SELECT location_id, borough, zone, service_zone FROM lh_mobility.dbo.silver_taxi_zones;

    DELETE FROM gold.DimAirLocation;
    INSERT INTO gold.DimAirLocation
    SELECT location_id, location_name, borough, zone_id, zone, provider,
           CASE WHEN is_monitor = 1 THEN 1 ELSE 0 END, latitude, longitude
    FROM lh_mobility.dbo.silver_air_locations;

    DELETE FROM gold.DimFX;
    INSERT INTO gold.DimFX
    SELECT date_key, full_date, usd_per_eur, eur_per_usd, is_carried_forward
    FROM lh_mobility.dbo.silver_fx_daily;

    DELETE FROM gold.DimGDP;
    INSERT INTO gold.DimGDP
    SELECT country_code, country_name, year, gdp_usd, gdp_growth_pct
    FROM lh_mobility.dbo.silver_gdp_yearly;

    DELETE FROM gold.DimService;
    INSERT INTO gold.DimService VALUES
        ('yellow', 'Yellow cab', 'Taxi', 1), ('green', 'Green cab', 'Taxi', 2),
        ('uber', 'Uber', 'Ride-hail', 3), ('lyft', 'Lyft', 'Ride-hail', 4),
        ('fhv_other', 'Other high-volume for-hire', 'Ride-hail', 5);

    -- ----------------------------------------------------------------- facts
    DELETE FROM gold.FactTaxiDaily;
    INSERT INTO gold.FactTaxiDaily
    SELECT t.pickup_datekey,
           t.pu_location_id,
           t.service,
           COUNT_BIG(*),
           SUM(CAST(t.passenger_count AS BIGINT)),
           SUM(t.trip_distance_mi),
           SUM(t.duration_min),
           SUM(t.fare_amount),
           SUM(t.tip_amount),
           SUM(t.total_amount)
    FROM lh_mobility.dbo.silver_trips t
    JOIN gold.DimDate d ON d.DateKey = t.pickup_datekey       -- keep the configured window only
    GROUP BY t.pickup_datekey, t.pu_location_id, t.service;

    DELETE FROM gold.FactTaxiHourly;
    INSERT INTO gold.FactTaxiHourly
    SELECT t.pickup_datekey,
           t.pickup_hour,
           COALESCE(z.borough, 'Unknown'),
           t.service,
           COUNT_BIG(*),
           SUM(t.total_amount)
    FROM lh_mobility.dbo.silver_trips t
    JOIN gold.DimDate d ON d.DateKey = t.pickup_datekey
    LEFT JOIN lh_mobility.dbo.silver_taxi_zones z ON z.location_id = t.pu_location_id
    GROUP BY t.pickup_datekey, t.pickup_hour, COALESCE(z.borough, 'Unknown'), t.service;

    DELETE FROM gold.FactAirQualityHourly;
    INSERT INTO gold.FactAirQualityHourly
    SELECT a.local_datekey, a.local_hour, a.location_id, a.parameter, AVG(a.value_std), MAX(a.units_std)
    FROM lh_mobility.dbo.silver_air_quality_hourly a
    JOIN gold.DimDate d ON d.DateKey = a.local_datekey
    GROUP BY a.local_datekey, a.local_hour, a.location_id, a.parameter;

    DELETE FROM gold.FactAirQualityDaily;
    INSERT INTO gold.FactAirQualityDaily
    SELECT DateKey, LocationKey, Parameter, AVG(Value), MAX(Value), COUNT(*), MAX(Units)
    FROM gold.FactAirQualityHourly
    GROUP BY DateKey, LocationKey, Parameter;

    COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        -- Leave Gold as it was and report the original error (e.g. a Silver table not yet visible
        -- to the SQL endpoint; the pipeline retries this activity).
        IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
        THROW;
    END CATCH
END;
GO

-- Smoke test after the first load
-- EXEC gold.usp_load_gold;
-- SELECT Service, SUM(Trips) FROM gold.FactTaxiDaily GROUP BY Service;
