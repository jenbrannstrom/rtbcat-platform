import { fetchApi } from "./core";


export interface ConversionHealthIngestion {
  total_events: number;
  max_event_ts: string | null;
  last_ingested_at: string | null;
  lag_hours: number | null;
}


export interface ConversionHealthAggregation {
  total_rows: number;
  max_agg_date: string | null;
  last_aggregated_at: string | null;
  lag_days: number | null;
}


export interface ConversionHealthResponse {
  state: string;
  buyer_id: string | null;
  ingestion: ConversionHealthIngestion;
  aggregation: ConversionHealthAggregation;
  checked_at: string;
}

export interface ConversionReadinessResponse {
  state: string;
  buyer_id: string | null;
  window_days: number;
  freshness_threshold_hours: number;
  accepted_total: number;
  rejected_total: number;
  active_sources: number;
  ingestion_lag_hours: number | null;
  ingestion_fresh: boolean;
  reasons: string[];
  checked_at: string;
}

export interface ConversionWebhookSecuritySourceStatus {
  source_type: string;
  secret_enabled: boolean;
  secret_values_configured: number;
  using_shared_secret: boolean;
  hmac_enabled: boolean;
  hmac_values_configured: number;
  using_shared_hmac: boolean;
}

export interface ConversionWebhookSecurityStatusResponse {
  shared_secret_enabled: boolean;
  shared_secret_values_configured: number;
  shared_hmac_enabled: boolean;
  shared_hmac_values_configured: number;
  sources: ConversionWebhookSecuritySourceStatus[];
  freshness_enforced: boolean;
  max_skew_seconds: number;
  rate_limit_enabled: boolean;
  rate_limit_per_window: number;
  rate_limit_window_seconds: number;
  checked_at: string;
}


export interface ConversionIngestionStatsRow {
  metric_date: string | null;
  source_type: string;
  accepted_count: number;
  rejected_count: number;
}


export interface ConversionIngestionStatsResponse {
  days: number;
  source_type: string | null;
  buyer_id: string | null;
  accepted_total: number;
  rejected_total: number;
  rows: ConversionIngestionStatsRow[];
}

export interface ConversionAttributionModeSummary {
  mode: string;
  matched: number;
  unmatched: number;
  blocked: number;
  total: number;
  match_rate_pct: number;
  avg_confidence: number;
  high_confidence_count: number;
}

export interface ConversionAttributionSummaryResponse {
  buyer_id: string;
  source_type: string;
  start_date: string;
  end_date: string;
  total_events: number;
  modes: ConversionAttributionModeSummary[];
  checked_at: string;
}


export async function getConversionHealth(params?: {
  buyer_id?: string;
}): Promise<ConversionHealthResponse> {
  const searchParams = new URLSearchParams();
  if (params?.buyer_id) searchParams.set("buyer_id", params.buyer_id);
  const query = searchParams.toString();
  return fetchApi<ConversionHealthResponse>(`/conversions/health${query ? `?${query}` : ""}`);
}

export async function getConversionReadiness(params?: {
  buyer_id?: string;
  days?: number;
  freshness_hours?: number;
}): Promise<ConversionReadinessResponse> {
  const searchParams = new URLSearchParams();
  if (params?.buyer_id) searchParams.set("buyer_id", params.buyer_id);
  if (typeof params?.days === "number") searchParams.set("days", String(params.days));
  if (typeof params?.freshness_hours === "number") {
    searchParams.set("freshness_hours", String(params.freshness_hours));
  }
  const query = searchParams.toString();
  return fetchApi<ConversionReadinessResponse>(
    `/conversions/readiness${query ? `?${query}` : ""}`,
  );
}


export async function getConversionIngestionStats(params?: {
  buyer_id?: string;
  source_type?: string;
  days?: number;
}): Promise<ConversionIngestionStatsResponse> {
  const searchParams = new URLSearchParams();
  if (params?.buyer_id) searchParams.set("buyer_id", params.buyer_id);
  if (params?.source_type) searchParams.set("source_type", params.source_type);
  if (typeof params?.days === "number") searchParams.set("days", String(params.days));
  const query = searchParams.toString();
  return fetchApi<ConversionIngestionStatsResponse>(
    `/conversions/ingestion/stats${query ? `?${query}` : ""}`,
  );
}

export async function getConversionWebhookSecurityStatus(): Promise<ConversionWebhookSecurityStatusResponse> {
  return fetchApi<ConversionWebhookSecurityStatusResponse>("/conversions/security/status");
}

export async function getConversionAttributionSummary(params?: {
  buyer_id?: string;
  source_type?: string;
  days?: number;
}): Promise<ConversionAttributionSummaryResponse> {
  const searchParams = new URLSearchParams();
  if (params?.buyer_id) searchParams.set("buyer_id", params.buyer_id);
  if (params?.source_type) searchParams.set("source_type", params.source_type);
  if (typeof params?.days === "number") searchParams.set("days", String(params.days));
  const query = searchParams.toString();
  return fetchApi<ConversionAttributionSummaryResponse>(
    `/conversions/attribution/summary${query ? `?${query}` : ""}`,
  );
}

interface EventSource {
  source_type: string;
  attempts: number | null;
  accepted: number | null;
  rejected: number | null;
  duplicates: number | null;
  failures: number | null;
  exact_matches: number | null;
  fallback_matches: number | null;
  event_types: { event_type: string; events: number; valued: number }[] | null;
}

export interface BuyerCoverage {
  buyer_id: string;
  start_date: string;
  end_date: string;
  currency: string | null;
  spend: {
    days_reported: number;
    app_days: number;
    reliable_allocation: boolean;
    canonical_spend_micros: number | null;
    mismatched_dates: string[];
  };
  traffic: { imp_per_million: number | null; spend_per_million: number | null };
  tracking: {
    display_name: string;
    last_stored_event: string | null;
    events: number;
    status: string;
    goals: number;
    sources: EventSource[];
  };
  missing_data: string[];
}

export interface BuyerPlan extends BuyerCoverage {
  draft: { subject: string; body: string };
  campaigns: {
    campaign_id: string;
    name: string;
    event_type: string | null;
    qualified: number | null;
    target_cpa: string | null;
    observed_cpa: number | null;
    min_daily_conversions: number | null;
    daily_floor_met: boolean | null;
    roas: number | null;
  }[];
}

export interface SegmentReport {
  matches: number;
  placements: {
    segment: string;
    label: string | null;
    avg_qps: number;
    spend_micros: number | null;
    request_share_pct: number | null;
    impression_share_pct: number | null;
    imp_per_million: number | null;
    spend_per_million: number | null;
    observed_qualified?: number | null;
    days_observed: number;
  }[];
}

export interface TrafficScenario {
  simulation: {
    moved_qps: number;
    freed_qps: number;
    impressions_at_risk: number;
    net_impressions: number;
    spend_at_risk_micros: number | null;
    net_spend_micros: number | null;
    proxy_floors_met: boolean | null;
    projected_floors_met?: boolean | null;
    max_reduction_qps_at_both_floors: number | null;
    max_qps_with_modeled_campaign_floors?: number | null;
    campaign_scenarios?: {
      campaign_id: string;
      net_qualified_events: number;
      projected_minimum: number;
      min_daily_conversions: number;
      projected_floor_met: boolean | null;
    }[];
    assumptions: string;
  };
}

export function buyerAnalysis<T>(operation: string, buyerId: string, filters: Record<string, string | number> = {}) {
  return fetchApi<T>(`/conversions/optimization/${operation}`, {
    method: "POST",
    body: JSON.stringify({ ...filters, buyer_id: buyerId }),
  });
}
