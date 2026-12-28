-- The buyer supplies opaque auction click IDs. Never use a device or user ID.
CREATE TABLE buyer_clicks (
    buyer_id text NOT NULL REFERENCES buyer_seats(buyer_id),
    click_id text NOT NULL CHECK (click_id <> ''),
    click_ts timestamptz NOT NULL,
    billing_id text NOT NULL,
    creative_id text NOT NULL,
    publisher_id text,
    country text,
    app_id text,
    domain text,
    placement_id text,
    ad_format text,
    PRIMARY KEY (buyer_id,click_id),
    CHECK (app_id IS NULL OR domain IS NULL)
);
CREATE INDEX buyer_clicks_ts ON buyer_clicks(buyer_id,click_ts);
CREATE INDEX conversion_click_lookup ON conversion_events(buyer_id,click_id) WHERE click_id IS NOT NULL;
-- Preserve the original (source_type,event_id) conflict target for older containers
-- during rollout and rollback. Existing rows keep their IDs. New rows store an
-- injective buyer-qualified key plus the unmodified external ID for reconciliation.
ALTER TABLE conversion_events
    ADD COLUMN event_time_inferred boolean,
    ADD COLUMN buyer_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN provider_event_id text;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM conversion_events WHERE event_id LIKE 'rtbcat:079:%') THEN
        RAISE EXCEPTION 'Reserved event key prefix already present, review existing data before upgrading';
    END IF;
END;
$$;
CREATE FUNCTION scope_conversion_event_id() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- A provider retry may refer to a row received before the migration.
    IF EXISTS (SELECT 1 FROM conversion_events
        WHERE source_type=NEW.source_type AND event_id=NEW.event_id
          AND buyer_id=NEW.buyer_id AND provider_event_id IS NULL) THEN
        RETURN NULL;
    END IF;
    NEW.provider_event_id := NEW.event_id;
    NEW.event_id := 'rtbcat:079:' || length(NEW.buyer_id) || ':' || NEW.buyer_id || NEW.event_id;
    RETURN NEW;
END;
$$;
CREATE TRIGGER scope_incoming_event BEFORE INSERT ON conversion_events
    FOR EACH ROW EXECUTE FUNCTION scope_conversion_event_id();
CREATE INDEX conversion_provider_lookup ON conversion_events
    (buyer_id,source_type,coalesce(provider_event_id,event_id));

-- One complete daily observation per slot, creative and market. Never add to Google totals.
CREATE TABLE buyer_placement_daily (
    buyer_id text NOT NULL REFERENCES buyer_seats(buyer_id),
    metric_date date NOT NULL,
    billing_id text NOT NULL,
    creative_id text NOT NULL,
    publisher_id text NOT NULL,
    inventory_type text NOT NULL CHECK (inventory_type IN ('app','web')),
    property_id text NOT NULL,
    placement_id text NOT NULL,
    country text NOT NULL,
    ad_format text NOT NULL,
    requests bigint NOT NULL CHECK (requests >= 0),
    impressions bigint NOT NULL CHECK (impressions BETWEEN 0 AND requests),
    spend_micros bigint NOT NULL CHECK (spend_micros >= 0),
    measured_impressions bigint CHECK (measured_impressions BETWEEN 0 AND impressions),
    invalid_impressions bigint CHECK (invalid_impressions BETWEEN 0 AND measured_impressions),
    CHECK ((measured_impressions IS NULL) = (invalid_impressions IS NULL)),
    PRIMARY KEY (buyer_id,metric_date,billing_id,creative_id,publisher_id,inventory_type,
                 property_id,placement_id,country,ad_format)
);

CREATE VIEW buyer_click_evidence AS
SELECT e.id, e.buyer_id, e.source_type, e.event_ts, c.click_ts, c.billing_id, c.creative_id,
       c.app_id, c.country, c.publisher_id, c.domain, c.placement_id,
       CASE
         WHEN nullif(trim(e.click_id),'') IS NULL THEN 'missing_click_id_in_conversion_event'
         WHEN c.click_id IS NULL THEN 'click_not_found'
         WHEN e.attribution_type IN ('organic','view_through') THEN 'incompatible_touch'
         WHEN e.event_time_inferred IS NOT FALSE THEN 'missing_event_time'
         WHEN NOT e.buyer_verified THEN 'unverified_event_buyer'
         WHEN e.event_ts > current_timestamp THEN 'future_event'
         WHEN c.click_ts > e.event_ts THEN 'click_after_event'
         WHEN e.event_ts > c.click_ts + interval '720 hours' THEN 'outside_click_window'
         WHEN nullif(e.creative_id,'') <> c.creative_id OR nullif(e.billing_id,'') <> c.billing_id
              OR nullif(e.publisher_id,'') <> c.publisher_id
              OR nullif(e.click_ts,c.click_ts) IS NOT NULL THEN 'conflicting_click_dimensions'
         ELSE 'matched_buyer_click'
       END AS reason
FROM conversion_events e LEFT JOIN buyer_clicks c
  ON c.buyer_id=e.buyer_id AND c.click_id=e.click_id;

-- Refresh one event when it arrives, or when a late click arrives. Also used by manual refresh.
CREATE FUNCTION record_buyer_click_match(event_key bigint) RETURNS void LANGUAGE sql AS $$
    INSERT INTO conversion_attribution_joins
      (conversion_event_id,conversion_event_ts,buyer_id,source_type,join_mode,join_status,
       confidence,reason,matched_metric_date,matched_billing_id,matched_creative_id,
       matched_app_id,matched_country,matched_publisher_id,matched_clicks)
    SELECT id,event_ts,buyer_id,source_type,'exact_clickid',
           CASE WHEN matched THEN 'matched' ELSE 'unmatched' END,
           matched::int,reason,
           CASE WHEN matched THEN (click_ts AT TIME ZONE 'UTC')::date END,
           CASE WHEN matched THEN billing_id END,CASE WHEN matched THEN creative_id END,
           CASE WHEN matched THEN app_id END,CASE WHEN matched THEN country END,
           CASE WHEN matched THEN publisher_id END,matched::int
    FROM (SELECT *, reason='matched_buyer_click' AS matched FROM buyer_click_evidence WHERE id=event_key) e
    ON CONFLICT (conversion_event_id,join_mode) DO UPDATE SET
      join_status=excluded.join_status,confidence=excluded.confidence,reason=excluded.reason,
      matched_metric_date=excluded.matched_metric_date,matched_billing_id=excluded.matched_billing_id,
      matched_creative_id=excluded.matched_creative_id,matched_app_id=excluded.matched_app_id,
      matched_country=excluded.matched_country,matched_publisher_id=excluded.matched_publisher_id,
      matched_clicks=excluded.matched_clicks,updated_at=now();
$$;
CREATE FUNCTION refresh_buyer_click_match() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Serialize concurrent arrival of the same buyer/click pair in either order.
    PERFORM pg_advisory_xact_lock(hashtext(NEW.buyer_id),hashtext(NEW.click_id));
    IF TG_TABLE_NAME='conversion_events' THEN
        PERFORM record_buyer_click_match(NEW.id);
    ELSE
        DELETE FROM conversion_attribution_joins j USING conversion_events e
          WHERE j.conversion_event_id=e.id AND j.join_mode='fallback_creative_time'
            AND e.buyer_id=NEW.buyer_id AND e.click_id=NEW.click_id;
        PERFORM record_buyer_click_match(id) FROM conversion_events
          WHERE buyer_id=NEW.buyer_id AND click_id=NEW.click_id;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER match_incoming_conversion AFTER INSERT ON conversion_events
    FOR EACH ROW WHEN (NEW.click_id IS NOT NULL) EXECUTE FUNCTION refresh_buyer_click_match();
CREATE TRIGGER match_late_click AFTER INSERT ON buyer_clicks
    FOR EACH ROW EXECUTE FUNCTION refresh_buyer_click_match();

-- Keep provider payloads unchanged. Missing creative and config keys may be recovered only
-- from a verified click. An advertised app in a postback is not a publisher's app.
CREATE VIEW buyer_attributed_events AS
SELECT e.id,e.buyer_id,e.event_ts,e.event_type,e.attribution_type,e.fraud_status,e.currency,e.event_value,
       e.source_type,coalesce(j.matched_app_id,e.app_id) app_id,
       coalesce(j.matched_creative_id,e.creative_id) creative_id,
       coalesce(j.matched_billing_id,e.billing_id) billing_id,
       coalesce(j.matched_country,e.country) country,
       coalesce(j.matched_publisher_id,e.publisher_id) publisher_id
FROM conversion_events e LEFT JOIN conversion_attribution_joins j
  ON j.conversion_event_id=e.id AND j.buyer_id=e.buyer_id AND j.join_mode='exact_clickid' AND j.join_status='matched';

INSERT INTO schema_migrations(version,applied_at,description)
VALUES ('079_buyer_inventory',CURRENT_TIMESTAMP,'Buyer click evidence and measured placement delivery')
ON CONFLICT (version) DO NOTHING;
