ALTER TABLE snapshot_comparisons
    ADD COLUMN IF NOT EXISTS buyer_account_id TEXT,
    ADD COLUMN IF NOT EXISTS auto_created BOOLEAN DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS changes_summary TEXT;

CREATE INDEX IF NOT EXISTS idx_snapshot_comparisons_status_created
    ON snapshot_comparisons(status, created_at);

INSERT INTO schema_migrations (version, applied_at, description)
VALUES ('077_auto_comparison_ledger', CURRENT_TIMESTAMP, 'Auto-created post-push QPS comparisons and ROI ledger')
ON CONFLICT (version) DO NOTHING;
