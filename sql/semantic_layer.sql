-- Level 3: a semantic layer stored in AlloyDB.
-- Business terms -> definition -> SQL expression -> source table -> required filter.
-- The agent reads these rows with plain SQL, so the definitions live next to the data
-- and change through the same reviews as the schema.

CREATE SCHEMA IF NOT EXISTS semantic;
DROP TABLE IF EXISTS semantic.concept, semantic.table_guide;

CREATE TABLE semantic.table_guide (
    table_name     text PRIMARY KEY,
    grain          text NOT NULL,
    use_for        text NOT NULL,
    do_not_use_for text
);

INSERT INTO semantic.table_guide VALUES
('yellow_trips',      'one row per trip',               'All trip counts, revenue, tips, fares and distances', NULL),
('taxi_zones',        'one row per taxi zone',          'Zone names and boroughs, joined on pickup_zone_id or dropoff_zone_id', NULL),
('daily_revenue',     'one row per pickup day',         'Daily trip counts and daily fare revenue', 'Total revenue: its revenue column is fare only'),
('trips_sample',      '10% random sample of trips',     'Quick exploration only', 'Any count, total or average that should cover all trips'),
('zone_trip_summary', 'one row per pickup zone, card payments only', 'Card-payment statistics by zone', 'All-trip counts or revenue by zone or borough');

CREATE TABLE semantic.concept (
    term            text PRIMARY KEY,
    synonyms        text[] NOT NULL DEFAULT '{}',
    definition      text NOT NULL,
    sql_expression  text NOT NULL,
    source_table    text NOT NULL REFERENCES semantic.table_guide (table_name),
    required_filter text,
    notes           text
);

INSERT INTO semantic.concept VALUES
('trips', '{rides,"trip count","number of trips"}',
 'Completed taxi trips.', 'count(*)', 'yellow_trips', NULL,
 'Never count from trips_sample or zone_trip_summary.'),
('revenue', '{takings,income,"total revenue","money made"}',
 'Everything the passenger paid: fare, tips, tolls, taxes and surcharges.', 'sum(total_amount)', 'yellow_trips', NULL,
 'daily_revenue.revenue is fare only and is not revenue.'),
('fare revenue', '{fares,"fare income","metered fares"}',
 'Metered fares only.', 'sum(fare_amount)', 'yellow_trips', NULL,
 'daily_revenue.revenue holds this per day.'),
('tip percentage', '{"tip rate","tip %","average tip percentage"}',
 'Tip as a share of the fare, card payments only, because cash tips are not recorded.',
 'avg(tip_amount / fare_amount) * 100', 'yellow_trips', 'payment_type = 1 AND fare_amount > 0',
 'Always apply the card-only filter, even when the question does not mention card payments.'),
('total tips', '{tips,"tip total"}',
 'Recorded tips (card payments only).', 'sum(tip_amount)', 'yellow_trips', NULL, NULL),
('JFK trips', '{"JFK flat fare trips","JFK rides","airport flat fare"}',
 'Trips charged the JFK flat fare.', 'count(*)', 'yellow_trips', 'rate_code_id = 2',
 'Do not use pickup or dropoff zone to identify JFK trips.'),
('cash payment', '{cash,"paid in cash"}',
 'Trips paid in cash.', 'count(*)', 'yellow_trips', 'payment_type = 2', NULL),
('card payment', '{card,"credit card","paid by card"}',
 'Trips paid by card.', 'count(*)', 'yellow_trips', 'payment_type = 1', NULL),
('borough', '{"pickup borough"}',
 'Borough where the trip started.', 'taxi_zones.borough', 'taxi_zones', NULL,
 'Join taxi_zones ON taxi_zones.zone_id = yellow_trips.pickup_zone_id.'),
('trip day', '{day,date}',
 'Trips belong to the day they were picked up.', 'pickup_at::date', 'yellow_trips', NULL, NULL),
('dropoff zone', '{destination,"ended at","went to"}',
 'Zone where the trip ended.', 'taxi_zones.zone', 'taxi_zones', NULL,
 'Join taxi_zones ON taxi_zones.zone_id = yellow_trips.dropoff_zone_id.');

SELECT count(*) AS concepts FROM semantic.concept;
