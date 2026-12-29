-- 080_inventory_reporting_integrity.sql
-- Additive revision-scoped ingestion staging, immutable report definitions,
-- family-native metric reconciliation, guarded publication, _v2 inventory
-- serving tables, and independent Gmail/historical-gap tracking.
-- Legacy tables and migration 069 views remain structurally untouched.

-- 1. Expected report definitions (semantic & date-range fields frozen once referenced; only scheduling state mutable)
CREATE TABLE IF NOT EXISTS buyer_expected_reports (
    buyer_account_id          TEXT NOT NULL,
    report_definition_id      TEXT NOT NULL,     -- e.g., 'S2_daily', 'S5_daily', 'Q2_daily', 'W_total_daily', 'A_anchor_daily'
    definition_version        INTEGER NOT NULL DEFAULT 1,
    effective_from            DATE NOT NULL,
    effective_to              DATE,
    report_family             TEXT NOT NULL,     -- S, Q, G, P, F, W, A
    source_report             TEXT NOT NULL,
    cadence                   TEXT NOT NULL CHECK (cadence IN ('daily', 'rolling_7d')),
    expectation_state         TEXT NOT NULL CHECK (expectation_state IN ('scheduled_active', 'desired_unscheduled', 'paused')),
    verified_environment      TEXT NOT NULL DEFAULT 'unverified'
                                  CHECK (verified_environment IN ('app', 'web', 'mixed', 'unverified')),
    correction_authority_rank INTEGER NOT NULL DEFAULT 100, -- lower = stronger authority (independent of delivery_ts)
    priority_rank             INTEGER NOT NULL DEFAULT 100, -- lower = preferred parallel layout within same authority & cadence
    required_columns          TEXT[] NOT NULL DEFAULT '{}',
    eligible_outputs          TEXT[] NOT NULL DEFAULT '{}',
    notes                     TEXT,
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (effective_to IS NULL OR effective_from <= effective_to),
    PRIMARY KEY (buyer_account_id, report_definition_id, definition_version),
    UNIQUE (buyer_account_id, report_definition_id, effective_from),
    UNIQUE (buyer_account_id, report_definition_id, definition_version, source_report, cadence)
);

-- 2. File-level ingestion revisions (frozen once file_validation_state leaves 'pending')
CREATE TABLE IF NOT EXISTS ingestion_revisions (
    revision_seq          BIGSERIAL PRIMARY KEY,
    revision_id           TEXT NOT NULL UNIQUE,
    buyer_account_id      TEXT NOT NULL,
    report_definition_id  TEXT NOT NULL,
    definition_version    INTEGER NOT NULL,
    source_report         TEXT NOT NULL,
    cadence               TEXT NOT NULL CHECK (cadence IN ('daily', 'rolling_7d')),
    gmail_message_id      TEXT,
    file_index            INTEGER NOT NULL DEFAULT 0,
    original_filename     TEXT,
    content_sha256        TEXT NOT NULL,
    delivery_ts           TIMESTAMPTZ,
    metric_date_start     DATE NOT NULL,
    metric_date_end       DATE NOT NULL,
    rows_read             BIGINT NOT NULL DEFAULT 0,
    rows_unique_in_file   BIGINT NOT NULL DEFAULT 0,
    identical_duplicates  BIGINT NOT NULL DEFAULT 0,
    metric_conflicts      BIGINT NOT NULL DEFAULT 0,
    file_validation_state TEXT NOT NULL DEFAULT 'pending'
                              CHECK (file_validation_state IN ('pending', 'passed', 'failed', 'aborted_conflict', 'aborted_schema', 'aborted_scope')),
    missing_columns       TEXT[] NOT NULL DEFAULT '{}',
    error_detail          TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    validated_at          TIMESTAMPTZ,
    CHECK (metric_date_start <= metric_date_end),
    FOREIGN KEY (buyer_account_id, report_definition_id, definition_version, source_report, cadence)
        REFERENCES buyer_expected_reports (buyer_account_id, report_definition_id, definition_version, source_report, cadence),
    UNIQUE (buyer_account_id, report_definition_id, definition_version, metric_date_start, metric_date_end, content_sha256),
    UNIQUE (revision_id, buyer_account_id, report_definition_id, definition_version, source_report, cadence, file_validation_state, metric_date_start, metric_date_end)
);

-- Freeze ALL semantic & validity fields on referenced buyer_expected_reports (allow only expectation_state, notes, updated_at)
CREATE OR REPLACE FUNCTION prevent_referenced_definition_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM ingestion_revisions
        WHERE buyer_account_id = OLD.buyer_account_id
          AND report_definition_id = OLD.report_definition_id
          AND definition_version = OLD.definition_version
    ) THEN
        IF TG_OP = 'DELETE' OR (
            NEW.report_family IS DISTINCT FROM OLD.report_family OR
            NEW.source_report IS DISTINCT FROM OLD.source_report OR
            NEW.cadence IS DISTINCT FROM OLD.cadence OR
            NEW.effective_from IS DISTINCT FROM OLD.effective_from OR
            NEW.effective_to IS DISTINCT FROM OLD.effective_to OR
            NEW.verified_environment IS DISTINCT FROM OLD.verified_environment OR
            NEW.correction_authority_rank IS DISTINCT FROM OLD.correction_authority_rank OR
            NEW.priority_rank IS DISTINCT FROM OLD.priority_rank OR
            NEW.required_columns IS DISTINCT FROM OLD.required_columns OR
            NEW.eligible_outputs IS DISTINCT FROM OLD.eligible_outputs
        ) THEN
            RAISE EXCEPTION 'Referenced buyer_expected_reports version (%, %, %) is immutable; create a new definition_version instead',
                OLD.buyer_account_id, OLD.report_definition_id, OLD.definition_version;
        END IF;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_referenced_definition_mutation ON buyer_expected_reports;
CREATE TRIGGER trg_prevent_referenced_definition_mutation
BEFORE UPDATE OR DELETE ON buyer_expected_reports
FOR EACH ROW EXECUTE FUNCTION prevent_referenced_definition_mutation();

-- Freeze validated revision identity, content, ordering & date bounds (allow only error_detail annotation)
CREATE OR REPLACE FUNCTION prevent_validated_revision_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.file_validation_state <> 'pending' THEN
        IF TG_OP = 'DELETE' OR (
            NEW.revision_seq IS DISTINCT FROM OLD.revision_seq OR
            NEW.revision_id IS DISTINCT FROM OLD.revision_id OR
            NEW.buyer_account_id IS DISTINCT FROM OLD.buyer_account_id OR
            NEW.report_definition_id IS DISTINCT FROM OLD.report_definition_id OR
            NEW.definition_version IS DISTINCT FROM OLD.definition_version OR
            NEW.source_report IS DISTINCT FROM OLD.source_report OR
            NEW.cadence IS DISTINCT FROM OLD.cadence OR
            NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256 OR
            NEW.delivery_ts IS DISTINCT FROM OLD.delivery_ts OR
            NEW.metric_date_start IS DISTINCT FROM OLD.metric_date_start OR
            NEW.metric_date_end IS DISTINCT FROM OLD.metric_date_end OR
            NEW.rows_read IS DISTINCT FROM OLD.rows_read OR
            NEW.rows_unique_in_file IS DISTINCT FROM OLD.rows_unique_in_file OR
            NEW.identical_duplicates IS DISTINCT FROM OLD.identical_duplicates OR
            NEW.metric_conflicts IS DISTINCT FROM OLD.metric_conflicts OR
            NEW.file_validation_state IS DISTINCT FROM OLD.file_validation_state OR
            NEW.validated_at IS DISTINCT FROM OLD.validated_at
        ) THEN
            RAISE EXCEPTION 'Validated ingestion_revisions row (%) is immutable; submit a new revision for corrections',
                OLD.revision_id;
        END IF;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_validated_revision_mutation ON ingestion_revisions;
CREATE TRIGGER trg_prevent_validated_revision_mutation
BEFORE UPDATE OR DELETE ON ingestion_revisions
FOR EACH ROW EXECUTE FUNCTION prevent_validated_revision_mutation();

-- 3. Per-day verified manifest (with family-native JSONB metric evidence + per-key digest)
CREATE TABLE IF NOT EXISTS ingestion_revision_days (
    revision_id               TEXT NOT NULL,
    buyer_account_id          TEXT NOT NULL,
    report_definition_id      TEXT NOT NULL,
    definition_version        INTEGER NOT NULL,
    source_report             TEXT NOT NULL,
    cadence                   TEXT NOT NULL CHECK (cadence IN ('daily', 'rolling_7d')),
    parent_validation_state   TEXT NOT NULL DEFAULT 'passed' CHECK (parent_validation_state = 'passed'),
    parent_date_start         DATE NOT NULL,
    parent_date_end           DATE NOT NULL,
    metric_date               DATE NOT NULL,
    row_count                 BIGINT NOT NULL DEFAULT 0 CHECK (row_count >= 0),
    source_metric_evidence    JSONB NOT NULL DEFAULT '{}'::jsonb, -- {metric: {non_null_count, total}} per family's native metrics
    source_key_digest         TEXT,            -- deterministic md5 over ','-joined jsonb_build_array(row_hash, ...)::text ordered by row_hash (retains NULL positions)
    spend_micros_total        BIGINT,          -- convenience mirror for spend-bearing families (NULL for P/G/F)
    impressions_total         BIGINT,          -- convenience mirror for impression-bearing families (NULL for F)
    excluded_unknown_spend    BIGINT,          -- explicit 0 when no unknown exclusions; NULL when excluded cost is unknown
    is_zero_row_day           BOOLEAN NOT NULL DEFAULT FALSE,
    pg_staged_ok              BOOLEAN NOT NULL DEFAULT FALSE,
    gcs_uri                   TEXT,
    gcs_uploaded_ok           BOOLEAN NOT NULL DEFAULT FALSE,
    bq_attempt                INTEGER NOT NULL DEFAULT 1 CHECK (bq_attempt >= 1),
    bq_load_job_id            TEXT,            -- deterministic: rtbcat_{table}_{revision_id}_{YYYYMMDD}_a{bq_attempt}
    bq_job_state              TEXT NOT NULL DEFAULT 'not_started'
                                  CHECK (bq_job_state IN ('not_started', 'submitted_unknown', 'running', 'succeeded', 'failed_terminal')),
    bq_loaded_ok              BOOLEAN NOT NULL DEFAULT FALSE,
    legacy_sync_ok            BOOLEAN NOT NULL DEFAULT FALSE,
    manifest_state            TEXT NOT NULL DEFAULT 'staging'
                                  CHECK (manifest_state IN ('staging', 'verified', 'superseded', 'failed')),
    verified_at               TIMESTAMPTZ,
    PRIMARY KEY (revision_id, metric_date),
    CHECK (metric_date BETWEEN parent_date_start AND parent_date_end),
    CHECK (NOT bq_loaded_ok OR (bq_job_state = 'succeeded' AND bq_load_job_id IS NOT NULL)),
    CHECK (NOT gcs_uploaded_ok OR gcs_uri IS NOT NULL),
    CHECK (NOT is_zero_row_day OR (row_count = 0 AND source_metric_evidence = '{}'::jsonb AND source_key_digest IS NULL AND COALESCE(impressions_total, 0) = 0 AND COALESCE(spend_micros_total, 0) = 0)),
    CHECK (
        manifest_state NOT IN ('verified', 'superseded')
        OR (pg_staged_ok AND (
            (is_zero_row_day AND row_count = 0)
            OR (NOT is_zero_row_day AND row_count > 0 AND source_metric_evidence <> '{}'::jsonb AND source_key_digest IS NOT NULL AND gcs_uploaded_ok AND bq_loaded_ok)
        ))
    ),
    FOREIGN KEY (revision_id, buyer_account_id, report_definition_id, definition_version, source_report, cadence, parent_validation_state, parent_date_start, parent_date_end)
        REFERENCES ingestion_revisions (revision_id, buyer_account_id, report_definition_id, definition_version, source_report, cadence, file_validation_state, metric_date_start, metric_date_end),
    UNIQUE (revision_id, metric_date, buyer_account_id, source_report),
    UNIQUE (buyer_account_id, source_report, metric_date, revision_id, report_definition_id, definition_version, manifest_state)
);

-- Freeze manifest evidence once pg_staged_ok = TRUE (allow operational retry/publication fields to advance)
CREATE OR REPLACE FUNCTION prevent_staged_manifest_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.pg_staged_ok THEN
        IF TG_OP = 'DELETE' OR (
            NEW.row_count IS DISTINCT FROM OLD.row_count OR
            NEW.source_metric_evidence IS DISTINCT FROM OLD.source_metric_evidence OR
            NEW.source_key_digest IS DISTINCT FROM OLD.source_key_digest OR
            NEW.spend_micros_total IS DISTINCT FROM OLD.spend_micros_total OR
            NEW.impressions_total IS DISTINCT FROM OLD.impressions_total OR
            NEW.excluded_unknown_spend IS DISTINCT FROM OLD.excluded_unknown_spend OR
            NEW.is_zero_row_day IS DISTINCT FROM OLD.is_zero_row_day OR
            NOT NEW.pg_staged_ok
        ) THEN
            RAISE EXCEPTION 'Staged manifest evidence for (%, %) is immutable once pg_staged_ok=TRUE',
                OLD.revision_id, OLD.metric_date;
        END IF;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_staged_manifest_mutation ON ingestion_revision_days;
CREATE TRIGGER trg_prevent_staged_manifest_mutation
BEFORE UPDATE OR DELETE ON ingestion_revision_days
FOR EACH ROW EXECUTE FUNCTION prevent_staged_manifest_mutation();

-- 4. Authoritative published revision per (buyer, source_report, metric_date)
CREATE TABLE IF NOT EXISTS published_report_revisions (
    buyer_account_id          TEXT NOT NULL,
    source_report             TEXT NOT NULL,
    metric_date               DATE NOT NULL,
    revision_id               TEXT NOT NULL,
    report_definition_id      TEXT NOT NULL,
    definition_version        INTEGER NOT NULL,
    required_state            TEXT NOT NULL DEFAULT 'verified' CHECK (required_state = 'verified'),
    cadence                   TEXT NOT NULL,
    correction_authority_rank INTEGER NOT NULL,
    priority_rank             INTEGER NOT NULL,
    delivery_ts               TIMESTAMPTZ,
    revision_seq              BIGINT NOT NULL,
    row_count                 BIGINT NOT NULL DEFAULT 0,
    source_metric_evidence    JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_key_digest         TEXT,
    spend_micros_total        BIGINT,
    impressions_total         BIGINT,
    excluded_unknown_spend    BIGINT,
    is_zero_row_day           BOOLEAN NOT NULL DEFAULT FALSE,
    published_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (buyer_account_id, source_report, metric_date),
    FOREIGN KEY (buyer_account_id, source_report, metric_date, revision_id, report_definition_id, definition_version, required_state)
        REFERENCES ingestion_revision_days (buyer_account_id, source_report, metric_date, revision_id, report_definition_id, definition_version, manifest_state)
);

CREATE OR REPLACE FUNCTION guard_staged_fact_writes()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    v_rev   TEXT := COALESCE(NEW.revision_id, OLD.revision_id);
    v_day   DATE := COALESCE(NEW.metric_date, OLD.metric_date);
    v_state TEXT;
    v_ok    BOOLEAN;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Staged facts are append-only during staging; create a new revision for corrections';
    END IF;

    SELECT manifest_state, pg_staged_ok
    INTO v_state, v_ok
    FROM ingestion_revision_days
    WHERE revision_id = v_rev AND metric_date = v_day
    FOR SHARE;

    IF NOT FOUND OR v_state <> 'staging' OR v_ok THEN
        RAISE EXCEPTION 'Cannot % staged facts for (%, %): manifest_state=%, pg_staged_ok=%',
            TG_OP, v_rev, v_day, COALESCE(v_state, 'MISSING'), COALESCE(v_ok::text, 'NULL');
    END IF;

    RETURN COALESCE(NEW, OLD);
END;
$$;

CREATE TABLE IF NOT EXISTS rtb_daily_staged (
    revision_id            TEXT NOT NULL,
    metric_date            DATE NOT NULL,
    row_hash               TEXT NOT NULL,
    buyer_account_id       TEXT NOT NULL,
    source_report          TEXT NOT NULL,
    hour                   SMALLINT NOT NULL DEFAULT -1,
    billing_id             TEXT,
    creative_id            TEXT,
    creative_size          TEXT,
    creative_format        TEXT,
    country                TEXT,
    platform               TEXT,
    environment            TEXT,
    publisher_id           TEXT,
    publisher_name         TEXT,
    publisher_domain       TEXT,
    app_id                 TEXT,
    app_name               TEXT,
    bidder_id              TEXT,
    reached_queries        BIGINT,
    impressions            BIGINT,
    clicks                 BIGINT,
    spend_micros           BIGINT,
    bids                   BIGINT,
    bids_in_auction        BIGINT,
    auctions_won           BIGINT,
    video_starts           BIGINT,
    video_completions      BIGINT,
    viewable_impressions   BIGINT,
    measurable_impressions BIGINT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (revision_id, metric_date, row_hash),
    FOREIGN KEY (revision_id, metric_date, buyer_account_id, source_report)
        REFERENCES ingestion_revision_days (revision_id, metric_date, buyer_account_id, source_report) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rtb_bidstream_staged (
    revision_id          TEXT NOT NULL,
    metric_date          DATE NOT NULL,
    row_hash             TEXT NOT NULL,
    buyer_account_id     TEXT NOT NULL,
    source_report        TEXT NOT NULL,
    hour                 SMALLINT NOT NULL DEFAULT -1,
    country              TEXT,
    publisher_id         TEXT,
    publisher_name       TEXT,
    platform             TEXT,
    environment          TEXT,
    transaction_type     TEXT,
    bidder_id            TEXT,
    inventory_matches    BIGINT,
    bid_requests         BIGINT,
    successful_responses BIGINT,
    reached_queries      BIGINT,
    bids                 BIGINT,
    bids_in_auction      BIGINT,
    auctions_won         BIGINT,
    impressions          BIGINT,
    clicks               BIGINT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (revision_id, metric_date, row_hash),
    FOREIGN KEY (revision_id, metric_date, buyer_account_id, source_report)
        REFERENCES ingestion_revision_days (revision_id, metric_date, buyer_account_id, source_report) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rtb_bid_filtering_staged (
    revision_id             TEXT NOT NULL,
    metric_date             DATE NOT NULL,
    row_hash                TEXT NOT NULL,
    buyer_account_id        TEXT NOT NULL,
    source_report           TEXT NOT NULL DEFAULT 'bid_filtering',
    hour                    SMALLINT NOT NULL DEFAULT -1,
    country                 TEXT,
    filtering_reason        TEXT NOT NULL,
    creative_id             TEXT,
    billing_id              TEXT,
    publisher_id            TEXT,
    bidder_id               TEXT,
    bids                    BIGINT,
    bids_in_auction         BIGINT,
    opportunity_cost_micros BIGINT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (revision_id, metric_date, row_hash),
    FOREIGN KEY (revision_id, metric_date, buyer_account_id, source_report)
        REFERENCES ingestion_revision_days (revision_id, metric_date, buyer_account_id, source_report) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS web_domain_staged (
    revision_id      TEXT NOT NULL,
    metric_date      DATE NOT NULL,
    row_hash         TEXT NOT NULL,
    buyer_account_id TEXT NOT NULL,
    source_report    TEXT NOT NULL,
    billing_id       TEXT NOT NULL,
    publisher_id     TEXT,
    publisher_domain TEXT NOT NULL,
    country          TEXT NOT NULL DEFAULT '',
    creative_id      TEXT,
    environment      TEXT,
    inventory_type   TEXT NOT NULL CHECK (inventory_type IN ('web', 'app', 'unknown')),
    impressions      BIGINT,
    reached_queries  BIGINT,
    spend_micros     BIGINT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (revision_id, metric_date, row_hash),
    FOREIGN KEY (revision_id, metric_date, buyer_account_id, source_report)
        REFERENCES ingestion_revision_days (revision_id, metric_date, buyer_account_id, source_report) ON DELETE CASCADE
);

DROP TRIGGER IF EXISTS trg_guard_rtb_daily_staged ON rtb_daily_staged;
CREATE TRIGGER trg_guard_rtb_daily_staged BEFORE INSERT OR UPDATE OR DELETE ON rtb_daily_staged FOR EACH ROW EXECUTE FUNCTION guard_staged_fact_writes();
DROP TRIGGER IF EXISTS trg_guard_rtb_bidstream_staged ON rtb_bidstream_staged;
CREATE TRIGGER trg_guard_rtb_bidstream_staged BEFORE INSERT OR UPDATE OR DELETE ON rtb_bidstream_staged FOR EACH ROW EXECUTE FUNCTION guard_staged_fact_writes();
DROP TRIGGER IF EXISTS trg_guard_rtb_bid_filtering_staged ON rtb_bid_filtering_staged;
CREATE TRIGGER trg_guard_rtb_bid_filtering_staged BEFORE INSERT OR UPDATE OR DELETE ON rtb_bid_filtering_staged FOR EACH ROW EXECUTE FUNCTION guard_staged_fact_writes();
DROP TRIGGER IF EXISTS trg_guard_web_domain_staged ON web_domain_staged;
CREATE TRIGGER trg_guard_web_domain_staged BEFORE INSERT OR UPDATE OR DELETE ON web_domain_staged FOR EACH ROW EXECUTE FUNCTION guard_staged_fact_writes();

CREATE TABLE IF NOT EXISTS rtb_app_daily_v2 (
    metric_date         DATE NOT NULL,
    buyer_account_id    TEXT NOT NULL,
    billing_id          TEXT NOT NULL,
    app_id              TEXT NOT NULL CHECK (btrim(app_id) <> ''),
    app_name            TEXT,
    publisher_id        TEXT,          -- NULL when publisher_count > 1
    publisher_count     INTEGER NOT NULL DEFAULT 1,
    reached_queries     BIGINT,
    impressions         BIGINT,
    clicks              BIGINT,
    spend_micros        BIGINT,
    source_report       TEXT NOT NULL,
    spend_source_report TEXT,
    spend_revision_id   TEXT,
    metric_sources      JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision_id         TEXT NOT NULL,
    refreshed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((spend_source_report IS NULL) = (spend_revision_id IS NULL)),
    PRIMARY KEY (metric_date, buyer_account_id, billing_id, app_id)
);

CREATE TABLE IF NOT EXISTS rtb_app_size_daily_v2 (
    metric_date         DATE NOT NULL,
    buyer_account_id    TEXT NOT NULL,
    billing_id          TEXT NOT NULL,
    app_id              TEXT NOT NULL CHECK (btrim(app_id) <> ''),
    creative_size       TEXT NOT NULL,
    creative_format     TEXT NOT NULL DEFAULT '',
    app_name            TEXT,
    reached_queries     BIGINT,
    impressions         BIGINT,
    clicks              BIGINT,
    spend_micros        BIGINT,
    source_report       TEXT NOT NULL,
    spend_source_report TEXT,
    spend_revision_id   TEXT,
    metric_sources      JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision_id         TEXT NOT NULL,
    refreshed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((spend_source_report IS NULL) = (spend_revision_id IS NULL)),
    PRIMARY KEY (metric_date, buyer_account_id, billing_id, app_id, creative_size, creative_format)
);

CREATE TABLE IF NOT EXISTS rtb_app_country_daily_v2 (
    metric_date         DATE NOT NULL,
    buyer_account_id    TEXT NOT NULL,
    billing_id          TEXT NOT NULL,
    app_id              TEXT NOT NULL CHECK (btrim(app_id) <> ''),
    country             TEXT NOT NULL,
    app_name            TEXT,
    reached_queries     BIGINT,
    impressions         BIGINT,
    clicks              BIGINT,
    spend_micros        BIGINT,
    source_report       TEXT NOT NULL,
    spend_source_report TEXT,
    spend_revision_id   TEXT,
    metric_sources      JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision_id         TEXT NOT NULL,
    refreshed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((spend_source_report IS NULL) = (spend_revision_id IS NULL)),
    PRIMARY KEY (metric_date, buyer_account_id, billing_id, app_id, country)
);

CREATE TABLE IF NOT EXISTS rtb_app_creative_daily_v2 (
    metric_date         DATE NOT NULL,
    buyer_account_id    TEXT NOT NULL,
    billing_id          TEXT NOT NULL,
    app_id              TEXT NOT NULL CHECK (btrim(app_id) <> ''),
    creative_id         TEXT NOT NULL,
    creative_size       TEXT,
    creative_format     TEXT,
    app_name            TEXT,
    reached_queries     BIGINT,
    impressions         BIGINT,
    clicks              BIGINT,
    spend_micros        BIGINT,
    source_report       TEXT NOT NULL,
    spend_source_report TEXT,
    spend_revision_id   TEXT,
    metric_sources      JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision_id         TEXT NOT NULL,
    refreshed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((spend_source_report IS NULL) = (spend_revision_id IS NULL)),
    PRIMARY KEY (metric_date, buyer_account_id, billing_id, app_id, creative_id)
);

CREATE TABLE IF NOT EXISTS web_domain_daily_v2 (
    metric_date         DATE NOT NULL,
    buyer_account_id    TEXT NOT NULL,
    billing_id          TEXT NOT NULL,
    inventory_type      TEXT NOT NULL CHECK (inventory_type IN ('web', 'app', 'unknown')),
    publisher_domain    TEXT NOT NULL,
    publisher_id        TEXT,          -- NULL when publisher_count > 1
    publisher_count     INTEGER NOT NULL DEFAULT 1,
    is_remainder        BOOLEAN NOT NULL DEFAULT FALSE,
    impressions         BIGINT,
    reached_queries     BIGINT,
    spend_micros        BIGINT,
    source_report       TEXT NOT NULL DEFAULT 'web_domains',
    spend_source_report TEXT,
    spend_revision_id   TEXT,
    metric_sources      JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision_id         TEXT NOT NULL,
    ingested_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((spend_source_report IS NULL) = (spend_revision_id IS NULL)),
    PRIMARY KEY (metric_date, buyer_account_id, billing_id, inventory_type, publisher_domain)
);

CREATE TABLE IF NOT EXISTS web_domain_country_daily_v2 (
    metric_date         DATE NOT NULL,
    buyer_account_id    TEXT NOT NULL,
    billing_id          TEXT NOT NULL,
    country             TEXT NOT NULL, -- '__MISSING_COUNTRY__' when absent in a country report
    inventory_type      TEXT NOT NULL CHECK (inventory_type IN ('web', 'app', 'unknown')),
    publisher_domain    TEXT NOT NULL,
    publisher_id        TEXT,
    publisher_count     INTEGER NOT NULL DEFAULT 1,
    is_remainder        BOOLEAN NOT NULL DEFAULT FALSE,
    impressions         BIGINT,
    reached_queries     BIGINT,
    spend_micros        BIGINT,
    source_report       TEXT NOT NULL DEFAULT 'web_domains_country',
    spend_source_report TEXT,
    spend_revision_id   TEXT,
    metric_sources      JSONB NOT NULL DEFAULT '{}'::jsonb,
    revision_id         TEXT NOT NULL,
    ingested_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((spend_source_report IS NULL) = (spend_revision_id IS NULL)),
    PRIMARY KEY (metric_date, buyer_account_id, billing_id, country, inventory_type, publisher_domain)
);

CREATE INDEX IF NOT EXISTS idx_rtb_app_daily_v2_buyer_date ON rtb_app_daily_v2 (buyer_account_id, metric_date);
CREATE INDEX IF NOT EXISTS idx_rtb_app_daily_v2_buyer_name ON rtb_app_daily_v2 (buyer_account_id, lower(app_name)) WHERE app_name IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_rtb_app_country_v2_buyer_date ON rtb_app_country_daily_v2 (buyer_account_id, metric_date);
CREATE INDEX IF NOT EXISTS idx_rtb_app_creative_v2_buyer_date ON rtb_app_creative_daily_v2 (buyer_account_id, metric_date);
CREATE INDEX IF NOT EXISTS idx_rtb_app_size_v2_buyer_date ON rtb_app_size_daily_v2 (buyer_account_id, metric_date);
CREATE INDEX IF NOT EXISTS idx_web_domain_daily_v2_buyer_date ON web_domain_daily_v2 (buyer_account_id, inventory_type, metric_date);
CREATE INDEX IF NOT EXISTS idx_web_domain_country_v2_buyer_date ON web_domain_country_daily_v2 (buyer_account_id, inventory_type, metric_date);

CREATE TABLE IF NOT EXISTS gmail_mailbox_observations (
    gmail_message_id     TEXT NOT NULL,
    observed_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    buyer_account_id     TEXT,
    report_definition_id TEXT,
    message_received_at  TIMESTAMPTZ,
    gmail_is_unread      BOOLEAN,       -- NULL when mailbox state unavailable
    expected_file_count  INTEGER,
    PRIMARY KEY (gmail_message_id, observed_at)
);

CREATE TABLE IF NOT EXISTS gmail_message_files (
    gmail_message_id  TEXT NOT NULL,
    file_index        INTEGER NOT NULL,
    original_filename TEXT,
    content_sha256    TEXT,
    revision_id       TEXT REFERENCES ingestion_revisions(revision_id),
    attempt_count     INTEGER NOT NULL DEFAULT 1,
    status            TEXT NOT NULL CHECK (status IN ('downloaded', 'pending_days', 'verified', 'superseded', 'failed')),
    error_detail      TEXT,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (gmail_message_id, file_index)
);

CREATE TABLE IF NOT EXISTS gmail_historical_gap_register (
    gmail_message_id     TEXT PRIMARY KEY,
    buyer_account_id     TEXT,
    report_family        TEXT,
    expected_metric_date DATE,
    received_at          TIMESTAMPTZ,
    http_status          INTEGER,
    coverage_status      TEXT NOT NULL CHECK (coverage_status IN ('uncovered', 'overlapped_unverified', 'recovered', 'accepted_gap')),
    notes                TEXT,
    recorded_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Helper: build {non_null_count, total} with completeness-checked NULL for partial unknowns
CREATE OR REPLACE FUNCTION _metric_summary_json(p_rows BIGINT, p_non_null BIGINT, p_sum NUMERIC)
RETURNS JSONB LANGUAGE sql IMMUTABLE AS $$
    SELECT jsonb_build_object(
        'non_null_count', p_non_null,
        'total', CASE WHEN p_rows > 0 AND p_non_null = p_rows THEN p_sum ELSE NULL END
    );
$$;

-- Reconcile family-native metrics and per-key digest for all 4 staging tables (S/Q/A, P/G, F, W)
CREATE OR REPLACE FUNCTION reconcile_staged_day_evidence(
    p_buyer         TEXT,
    p_source_report TEXT,
    p_revision_id   TEXT,
    p_metric_date   DATE
) RETURNS TABLE(staged_rows BIGINT, staged_evidence JSONB, staged_key_digest TEXT)
LANGUAGE plpgsql AS $$
BEGIN
    IF p_source_report IN ('rtb_bidstream_publisher', 'rtb_bidstream_geo') THEN
        RETURN QUERY
        SELECT COUNT(*)::BIGINT,
               CASE WHEN COUNT(*) = 0 THEN '{}'::jsonb ELSE jsonb_build_object(
                   'bid_requests',         _metric_summary_json(COUNT(*), COUNT(bid_requests),         SUM(bid_requests)),
                   'inventory_matches',    _metric_summary_json(COUNT(*), COUNT(inventory_matches),    SUM(inventory_matches)),
                   'successful_responses', _metric_summary_json(COUNT(*), COUNT(successful_responses), SUM(successful_responses)),
                   'reached_queries',      _metric_summary_json(COUNT(*), COUNT(reached_queries),      SUM(reached_queries)),
                   'bids',                 _metric_summary_json(COUNT(*), COUNT(bids),                 SUM(bids)),
                   'bids_in_auction',      _metric_summary_json(COUNT(*), COUNT(bids_in_auction),      SUM(bids_in_auction)),
                   'auctions_won',         _metric_summary_json(COUNT(*), COUNT(auctions_won),         SUM(auctions_won)),
                   'impressions',          _metric_summary_json(COUNT(*), COUNT(impressions),          SUM(impressions)),
                   'clicks',               _metric_summary_json(COUNT(*), COUNT(clicks),               SUM(clicks))
               ) END,
               md5(string_agg(
                   jsonb_build_array(row_hash, bid_requests, inventory_matches, successful_responses, reached_queries, bids, bids_in_auction, auctions_won, impressions, clicks)::text,
                   ',' ORDER BY row_hash
               ))
        FROM rtb_bidstream_staged
        WHERE revision_id = p_revision_id AND metric_date = p_metric_date
          AND buyer_account_id = p_buyer AND source_report = p_source_report;

    ELSIF p_source_report = 'bid_filtering' THEN
        RETURN QUERY
        SELECT COUNT(*)::BIGINT,
               CASE WHEN COUNT(*) = 0 THEN '{}'::jsonb ELSE jsonb_build_object(
                   'bids',                    _metric_summary_json(COUNT(*), COUNT(bids),                    SUM(bids)),
                   'bids_in_auction',         _metric_summary_json(COUNT(*), COUNT(bids_in_auction),         SUM(bids_in_auction)),
                   'opportunity_cost_micros', _metric_summary_json(COUNT(*), COUNT(opportunity_cost_micros), SUM(opportunity_cost_micros))
               ) END,
               md5(string_agg(
                   jsonb_build_array(row_hash, hour, filtering_reason, bids, bids_in_auction, opportunity_cost_micros)::text,
                   ',' ORDER BY row_hash
               ))
        FROM rtb_bid_filtering_staged
        WHERE revision_id = p_revision_id AND metric_date = p_metric_date
          AND buyer_account_id = p_buyer AND source_report = p_source_report;

    ELSIF p_source_report IN ('web_domains', 'web_domains_country') THEN
        RETURN QUERY
        SELECT COUNT(*)::BIGINT,
               CASE WHEN COUNT(*) = 0 THEN '{}'::jsonb ELSE jsonb_build_object(
                   'impressions',     _metric_summary_json(COUNT(*), COUNT(impressions),     SUM(impressions)),
                   'reached_queries', _metric_summary_json(COUNT(*), COUNT(reached_queries), SUM(reached_queries)),
                   'spend_micros',    _metric_summary_json(COUNT(*), COUNT(spend_micros),    SUM(spend_micros))
               ) END,
               md5(string_agg(
                   jsonb_build_array(row_hash, impressions, reached_queries, spend_micros)::text,
                   ',' ORDER BY row_hash
               ))
        FROM web_domain_staged
        WHERE revision_id = p_revision_id AND metric_date = p_metric_date
          AND buyer_account_id = p_buyer AND source_report = p_source_report;

    ELSE
        -- S (buyer_spend), Q (performance_detail), and A_* (app_performance / app_country / app_creative / app_size / app_supply)
        RETURN QUERY
        SELECT COUNT(*)::BIGINT,
               CASE WHEN COUNT(*) = 0 THEN '{}'::jsonb ELSE jsonb_build_object(
                   'reached_queries',        _metric_summary_json(COUNT(*), COUNT(reached_queries),        SUM(reached_queries)),
                   'impressions',            _metric_summary_json(COUNT(*), COUNT(impressions),            SUM(impressions)),
                   'clicks',                 _metric_summary_json(COUNT(*), COUNT(clicks),                 SUM(clicks)),
                   'spend_micros',           _metric_summary_json(COUNT(*), COUNT(spend_micros),           SUM(spend_micros)),
                   'bids',                   _metric_summary_json(COUNT(*), COUNT(bids),                   SUM(bids)),
                   'bids_in_auction',        _metric_summary_json(COUNT(*), COUNT(bids_in_auction),        SUM(bids_in_auction)),
                   'auctions_won',           _metric_summary_json(COUNT(*), COUNT(auctions_won),           SUM(auctions_won)),
                   'video_starts',           _metric_summary_json(COUNT(*), COUNT(video_starts),           SUM(video_starts)),
                   'video_completions',      _metric_summary_json(COUNT(*), COUNT(video_completions),      SUM(video_completions)),
                   'viewable_impressions',   _metric_summary_json(COUNT(*), COUNT(viewable_impressions),   SUM(viewable_impressions)),
                   'measurable_impressions', _metric_summary_json(COUNT(*), COUNT(measurable_impressions), SUM(measurable_impressions))
               ) END,
               md5(string_agg(
                   jsonb_build_array(row_hash, reached_queries, impressions, clicks, spend_micros, bids, bids_in_auction, auctions_won, video_starts, video_completions, viewable_impressions, measurable_impressions)::text,
                   ',' ORDER BY row_hash
               ))
        FROM rtb_daily_staged
        WHERE revision_id = p_revision_id AND metric_date = p_metric_date
          AND buyer_account_id = p_buyer AND source_report = p_source_report;
    END IF;
END;
$$;

-- Executable guarded publisher (caller owns BEGIN/COMMIT)
CREATE OR REPLACE FUNCTION publish_revision_day(
    p_buyer         TEXT,
    p_source_report TEXT,
    p_metric_date   DATE,
    p_revision_id   TEXT
) RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    v_cand        RECORD;
    v_curr        published_report_revisions%ROWTYPE;
    v_has_curr    BOOLEAN;
    v_ev          RECORD;
    v_cand_beats  BOOLEAN;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext(p_buyer || '|' || p_metric_date::text));

    SELECT r.revision_seq, r.delivery_ts, r.file_validation_state, r.metric_date_start, r.metric_date_end,
           def.correction_authority_rank, def.priority_rank, def.cadence AS def_cadence,
           def.effective_from, def.effective_to,
           d.*
    INTO v_cand
    FROM ingestion_revision_days d
    JOIN ingestion_revisions r
      ON r.revision_id = d.revision_id
     AND r.buyer_account_id = d.buyer_account_id
     AND r.report_definition_id = d.report_definition_id
     AND r.definition_version = d.definition_version
     AND r.source_report = d.source_report
    JOIN buyer_expected_reports def
      ON def.buyer_account_id = r.buyer_account_id
     AND def.report_definition_id = r.report_definition_id
     AND def.definition_version = r.definition_version
    WHERE d.revision_id = p_revision_id
      AND d.metric_date = p_metric_date
      AND d.buyer_account_id = p_buyer
      AND d.source_report = p_source_report
    FOR UPDATE OF r, d;

    IF NOT FOUND
       OR v_cand.file_validation_state <> 'passed'
       OR p_metric_date NOT BETWEEN v_cand.metric_date_start AND v_cand.metric_date_end
       OR p_metric_date < v_cand.effective_from
       OR (v_cand.effective_to IS NOT NULL AND p_metric_date > v_cand.effective_to)
       OR NOT v_cand.pg_staged_ok THEN
        RAISE EXCEPTION 'Ineligible revision day (%, %, %, %)', p_buyer, p_source_report, p_metric_date, p_revision_id;
    END IF;

    SELECT * INTO v_ev FROM reconcile_staged_day_evidence(p_buyer, p_source_report, p_revision_id, p_metric_date);

    IF v_cand.is_zero_row_day THEN
        IF v_ev.staged_rows <> 0 OR v_cand.row_count <> 0 OR v_cand.source_metric_evidence <> '{}'::jsonb OR v_cand.source_key_digest IS NOT NULL THEN
            RAISE EXCEPTION 'Contradictory empty-day manifest for (%, %)', p_revision_id, p_metric_date;
        END IF;
    ELSE
        IF v_ev.staged_rows = 0
           OR v_ev.staged_rows <> v_cand.row_count
           OR v_cand.impressions_total IS DISTINCT FROM (v_ev.staged_evidence #>> '{impressions,total}')::numeric
           OR v_cand.spend_micros_total IS DISTINCT FROM (v_ev.staged_evidence #>> '{spend_micros,total}')::numeric
           OR v_ev.staged_evidence IS DISTINCT FROM v_cand.source_metric_evidence
           OR v_ev.staged_key_digest IS DISTINCT FROM v_cand.source_key_digest
           OR NOT (v_cand.gcs_uploaded_ok AND v_cand.bq_loaded_ok AND v_cand.bq_job_state = 'succeeded' AND v_cand.bq_load_job_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Unreconciled or incomplete non-empty manifest for (%, %): staged_rows=%, manifest_rows=%',
                p_revision_id, p_metric_date, v_ev.staged_rows, v_cand.row_count;
        END IF;
    END IF;

    SELECT * INTO v_curr
    FROM published_report_revisions
    WHERE buyer_account_id = p_buyer AND source_report = p_source_report AND metric_date = p_metric_date
    FOR UPDATE;
    v_has_curr := FOUND;

    IF v_has_curr AND v_curr.revision_id = p_revision_id THEN
        RETURN 'already_published';
    END IF;

    IF v_has_curr THEN
        v_cand_beats := (
            v_cand.correction_authority_rank,
            CASE WHEN v_cand.def_cadence = 'daily' THEN 1 ELSE 2 END,
            v_cand.priority_rank,
            -EXTRACT(EPOCH FROM COALESCE(v_cand.delivery_ts, TIMESTAMP WITH TIME ZONE '1970-01-01 00:00:00+00')),
            -v_cand.revision_seq
        ) < (
            v_curr.correction_authority_rank,
            CASE WHEN v_curr.cadence = 'daily' THEN 1 ELSE 2 END,
            v_curr.priority_rank,
            -EXTRACT(EPOCH FROM COALESCE(v_curr.delivery_ts, TIMESTAMP WITH TIME ZONE '1970-01-01 00:00:00+00')),
            -v_curr.revision_seq
        );
        IF NOT v_cand_beats THEN
            UPDATE ingestion_revision_days
               SET manifest_state = 'superseded', verified_at = COALESCE(verified_at, NOW())
             WHERE revision_id = p_revision_id AND metric_date = p_metric_date;
            RETURN 'superseded';
        END IF;
    END IF;

    UPDATE ingestion_revision_days
       SET manifest_state = 'verified', verified_at = COALESCE(verified_at, NOW())
     WHERE revision_id = p_revision_id AND metric_date = p_metric_date;

    INSERT INTO published_report_revisions (
        buyer_account_id, source_report, metric_date, revision_id, report_definition_id, definition_version,
        cadence, correction_authority_rank, priority_rank, delivery_ts, revision_seq,
        row_count, source_metric_evidence, source_key_digest, spend_micros_total, impressions_total, excluded_unknown_spend, is_zero_row_day
    ) VALUES (
        p_buyer, p_source_report, p_metric_date, p_revision_id, v_cand.report_definition_id, v_cand.definition_version,
        v_cand.def_cadence, v_cand.correction_authority_rank, v_cand.priority_rank, v_cand.delivery_ts, v_cand.revision_seq,
        v_cand.row_count, v_cand.source_metric_evidence, v_cand.source_key_digest, v_cand.spend_micros_total, v_cand.impressions_total, v_cand.excluded_unknown_spend, v_cand.is_zero_row_day
    )
    ON CONFLICT (buyer_account_id, source_report, metric_date) DO UPDATE SET
        revision_id = EXCLUDED.revision_id,
        report_definition_id = EXCLUDED.report_definition_id,
        definition_version = EXCLUDED.definition_version,
        cadence = EXCLUDED.cadence,
        correction_authority_rank = EXCLUDED.correction_authority_rank,
        priority_rank = EXCLUDED.priority_rank,
        delivery_ts = EXCLUDED.delivery_ts,
        revision_seq = EXCLUDED.revision_seq,
        row_count = EXCLUDED.row_count,
        source_metric_evidence = EXCLUDED.source_metric_evidence,
        source_key_digest = EXCLUDED.source_key_digest,
        spend_micros_total = EXCLUDED.spend_micros_total,
        impressions_total = EXCLUDED.impressions_total,
        excluded_unknown_spend = EXCLUDED.excluded_unknown_spend,
        is_zero_row_day = EXCLUDED.is_zero_row_day,
        published_at = NOW();

    IF v_has_curr THEN
        UPDATE ingestion_revision_days
           SET manifest_state = 'superseded'
         WHERE revision_id = v_curr.revision_id AND metric_date = p_metric_date;
    END IF;

    RETURN 'published';
END;
$$;
