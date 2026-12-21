import { fetchApi } from "./core";

export interface PretargetingSnapshot {
  id: number;
  billing_id: string;
  snapshot_name: string | null;
  snapshot_type: string;
  state: string | null;
  included_formats: string | null;
  included_platforms: string | null;
  included_sizes: string | null;
  included_geos: string | null;
  excluded_geos: string | null;
  total_reached_queries?: number;
  avg_qps?: number | null;
  waste_rate_pct?: number | null;
  total_impressions: number;
  total_clicks: number;
  total_spend_usd: number;
  days_tracked: number;
  avg_daily_impressions: number | null;
  avg_daily_spend_usd: number | null;
  ctr_pct: number | null;
  cpm_usd: number | null;
  created_at: string;
  notes: string | null;
}

export interface SnapshotComparison {
  id: number;
  billing_id: string;
  comparison_name: string;
  before_snapshot_id: number;
  after_snapshot_id: number | null;
  before_start_date: string;
  before_end_date: string;
  after_start_date: string | null;
  after_end_date: string | null;
  reached_queries_delta: number | null;
  reached_queries_delta_pct: number | null;
  avg_qps_delta: number | null;
  waste_rate_delta_pct: number | null;
  impressions_delta: number | null;
  impressions_delta_pct: number | null;
  spend_delta_usd: number | null;
  spend_delta_pct: number | null;
  ctr_delta_pct: number | null;
  cpm_delta_pct: number | null;
  status: string;
  conclusion: string | null;
  created_at: string;
  completed_at: string | null;
  buyer_account_id?: string | null;
  auto_created?: boolean;
  changes_summary?: string | null;
}

export interface ComparisonSummary {
  buyer_id: string | null;
  days: number;
  completed_count: number;
  in_progress_count: number;
  total_qps_reclaimed: number;
  wasted_qps_reclaimed: number;
  net_qps_delta: number;
  total_reached_queries_delta: number;
  avg_waste_rate_delta_pct: number | null;
  recent_completed: SnapshotComparison[];
}

export interface AutoCompleteComparisonsResult {
  checked: number;
  completed: number;
  skipped: number;
}

export async function createSnapshot(params: {
  billing_id: string;
  snapshot_name?: string;
  notes?: string;
}): Promise<PretargetingSnapshot> {
  return fetchApi<PretargetingSnapshot>("/settings/pretargeting/snapshot", {
    method: "POST",
    body: JSON.stringify(params),
  });
}

export async function getSnapshots(params?: {
  billing_id?: string;
  limit?: number;
}): Promise<PretargetingSnapshot[]> {
  const searchParams = new URLSearchParams();
  if (params?.billing_id) searchParams.set("billing_id", params.billing_id);
  if (params?.limit) searchParams.set("limit", String(params.limit));

  const query = searchParams.toString();
  return fetchApi<PretargetingSnapshot[]>(
    `/settings/pretargeting/snapshots${query ? `?${query}` : ""}`
  );
}

export async function rollbackSnapshot(params: {
  billing_id: string;
  snapshot_id: number;
  dry_run?: boolean;
  reason?: string;
  proposal_id?: string;
}): Promise<{
  status: string;
  dry_run: boolean;
  snapshot_id: number;
  changes_made: string[];
  message: string;
  history_id?: number | null;
}> {
  return fetchApi(`/settings/pretargeting/${encodeURIComponent(params.billing_id)}/rollback`, {
    method: "POST",
    body: JSON.stringify({
      snapshot_id: params.snapshot_id,
      dry_run: params.dry_run ?? true,
      reason: params.reason,
      proposal_id: params.proposal_id,
    }),
  });
}

export async function createComparison(params: {
  billing_id: string;
  comparison_name: string;
  before_snapshot_id: number;
  before_start_date?: string;
  before_end_date?: string;
}): Promise<SnapshotComparison> {
  return fetchApi<SnapshotComparison>("/settings/pretargeting/comparison", {
    method: "POST",
    body: JSON.stringify(params),
  });
}

export async function getComparisons(params?: {
  billing_id?: string;
  status?: string;
  limit?: number;
}): Promise<SnapshotComparison[]> {
  const searchParams = new URLSearchParams();
  if (params?.billing_id) searchParams.set("billing_id", params.billing_id);
  if (params?.status) searchParams.set("status", params.status);
  if (params?.limit) searchParams.set("limit", String(params.limit));

  const query = searchParams.toString();
  return fetchApi<SnapshotComparison[]>(
    `/settings/pretargeting/comparisons${query ? `?${query}` : ""}`
  );
}

export function completeComparison(id: number) {
  return fetchApi<SnapshotComparison>(`/settings/pretargeting/comparisons/${id}/complete`, { method: "POST" });
}

export async function getComparisonSummary(params?: {
  buyer_id?: string | null;
  days?: number;
}): Promise<ComparisonSummary> {
  const searchParams = new URLSearchParams();
  if (params?.buyer_id) searchParams.set("buyer_id", params.buyer_id);
  if (params?.days) searchParams.set("days", String(params.days));

  const query = searchParams.toString();
  return fetchApi<ComparisonSummary>(
    `/settings/pretargeting/comparisons/summary${query ? `?${query}` : ""}`
  );
}

export async function autoCompleteComparisons(params?: {
  min_age_days?: number;
}): Promise<AutoCompleteComparisonsResult> {
  const searchParams = new URLSearchParams();
  if (params?.min_age_days) searchParams.set("min_age_days", String(params.min_age_days));

  const query = searchParams.toString();
  return fetchApi<AutoCompleteComparisonsResult>(
    `/settings/pretargeting/comparisons/auto-complete${query ? `?${query}` : ""}`,
    { method: "POST" }
  );
}
