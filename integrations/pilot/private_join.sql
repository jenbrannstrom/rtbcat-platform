CREATE TEMP TABLE delivery_export (
    report jsonb NOT NULL CHECK (report->>'grain' IN ('app','app_country','app_size','app_creative','web','placement')
        AND report->>'next_offset' IS NULL AND report->>'buyer_id' IS NOT NULL)
);

CREATE TEMP TABLE local_goals (
    buyer_id text, grain text, metric_date date, billing_id text, property_id text,
    creative_id text DEFAULT '', publisher_id text DEFAULT '', placement_id text DEFAULT '',
    country text DEFAULT '', ad_format text DEFAULT '', creative_size text DEFAULT '',
    inventory_type text, qualified bigint NOT NULL CHECK (qualified>=0), mature boolean NOT NULL,
    PRIMARY KEY (buyer_id,grain,metric_date,billing_id,property_id,creative_id,publisher_id,
                 placement_id,country,ad_format,creative_size,inventory_type)
);

CREATE TEMP VIEW local_delivery_review AS
WITH currencies AS (
    -- Missing delivery still belongs to the same currency group in aggregate checks.
    SELECT report->>'buyer_id' AS buyer_id,report->>'grain' AS grain,
           CASE WHEN count(DISTINCT report->>'currency')=1 THEN min(report->>'currency') END AS buyer_currency
    FROM delivery_export GROUP BY 1,2
), expanded AS (
    SELECT report->>'buyer_id' AS buyer_id,report->>'currency' AS currency,report->>'grain' AS grain,
           (r->>'metric_date')::date metric_date,r->>'billing_id' billing_id,
           r->>'property_id' property_id,r->>'inventory_type' inventory_type,
           coalesce(r->>'creative_id','') creative_id,coalesce(r->>'publisher_id','') publisher_id,
           coalesce(r->>'placement_id','') placement_id,coalesce(r->>'country','') country,
           coalesce(r->>'ad_format','') ad_format,coalesce(r->>'creative_size','') creative_size,
           (r->>'spend_micros')::numeric / 1000000 AS cost
    FROM delivery_export CROSS JOIN LATERAL jsonb_array_elements(report->'rows') r
), delivery AS (
    SELECT *,count(*) OVER (PARTITION BY buyer_id,grain,metric_date,billing_id,property_id,
        creative_id,publisher_id,placement_id,country,ad_format,creative_size,inventory_type) copies
    FROM expanded
)
SELECT buyer_id,coalesce(currency,buyer_currency) currency,grain,metric_date,billing_id,property_id,creative_id,publisher_id,
       placement_id,country,ad_format,creative_size,inventory_type,
       CASE WHEN copies=1 THEN cost END cost, CASE WHEN copies=1 AND mature THEN qualified END qualified,
       CASE WHEN copies=1 AND mature THEN cost / nullif(qualified,0) END cpa,
       CASE WHEN copies IS NULL THEN 'missing_delivery' WHEN copies<>1 THEN 'duplicate_delivery' WHEN cost IS NULL THEN 'missing_cost'
            WHEN mature IS NULL THEN 'unmatched' WHEN NOT mature THEN 'immature'
            WHEN qualified=0 THEN 'zero_events' ELSE 'ready' END status
FROM delivery FULL JOIN local_goals USING (buyer_id,grain,metric_date,billing_id,property_id,creative_id,
      publisher_id,placement_id,country,ad_format,creative_size,inventory_type)
LEFT JOIN currencies USING (buyer_id,grain);
