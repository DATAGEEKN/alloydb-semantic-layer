-- Level 2: PostgreSQL's own metadata. Table and column comments the agent can read.

COMMENT ON TABLE yellow_trips IS
    'One row per taxi trip, January 2024. The complete record: use it for counts and totals.';
COMMENT ON TABLE trips_sample IS
    '10% random sample of yellow_trips for quick exploration. Not for counts or totals.';
COMMENT ON TABLE daily_revenue IS
    'One row per pickup day. revenue = sum of fare_amount only (excludes tips, tolls, taxes and surcharges).';
COMMENT ON TABLE zone_trip_summary IS
    'One row per pickup zone, card payments only (payment_type = 1). Not for all-trip counts or revenue.';
COMMENT ON TABLE taxi_zones IS
    'Taxi zone lookup: zone_id, borough and zone name.';

COMMENT ON COLUMN yellow_trips.total_amount IS
    'Total charged to the passenger: fare, tips, tolls, taxes and surcharges.';
COMMENT ON COLUMN yellow_trips.fare_amount IS
    'Metered fare only.';
COMMENT ON COLUMN yellow_trips.tip_amount IS
    'Card tips only. Cash tips are not recorded.';
COMMENT ON COLUMN yellow_trips.payment_type IS
    '1 = card, 2 = cash; other codes are no charge, dispute or unknown.';
COMMENT ON COLUMN yellow_trips.rate_code_id IS
    '1 = standard rate, 2 = JFK flat fare, 3 = Newark; other codes are rare.';
COMMENT ON COLUMN yellow_trips.pickup_zone_id IS
    'Pickup taxi zone, joins taxi_zones.zone_id.';
COMMENT ON COLUMN yellow_trips.dropoff_zone_id IS
    'Dropoff taxi zone, joins taxi_zones.zone_id.';
COMMENT ON COLUMN daily_revenue.revenue IS
    'Sum of fare_amount only, not total revenue.';
