/**
 * Bid Filtering Analytics API module.
 * Surfaces pre-auction Google bid filtering reasons and top offending creatives.
 */

import { fetchApi } from "./core";

export interface BidFilteringTopCreative {
  creative_id: string;
  bids_filtered: number;
  opportunity_cost_usd: number;
}

export interface BidFilteringReason {
  reason: string;
  bids_filtered: number;
  pct_of_filtered: number;
  bids_in_auction: number;
  countries_affected: number;
  opportunity_cost_usd: number;
  top_creatives: BidFilteringTopCreative[];
}

export interface BidFilteringResponse {
  period_days: number;
  buyer_id?: string | null;
  bidder_id?: string | null;
  total_bids_filtered: number;
  total_opportunity_cost_usd: number;
  filtering_reasons: BidFilteringReason[];
  count: number;
}

export interface BidFilteringQuery {
  days?: number;
  buyer_id?: string;
  bidder_id?: string;
}

export async function getBidFilteringAnalysis(
  query: BidFilteringQuery = {}
): Promise<BidFilteringResponse> {
  const params = new URLSearchParams();
  if (typeof query.days === "number") params.set("days", String(query.days));
  if (query.buyer_id) params.set("buyer_id", query.buyer_id);
  if (query.bidder_id) params.set("bidder_id", query.bidder_id);
  const qs = params.toString();
  return fetchApi<BidFilteringResponse>(
    `/analytics/bid-filtering${qs ? `?${qs}` : ""}`
  );
}
