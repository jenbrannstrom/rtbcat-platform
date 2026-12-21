ALTER TABLE config_size_daily
    ADD COLUMN IF NOT EXISTS creative_format TEXT,
    ADD COLUMN IF NOT EXISTS clicks BIGINT;
ALTER TABLE home_size_daily
    ADD COLUMN IF NOT EXISTS creative_format TEXT,
    ADD COLUMN IF NOT EXISTS clicks BIGINT;
ALTER TABLE home_config_daily ADD COLUMN IF NOT EXISTS bids BIGINT;
ALTER TABLE rtb_publisher_daily ADD COLUMN IF NOT EXISTS bids_in_auction BIGINT;
ALTER TABLE rtb_geo_daily ADD COLUMN IF NOT EXISTS bids_in_auction BIGINT;

INSERT INTO schema_migrations (version, applied_at, description)
VALUES ('076_qps_breakdown_inputs', CURRENT_TIMESTAMP, 'Preserve size, bid and auction metrics')
ON CONFLICT (version) DO NOTHING;
