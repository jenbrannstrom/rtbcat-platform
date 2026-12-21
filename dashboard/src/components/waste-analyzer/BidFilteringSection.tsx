"use client";

import { Fragment, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  ChevronRight,
  DollarSign,
  ExternalLink,
  Filter,
  Gauge,
  Upload,
} from "lucide-react";
import type { BidFilteringResponse } from "@/lib/api/bid-filtering";
import { useAccount } from "@/contexts/account-context";
import { toBuyerScopedPath } from "@/lib/buyer-routes";
import { asNumber } from "@/lib/utils";
import { formatNumber } from "./FunnelCard";

interface BidFilteringSectionProps {
  data?: BidFilteringResponse;
  days: number;
  seatName?: string;
}

function formatUsd(value: number | null | undefined): string {
  const amount = asNumber(value);
  if (amount <= 0) return "$0.00";
  if (amount >= 1_000_000) return `$${(amount / 1_000_000).toFixed(2)}M`;
  if (amount >= 1_000) return `$${(amount / 1_000).toFixed(1)}K`;
  return `$${amount.toFixed(2)}`;
}

function formatQps(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0.00";
  if (value >= 1_000) return `${(value / 1_000).toFixed(2)}K`;
  if (value >= 10) return value.toFixed(1);
  return value.toFixed(2);
}

/**
 * Pre-auction Bid Filtering analysis section.
 * Displays why Google filtered bids before entering the auction and which creatives drove each reason.
 */
export function BidFilteringSection({
  data,
  days,
  seatName,
}: BidFilteringSectionProps) {
  const { selectedBuyerId } = useAccount();
  const [search, setSearch] = useState("");
  const [expandedReasons, setExpandedReasons] = useState<Record<string, boolean>>({});

  const importHref = toBuyerScopedPath("/import", selectedBuyerId);
  const creativesBaseHref = toBuyerScopedPath("/creatives", selectedBuyerId);

  const reasons = data?.filtering_reasons ?? [];
  const hasData = reasons.length > 0;
  const windowSeconds = Math.max(days, 1) * 86400;

  if (!hasData) {
    return (
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
              <Filter className="h-5 w-5 text-amber-600" />
              Pre-Auction Bid Filtering
            </h3>
            <p className="text-sm text-gray-500 mt-1">
              Identifies bids dropped by Google before entering the auction and the top creatives causing each rejection.
            </p>
          </div>
        </div>

        <div className="p-6 border-2 border-dashed border-gray-200 rounded-lg">
          <div className="flex items-start gap-4">
            <Upload className="h-8 w-8 text-gray-400 shrink-0" />
            <div>
              <h4 className="font-medium text-gray-700 mb-2">
                No bid filtering data for the last {days} days
              </h4>
              <p className="text-sm text-gray-600 mb-4">
                Import the Authorized Buyers Bid Filtering report (<code className="text-xs bg-gray-100 px-1 py-0.5 rounded">rtb_bid_filtering</code>) to see why bids are being filtered before auction.
              </p>
              <div className="p-3 bg-gray-50 rounded-sm border border-gray-200 text-xs">
                <p className="font-semibold text-gray-700 mb-2">Expected Report Columns</p>
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <p className="font-semibold text-gray-500 mb-1">Dimensions</p>
                    <ul className="text-gray-600 space-y-0.5">
                      <li>Day</li>
                      <li>Bid filtering reason</li>
                      <li>Creative ID</li>
                      <li>Country</li>
                    </ul>
                  </div>
                  <div>
                    <p className="font-semibold text-gray-500 mb-1">Metrics</p>
                    <ul className="text-gray-600 space-y-0.5">
                      <li>Bids</li>
                      <li>Bids in auction</li>
                      <li>Opportunity cost</li>
                    </ul>
                  </div>
                </div>
                <p className="mt-2 text-gray-500">
                  Schedule: <strong>Daily</strong>
                </p>
              </div>
              <Link
                href={importHref}
                className="inline-flex items-center gap-1 mt-3 text-blue-600 hover:text-blue-800 font-medium text-sm"
              >
                Go to Import <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const totalFiltered = asNumber(data?.total_bids_filtered);
  const totalOppCost = asNumber(data?.total_opportunity_cost_usd);
  const estFilteredQps = totalFiltered / windowSeconds;
  const topReason = reasons[0];

  const normalizedQuery = search.trim().toLowerCase();
  const filteredReasons = normalizedQuery
    ? reasons.filter(
        (item) =>
          item.reason.toLowerCase().includes(normalizedQuery) ||
          item.top_creatives.some((c) =>
            c.creative_id.toLowerCase().includes(normalizedQuery)
          )
      )
    : reasons;

  const toggleReason = (reason: string) => {
    setExpandedReasons((prev) => ({ ...prev, [reason]: !prev[reason] }));
  };

  return (
    <div className="space-y-6">
      {/* Summary Header Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="flex items-center justify-between text-xs font-medium text-gray-500 uppercase tracking-wide">
            <span>Total Filtered Bids</span>
            <Filter className="h-4 w-4 text-amber-500" />
          </div>
          <div className="mt-2 text-2xl font-bold text-gray-900">
            {formatNumber(totalFiltered)}
          </div>
          <div className="mt-1 text-xs text-gray-500">
            Across {reasons.length} filtering reason{reasons.length === 1 ? "" : "s"} ({days}d)
          </div>
        </div>

        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="flex items-center justify-between text-xs font-medium text-gray-500 uppercase tracking-wide">
            <span>Est. Filtered QPS</span>
            <Gauge className="h-4 w-4 text-red-500" />
          </div>
          <div className="mt-2 text-2xl font-bold text-gray-900">
            {formatQps(estFilteredQps)} <span className="text-sm font-normal text-gray-500">QPS</span>
          </div>
          <div className="mt-1 text-xs text-gray-500">
            Avg over {days}d window
          </div>
        </div>

        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="flex items-center justify-between text-xs font-medium text-gray-500 uppercase tracking-wide">
            <span>Opportunity Cost</span>
            <DollarSign className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="mt-2 text-2xl font-bold text-gray-900">
            {formatUsd(totalOppCost)}
          </div>
          <div className="mt-1 text-xs text-gray-500">
            Estimated spend lost to filtering
          </div>
        </div>

        <div className="bg-white rounded-xl border border-gray-200 p-4">
          <div className="flex items-center justify-between text-xs font-medium text-gray-500 uppercase tracking-wide">
            <span>Top Filtering Reason</span>
            <AlertTriangle className="h-4 w-4 text-amber-600" />
          </div>
          <div
            className="mt-2 text-sm font-semibold text-gray-900 line-clamp-2"
            title={topReason?.reason}
          >
            {topReason?.reason || "—"}
          </div>
          <div className="mt-1 text-xs text-amber-700 font-medium">
            {topReason ? `${asNumber(topReason.pct_of_filtered).toFixed(1)}% of filtered bids` : ""}
          </div>
        </div>
      </div>

      {/* Ranked Table */}
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
          <div>
            <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
              <Filter className="h-5 w-5 text-amber-600" />
              Bid Filtering Reasons
              {seatName && (
                <span className="text-xs font-normal bg-blue-100 text-blue-700 px-2 py-0.5 rounded-sm">
                  {seatName}
                </span>
              )}
            </h3>
            <p className="text-sm text-gray-500 mt-1">
              Click any reason to inspect the top offending creatives.
            </p>
          </div>
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by reason or creative ID…"
            className="border border-gray-300 rounded-md px-3 py-1.5 text-sm w-full sm:w-64 focus:outline-none focus:ring-2 focus:ring-blue-500"
          />
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-gray-500 bg-gray-50 border-y border-gray-200">
              <tr>
                <th className="py-2.5 px-3 w-8" aria-label="Expand" />
                <th className="py-2.5 px-3">Reason</th>
                <th className="py-2.5 px-3 text-right">Bids Filtered</th>
                <th className="py-2.5 px-3 text-right">% of Filtered</th>
                <th className="py-2.5 px-3 text-right">Est. QPS</th>
                <th className="py-2.5 px-3 text-right">Countries</th>
                <th className="py-2.5 px-3 text-right">Opportunity Cost</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {filteredReasons.map((item) => {
                const isExpanded = !!expandedReasons[item.reason];
                const reasonQps = asNumber(item.bids_filtered) / windowSeconds;
                const pct = asNumber(item.pct_of_filtered);
                const hasCreatives = item.top_creatives && item.top_creatives.length > 0;

                return (
                  <Fragment key={item.reason}>
                    <tr
                      onClick={() => toggleReason(item.reason)}
                      className="hover:bg-gray-50 cursor-pointer transition-colors"
                    >
                      <td className="py-3 px-3 text-gray-400">
                        {isExpanded ? (
                          <ChevronDown className="h-4 w-4" />
                        ) : (
                          <ChevronRight className="h-4 w-4" />
                        )}
                      </td>
                      <td className="py-3 px-3 font-medium text-gray-900">
                        <div>{item.reason}</div>
                        {hasCreatives && (
                          <div className="text-xs text-gray-400 mt-0.5">
                            {item.top_creatives.length} top creative{item.top_creatives.length === 1 ? "" : "s"}
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-3 text-right font-mono text-gray-900">
                        {formatNumber(asNumber(item.bids_filtered))}
                      </td>
                      <td className="py-3 px-3 text-right">
                        <div className="inline-flex items-center gap-2 justify-end">
                          <div className="w-16 h-1.5 bg-gray-100 rounded-full overflow-hidden">
                            <div
                              className="h-full bg-amber-500 rounded-full"
                              style={{ width: `${Math.min(Math.max(pct, 0), 100)}%` }}
                            />
                          </div>
                          <span className="font-mono text-gray-700 w-12 text-right">
                            {pct.toFixed(1)}%
                          </span>
                        </div>
                      </td>
                      <td className="py-3 px-3 text-right font-mono text-gray-700">
                        {formatQps(reasonQps)}
                      </td>
                      <td className="py-3 px-3 text-right font-mono text-gray-700">
                        {asNumber(item.countries_affected)}
                      </td>
                      <td className="py-3 px-3 text-right font-mono text-gray-900">
                        {formatUsd(item.opportunity_cost_usd)}
                      </td>
                    </tr>

                    {isExpanded && (
                      <tr className="bg-amber-50/40">
                        <td colSpan={7} className="px-6 py-4">
                          <div className="text-xs font-semibold text-gray-600 uppercase tracking-wide mb-2">
                            Top Offending Creatives — {item.reason}
                          </div>
                          {hasCreatives ? (
                            <table className="w-full text-xs bg-white rounded-md border border-gray-200 overflow-hidden">
                              <thead className="bg-gray-50 text-gray-500 border-b border-gray-200">
                                <tr>
                                  <th className="py-2 px-3 text-left">Creative ID</th>
                                  <th className="py-2 px-3 text-right">Bids Filtered</th>
                                  <th className="py-2 px-3 text-right">Share of Reason</th>
                                  <th className="py-2 px-3 text-right">Opportunity Cost</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-gray-100">
                                {item.top_creatives.map((creative) => {
                                  const shareOfReason =
                                    asNumber(item.bids_filtered) > 0
                                      ? (asNumber(creative.bids_filtered) /
                                          asNumber(item.bids_filtered)) *
                                        100
                                      : 0;
                                  const creativeHref = `${creativesBaseHref}?search=${encodeURIComponent(
                                    creative.creative_id
                                  )}`;

                                  return (
                                    <tr key={creative.creative_id} className="hover:bg-gray-50">
                                      <td className="py-2 px-3 font-mono">
                                        <Link
                                          href={creativeHref}
                                          onClick={(e) => e.stopPropagation()}
                                          className="inline-flex items-center gap-1 text-blue-600 hover:text-blue-800 hover:underline"
                                        >
                                          {creative.creative_id}
                                          <ExternalLink className="h-3 w-3" />
                                        </Link>
                                      </td>
                                      <td className="py-2 px-3 text-right font-mono text-gray-900">
                                        {formatNumber(asNumber(creative.bids_filtered))}
                                      </td>
                                      <td className="py-2 px-3 text-right font-mono text-gray-600">
                                        {shareOfReason.toFixed(1)}%
                                      </td>
                                      <td className="py-2 px-3 text-right font-mono text-gray-900">
                                        {formatUsd(creative.opportunity_cost_usd)}
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          ) : (
                            <p className="text-xs text-gray-500">
                              No creative-level breakdown recorded for this filtering reason in the selected window.
                            </p>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}

              {filteredReasons.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-6 text-center text-sm text-gray-500">
                    No filtering reasons match &ldquo;{search}&rdquo;.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
