-- A goal informs review only. It never grants permission to change traffic.
CREATE TABLE IF NOT EXISTS campaign_delivery_goals (
    buyer_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    target_cpa NUMERIC(18,6) NOT NULL CHECK (target_cpa > 0),
    min_daily_conversions INTEGER NOT NULL CHECK (min_daily_conversions > 0),
    updated_by TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (buyer_id, campaign_id)
);

INSERT INTO schema_migrations (version, applied_at, description)
VALUES ('078_campaign_delivery_goals', CURRENT_TIMESTAMP, 'Buyer-specific campaign conversion targets')
ON CONFLICT (version) DO NOTHING;
