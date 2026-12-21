"use client";

import { useState } from "react";
import { BlockInConfig } from "./BlockInConfig";
import Link from "next/link";
import { Globe, Upload, ArrowRight, ArrowUp, ArrowDown, ChevronsUpDown } from "lucide-react";
import type { GeoPerformance } from "@/lib/api";
import { useAccount } from "@/contexts/account-context";
import { useTranslation } from "@/contexts/i18n-context";
import { toBuyerScopedPath } from "@/lib/buyer-routes";
import { cn, asNumber } from "@/lib/utils";
import { formatNumber } from "./FunnelCard";

interface GeoAnalysisSectionProps {
  geos: GeoPerformance[];
  seatName?: string;
  days?: number;
}

function getGeoWastedQps(geo: GeoPerformance, days: number): number {
  const precomputed = (geo as { wasted_qps?: unknown }).wasted_qps;
  if (precomputed !== undefined && precomputed !== null && Number.isFinite(Number(precomputed))) {
    return Math.max(0, Number(precomputed));
  }
  const reached = asNumber(geo.reached_queries);
  const impressions = asNumber(geo.impressions);
  return Math.max(0, reached - impressions) / (Math.max(days, 1) * 86400);
}

/**
 * Geographic Analysis Section - Using RTB Funnel Geo Data.
 * Shows win rates by country and identifies optimization opportunities.
 */
export function GeoAnalysisSection({ geos, seatName, days = 7 }: GeoAnalysisSectionProps) {
  const { selectedBuyerId } = useAccount();
  const { t } = useTranslation();
  const importHref = toBuyerScopedPath("/import", selectedBuyerId);
  type SortColumn = "country" | "reached" | "wasted_qps" | "bids" | "wins" | "win_rate";
  type SortDirection = "asc" | "desc";
  const [sortColumn, setSortColumn] = useState<SortColumn>("wasted_qps");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");

  const hasGeoData = geos && geos.length > 0;

  if (!hasGeoData) {
    return (
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
              <Globe className="h-5 w-5 text-green-600" />
              {t.wasteAnalysis.geographicPerformance}
            </h3>
            <p className="text-sm text-gray-500 mt-1">
              {t.wasteAnalysis.geographicPerformanceSubtitle}
            </p>
          </div>
        </div>
        <div className="p-6 border-2 border-dashed border-gray-200 rounded-lg">
          <div className="flex items-start gap-4">
            <Upload className="h-8 w-8 text-gray-400 shrink-0" />
            <div>
              <h4 className="font-medium text-gray-700 mb-2">{t.wasteAnalysis.geographicDataNotAvailable}</h4>
              <p className="text-sm text-gray-600 mb-4">
                {t.wasteAnalysis.importCreativeBiddingGeoReportPrompt}
              </p>
              <div className="p-3 bg-gray-50 rounded-sm border border-gray-200 text-xs">
                <p className="font-semibold text-gray-700 mb-2">{t.wasteAnalysis.creativeBidsReportName}</p>
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <p className="font-semibold text-gray-500 mb-1">{t.wasteAnalysis.dimensions}</p>
                    <ul className="text-gray-600">
                      <li>{t.wasteAnalysis.dimensionDayIndex}</li>
                      <li>{t.wasteAnalysis.dimensionCreativeIdIndex}</li>
                      <li>{t.wasteAnalysis.dimensionCountryIndex}</li>
                    </ul>
                  </div>
                  <div>
                    <p className="font-semibold text-gray-500 mb-1">{t.wasteAnalysis.metrics}</p>
                    <ul className="text-gray-600">
                      <li>{t.wasteAnalysis.metricBids}</li>
                      <li>{t.wasteAnalysis.metricBidsInAuction}</li>
                      <li>{t.wasteAnalysis.metricReachedQueries}</li>
                    </ul>
                  </div>
                </div>
                <p className="mt-2 text-gray-500">{t.wasteAnalysis.schedule} <strong>{t.wasteAnalysis.daily}</strong></p>
              </div>
              <Link href={importHref} className="inline-flex items-center gap-1 mt-3 text-blue-600 hover:text-blue-800 font-medium text-sm">
                {t.wasteAnalysis.goToImport} <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const handleSort = (column: SortColumn) => {
    if (sortColumn === column) {
      setSortDirection((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortColumn(column);
      setSortDirection("desc");
    }
  };

  const getSortIcon = (column: SortColumn) => {
    if (sortColumn !== column) return <ChevronsUpDown className="h-3 w-3 text-gray-400" />;
    return sortDirection === "asc" ? (
      <ArrowUp className="h-3 w-3 text-gray-600" />
    ) : (
      <ArrowDown className="h-3 w-3 text-gray-600" />
    );
  };

  const sortedGeos = [...geos].sort((a, b) => {
    const aWins = asNumber(a.auctions_won ?? a.impressions);
    const bWins = asNumber(b.auctions_won ?? b.impressions);
    let aVal: number | string;
    let bVal: number | string;

    switch (sortColumn) {
      case "country":
        aVal = a.country || "";
        bVal = b.country || "";
        break;
      case "reached":
        aVal = asNumber(a.reached_queries);
        bVal = asNumber(b.reached_queries);
        break;
      case "wasted_qps":
        aVal = getGeoWastedQps(a, days);
        bVal = getGeoWastedQps(b, days);
        break;
      case "bids":
        aVal = asNumber(a.bids);
        bVal = asNumber(b.bids);
        break;
      case "win_rate":
        aVal = asNumber(a.auction_win_rate_pct);
        bVal = asNumber(b.auction_win_rate_pct);
        break;
      case "wins":
      default:
        aVal = aWins;
        bVal = bWins;
        break;
    }

    if (aVal < bVal) return sortDirection === "asc" ? -1 : 1;
    if (aVal > bVal) return sortDirection === "asc" ? 1 : -1;
    return 0;
  });

  const displayGeos = sortedGeos;
  const totalReached = geos.reduce((sum, g) => sum + asNumber(g.reached_queries), 0);
  const totalWins = geos.reduce((sum, g) => sum + asNumber(g.auctions_won), 0);
  const auctions = geos.reduce((sum, g) => sum + asNumber(g.bids_in_auction), 0);
  const overallWinRate = auctions > 0 && geos.every(g => g.bids_in_auction != null)
    ? Math.min(100, totalWins / auctions * 100).toFixed(1) + "%" : "—";

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-6">
      <div className="flex items-center justify-between mb-4">
        <div>
          <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
            <Globe className="h-5 w-5 text-green-600" />
            {t.wasteAnalysis.geographicPerformanceOverallFor.replace(
              "{seatName}",
              seatName || t.wasteAnalysis.seat
            )}
          </h3>
          <p className="text-sm text-gray-500 mt-1">
            {t.wasteAnalysis.geographicPerformanceTableSubtitle}
          </p>
        </div>
        <div className="flex items-center gap-3 text-sm text-gray-600">
          <div className="px-3 py-1 bg-gray-50 rounded-sm border">
            {t.wasteAnalysis.reached} <span className="ml-1 font-semibold text-gray-900">{formatNumber(totalReached)}</span>
          </div>
          <div className="px-3 py-1 bg-gray-50 rounded-sm border">
            {t.wasteAnalysis.wins} <span className="ml-1 font-semibold text-gray-900">{formatNumber(totalWins)}</span>
          </div>
          <div className="px-3 py-1 bg-gray-50 rounded-sm border">
            Auction win <span className="ml-1 font-semibold text-gray-900">{overallWinRate}</span>
          </div>
        </div>
      </div>

      {/* Geo Table with RTB metrics */}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-gray-200">
              <th className="text-left py-2 font-medium text-gray-600">
                <button onClick={() => handleSort("country")} className="inline-flex items-center gap-1 hover:text-gray-900">
                  {t.wasteAnalysis.country} {getSortIcon("country")}
                </button>
              </th>
              <th className="text-right py-2 font-medium text-gray-600">
                <button onClick={() => handleSort("reached")} className="inline-flex items-center gap-1 hover:text-gray-900">
                  {t.wasteAnalysis.reached} {getSortIcon("reached")}
                </button>
              </th>
              <th className="text-right py-2 font-medium text-gray-600">
                <button onClick={() => handleSort("wasted_qps")} className="inline-flex items-center gap-1 hover:text-gray-900">
                  {t.wasteAnalysis.wastedQps} {getSortIcon("wasted_qps")}
                </button>
              </th>
              <th className="text-right py-2 font-medium text-gray-600">
                <button onClick={() => handleSort("bids")} className="inline-flex items-center gap-1 hover:text-gray-900">
                  {t.wasteAnalysis.bids} {getSortIcon("bids")}
                </button>
              </th>
              <th className="text-right py-2 font-medium text-gray-600">
                <button onClick={() => handleSort("wins")} className="inline-flex items-center gap-1 hover:text-gray-900">
                  {t.wasteAnalysis.wins} {getSortIcon("wins")}
                </button>
              </th>
              <th className="text-right py-2 font-medium text-gray-600">
                <button onClick={() => handleSort("win_rate")} className="inline-flex items-center gap-1 hover:text-gray-900">
                  Auction win {getSortIcon("win_rate")}
                </button>
              </th>
              <th className="text-right">QPS waste</th>
              <th className="text-right">Action</th>
            </tr>
          </thead>
          <tbody>
            {displayGeos.map((geo) => {
              const wins = asNumber(geo.auctions_won ?? geo.impressions);
              const wastedQps = getGeoWastedQps(geo, days);
              const safeWinRate = Math.min(100, Math.max(0, asNumber(geo.auction_win_rate_pct)));
              return (
              <tr key={geo.country} className="border-b border-gray-100 last:border-0">
                <td className="py-2">
                  <span className="font-medium text-gray-900">
                    {geo.country}
                  </span>
                </td>
                <td className="py-2 text-right text-blue-600">{formatNumber(asNumber(geo.reached_queries))}</td>
                <td className={cn("py-2 text-right tabular-nums", wastedQps > 0 ? "text-red-700 font-medium" : "text-gray-500")}>
                  {wastedQps.toFixed(3)}
                </td>
                <td className="py-2 text-right text-gray-900">{formatNumber(asNumber(geo.bids))}</td>
                <td className="py-2 text-right text-green-600">{formatNumber(wins)}</td>
                <td className={cn(
                  "py-2 text-right font-medium",
                  safeWinRate < 30 ? "text-red-600" : safeWinRate >= 60 ? "text-green-600" : "text-gray-900"
                )}>
                  {geo.auction_win_rate_pct == null ? "—" : safeWinRate.toFixed(1) + "%"}
                </td>
                <td className="text-right">{geo.qps_waste_pct == null || !asNumber(geo.reached_queries)
                  ? "—" : asNumber(geo.qps_waste_pct).toFixed(2) + "%"}</td>
                <td className="text-right"><BlockInConfig kind="geo" value={geo.country_code || geo.country} /></td>
              </tr>
            )})}
          </tbody>
        </table>
      </div>
    </div>
  );
}
