"use client";

import { useState } from "react";
import { BlockInConfig } from "./BlockInConfig";
import Link from "next/link";
import { BarChart3, Upload, ArrowRight } from "lucide-react";
import type { PublisherPerformance } from "@/lib/api";
import { useAccount } from "@/contexts/account-context";
import { useTranslation } from "@/contexts/i18n-context";
import { toBuyerScopedPath } from "@/lib/buyer-routes";
import { asNumber } from "@/lib/utils";
import { formatNumber } from "./FunnelCard";

interface PublisherPerformanceSectionProps {
  publishers: PublisherPerformance[];
  seatName?: string;
  days?: number;
}

function getPublisherWastedQps(pub: PublisherPerformance, days: number): number {
  const precomputed = (pub as { wasted_qps?: unknown }).wasted_qps;
  if (precomputed !== undefined && precomputed !== null && Number.isFinite(Number(precomputed))) {
    return Math.max(0, Number(precomputed));
  }
  const reached = asNumber(pub.reached_queries);
  const impressions = asNumber(pub.impressions);
  return Math.max(0, reached - impressions) / (Math.max(days, 1) * 86400);
}

function formatSpendUsd(value: number | null | undefined): string {
  const amount = asNumber(value);
  if (amount <= 0) return "$0";
  if (amount >= 1_000_000) return `$${(amount / 1_000_000).toFixed(1)}M`;
  if (amount >= 1_000) return `$${(amount / 1_000).toFixed(1)}K`;
  if (amount >= 100) return `$${amount.toFixed(0)}`;
  return `$${amount.toFixed(2)}`;
}

/**
 * Publisher Performance Section.
 * Shows publisher win rates categorized by performance tier.
 */
export function PublisherPerformanceSection({ publishers, seatName, days = 7 }: PublisherPerformanceSectionProps) {
  const { selectedBuyerId } = useAccount();
  const { t } = useTranslation();
  const importHref = toBuyerScopedPath("/import", selectedBuyerId);
  const [search, setSearch] = useState("");
  const hasPublisherData = publishers && publishers.length > 0;
  const hasSpendData = publishers.some((pub) => pub.spend_usd !== undefined && pub.spend_usd !== null);

  if (!hasPublisherData) {
    return (
      <div className="bg-white rounded-xl border border-gray-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
              <BarChart3 className="h-5 w-5 text-blue-600" />
              {t.wasteAnalysis.publisherPerformance}
            </h3>
            <p className="text-sm text-gray-500 mt-1">
              {t.wasteAnalysis.publisherPerformanceSubtitle}
            </p>
          </div>
        </div>

        <div className="p-6 border-2 border-dashed border-gray-200 rounded-lg">
          <div className="flex items-start gap-4">
            <Upload className="h-8 w-8 text-gray-400 shrink-0" />
            <div>
              <h4 className="font-medium text-gray-700 mb-2">{t.wasteAnalysis.publisherDataNotAvailable}</h4>
              <p className="text-sm text-gray-600 mb-4">
                {t.wasteAnalysis.importPublisherPerformanceReportPrompt}
              </p>
              <div className="p-3 bg-gray-50 rounded-sm border border-gray-200 text-xs">
                <p className="font-semibold text-gray-700 mb-2">{t.wasteAnalysis.publisherPerfReportName}</p>
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <p className="font-semibold text-gray-500 mb-1">{t.wasteAnalysis.dimensions}</p>
                    <ul className="text-gray-600">
                      <li>{t.wasteAnalysis.publisherPerfDimensionPublisherId}</li>
                      <li>{t.wasteAnalysis.publisherPerfDimensionPublisherName}</li>
                    </ul>
                  </div>
                  <div>
                    <p className="font-semibold text-gray-500 mb-1">{t.wasteAnalysis.metrics}</p>
                    <ul className="text-gray-600">
                      <li>{t.wasteAnalysis.metricBidRequests}</li>
                      <li>{t.wasteAnalysis.metricReachedQueries}</li>
                      <li>{t.wasteAnalysis.metricImpressions}</li>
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

  const rows = publishers
    .filter(p => `${p.publisher_name} ${p.publisher_id}`.toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => {
      const diff = getPublisherWastedQps(b, days) - getPublisherWastedQps(a, days);
      return diff !== 0 ? diff : asNumber(b.reached_queries) - asNumber(a.reached_queries);
    });
  const rate = (p: PublisherPerformance) => asNumber(p.delivery_win_rate_pct ?? p.win_rate);
  const delivered = rows.filter(p => asNumber(p.impressions) > 0 && asNumber(p.reached_queries) > 0);
  const groups: [string, PublisherPerformance[]][] = [
    ["Zero-Win / 100% Waste", rows.filter(p => asNumber(p.reached_queries) > 0 && asNumber(p.impressions) === 0)],
    ["Delivery below 20%", delivered.filter(p => rate(p) < 20)],
    ["Delivery 20–40%", delivered.filter(p => rate(p) >= 20 && rate(p) < 40)],
    ["Delivery 40% and above", delivered.filter(p => rate(p) >= 40)],
    ["No reached queries", rows.filter(p => !asNumber(p.reached_queries))],
  ];

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-6">
      <div className="flex items-center justify-between mb-4">
        <div>
          <h3 className="text-lg font-semibold text-gray-900 flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-blue-600" />
            {t.wasteAnalysis.publisherPerformance}
            <span className="text-xs font-normal bg-blue-100 text-blue-700 px-2 py-0.5 rounded-sm">
              {seatName
                ? t.wasteAnalysis.overallForSeat.replace("{seatName}", seatName)
                : t.wasteAnalysis.seatOverall}
            </span>
          </h3>
          <p className="text-sm text-gray-500 mt-1">
            {t.wasteAnalysis.publisherPerformanceSeatSummary}
          </p>
        </div>
        <div className="text-right">
          <div className="text-2xl font-bold text-gray-900">{publishers.length}</div>
          <div className="text-sm text-gray-500">{t.wasteAnalysis.publishers}</div>
        </div>
      </div>

      <input type="search" className="mb-4 w-full rounded border p-2 text-sm" placeholder="Search loaded publishers by name or ID"
        aria-label="Search publishers" value={search} onChange={event => setSearch(event.target.value)} />
      {groups.map(([label, items]) => items.length > 0 && (
        <section key={label} className="mb-6 overflow-x-auto">
          <h4 className="font-medium mb-2">{label} · {items.length}</h4>
          <table className="w-full text-right text-sm tabular-nums">
            <thead className="text-xs text-gray-500"><tr>
              <th className="text-left">Publisher</th><th>Reached</th><th>Wasted QPS ↓</th><th>Avg QPS</th>
              <th>Impressions</th><th>Delivery</th>{hasSpendData && <th>Spend</th>}<th>Action</th>
            </tr></thead>
            <tbody>{items.map(pub => {
              const wastedQps = getPublisherWastedQps(pub, days);
              return (
              <tr key={pub.publisher_id} className="border-b border-gray-100">
                <td className="text-left py-2 max-w-60 truncate" title={pub.publisher_name}>
                  {pub.publisher_name}<div className="text-xs text-gray-500">{pub.publisher_id}</div>
                </td>
                <td>{asNumber(pub.reached_queries).toLocaleString()}</td>
                <td className={wastedQps > 0 ? "text-red-700 font-medium" : "text-gray-500"}>
                  {wastedQps.toFixed(3)}
                </td>
                <td>{pub.avg_qps == null ? "—" : asNumber(pub.avg_qps).toFixed(3)}</td>
                <td>{formatNumber(asNumber(pub.impressions))}</td>
                <td>{asNumber(pub.reached_queries) ? rate(pub).toFixed(2) + "%" : "—"}</td>
                {hasSpendData && <td>{formatSpendUsd(pub.spend_usd)}</td>}
                <td>{asNumber(pub.reached_queries) > 0 && <BlockInConfig kind="publisher" value={pub.publisher_id} />}</td>
              </tr>
              );
            })}</tbody>
          </table>
        </section>
      ))}
    </div>
  );
}
