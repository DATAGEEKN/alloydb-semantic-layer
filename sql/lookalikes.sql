-- Look-alike tables: the kind every real database collects.
-- Each one is right for some questions and quietly wrong for others.
-- Needs yellow_trips and taxi_zones (loaded by alloydb-express-analytics/load.py).

DROP TABLE IF EXISTS trips_sample, daily_revenue, zone_trip_summary;

-- 10% random sample, made once for quick exploration. Wrong for any count or total.
CREATE TABLE trips_sample AS
    SELECT * FROM yellow_trips TABLESAMPLE BERNOULLI (10) REPEATABLE (42);

-- One row per pickup day. "revenue" here is fare only (no tips, tolls or surcharges).
CREATE TABLE daily_revenue AS
    SELECT pickup_at::date      AS day,
           count(*)             AS trips,
           sum(fare_amount)     AS revenue
    FROM yellow_trips
    GROUP BY 1;

-- Per pickup zone, card payments only. Wrong for trip counts or revenue by zone.
CREATE TABLE zone_trip_summary AS
    SELECT pickup_zone_id       AS zone_id,
           count(*)             AS trip_count,
           sum(total_amount)    AS total_amount,
           avg(tip_amount)      AS avg_tip
    FROM yellow_trips
    WHERE payment_type = 1
    GROUP BY 1;

ANALYZE trips_sample;
ANALYZE daily_revenue;
ANALYZE zone_trip_summary;

SELECT 'trips_sample' AS table_name, count(*) AS rows FROM trips_sample
UNION ALL SELECT 'daily_revenue', count(*) FROM daily_revenue
UNION ALL SELECT 'zone_trip_summary', count(*) FROM zone_trip_summary;
