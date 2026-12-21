ALTER TABLE pretargeting_snapshots
    ADD COLUMN IF NOT EXISTS maximum_qps INTEGER,
    ADD COLUMN IF NOT EXISTS avg_qps REAL,
    ADD COLUMN IF NOT EXISTS win_rate_pct REAL,
    ADD COLUMN IF NOT EXISTS waste_rate_pct REAL,
    ADD COLUMN IF NOT EXISTS window_days INTEGER DEFAULT 7,
    ADD COLUMN IF NOT EXISTS qps_captured BOOLEAN DEFAULT FALSE;

ALTER TABLE snapshot_comparisons
    ADD COLUMN IF NOT EXISTS reached_queries_delta BIGINT,
    ADD COLUMN IF NOT EXISTS reached_queries_delta_pct REAL,
    ADD COLUMN IF NOT EXISTS avg_qps_delta REAL,
    ADD COLUMN IF NOT EXISTS waste_rate_delta_pct REAL;

INSERT INTO schema_migrations (version, applied_at, description)
VALUES ('075_snapshot_qps_and_comparison_deltas', CURRENT_TIMESTAMP, 'Windowed QPS snapshots and comparison deltas')
ON CONFLICT (version) DO NOTHING;
