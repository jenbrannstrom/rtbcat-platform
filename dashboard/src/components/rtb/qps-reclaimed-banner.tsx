'use client';

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  autoCompleteComparisons,
  getComparisonSummary,
  type AutoCompleteComparisonsResult,
} from '@/lib/api/snapshots';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  RefreshCw,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { cn } from '@/lib/utils';

export interface QpsReclaimedBannerProps {
  buyerId?: string | null;
  days?: number;
}

function formatQps(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1000) return `${(value / 1000).toFixed(1)}K`;
  if (abs >= 10) return value.toFixed(1);
  return value.toFixed(2);
}

function formatSignedQps(value: number): string {
  const prefix = value > 0 ? '+' : '';
  return `${prefix}${formatQps(value)} QPS`;
}

function formatWasteDelta(value: number | null): string {
  if (value === null || value === undefined) return '—';
  const prefix = value > 0 ? '+' : '';
  return `${prefix}${value.toFixed(1)} pp`;
}

export function QpsReclaimedBanner({ buyerId, days = 30 }: QpsReclaimedBannerProps) {
  const [showHistory, setShowHistory] = useState(false);
  const [lastRun, setLastRun] = useState<AutoCompleteComparisonsResult | null>(null);
  const queryClient = useQueryClient();

  const { data, isLoading, isError } = useQuery({
    queryKey: ['comparison-summary', buyerId ?? 'all', days],
    queryFn: () => getComparisonSummary({ buyer_id: buyerId ?? undefined, days }),
    staleTime: 60_000,
  });

  const autoCompleteMutation = useMutation({
    mutationFn: () => autoCompleteComparisons({ min_age_days: 7 }),
    onSuccess: (result) => {
      setLastRun(result);
      queryClient.invalidateQueries({ queryKey: ['comparison-summary'] });
      queryClient.invalidateQueries({ queryKey: ['comparisons'] });
    },
  });

  if (isLoading || isError || !data) {
    return null;
  }

  if (data.completed_count === 0 && data.in_progress_count === 0) {
    return null;
  }

  const netReduced = data.net_qps_delta < 0;
  const netIncreased = data.net_qps_delta > 0;
  const wasteImproved =
    data.avg_waste_rate_delta_pct !== null && data.avg_waste_rate_delta_pct < 0;
  const wasteWorsened =
    data.avg_waste_rate_delta_pct !== null && data.avg_waste_rate_delta_pct > 0;

  return (
    <div className="rounded-lg border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-7 w-7 items-center justify-center rounded-md bg-emerald-100 text-emerald-700">
              {netIncreased ? (
                <TrendingUp className="h-4 w-4" />
              ) : (
                <TrendingDown className="h-4 w-4" />
              )}
            </span>
            <div>
              <div className="text-[11px] font-medium uppercase tracking-wide text-emerald-800">
                QPS Reclaimed ({data.days}d)
              </div>
              <div className="text-sm font-semibold text-gray-900">
                {formatQps(data.wasted_qps_reclaimed)} QPS
                <span
                  className={cn(
                    'ml-2 text-xs font-medium',
                    netReduced && 'text-emerald-700',
                    netIncreased && 'text-amber-700',
                    !netReduced && !netIncreased && 'text-gray-500'
                  )}
                >
                  (Net {formatSignedQps(data.net_qps_delta)})
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-5 text-xs">
            <div>
              <div className="text-gray-500">Completed Pushes</div>
              <div className="mt-0.5 flex items-center gap-1 font-semibold text-gray-900">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                {data.completed_count}
              </div>
            </div>

            <div>
              <div className="text-gray-500">In-Progress</div>
              <div className="mt-0.5 flex items-center gap-1 font-semibold text-gray-900">
                <Clock className="h-3.5 w-3.5 text-amber-600" />
                {data.in_progress_count}
              </div>
            </div>

            <div>
              <div className="text-gray-500">Avg Waste Delta</div>
              <div
                className={cn(
                  'mt-0.5 font-semibold',
                  wasteImproved && 'text-emerald-700',
                  wasteWorsened && 'text-red-600',
                  !wasteImproved && !wasteWorsened && 'text-gray-700'
                )}
              >
                {formatWasteDelta(data.avg_waste_rate_delta_pct)}
              </div>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {lastRun && (
            <span className="rounded-sm bg-white/80 px-2 py-1 text-xs text-gray-600 border border-emerald-200">
              Completed {lastRun.completed}, skipped {lastRun.skipped}
            </span>
          )}
          {autoCompleteMutation.isError && (
            <span role="alert" className="text-xs text-red-600">
              {(autoCompleteMutation.error as Error)?.message || 'Failed to check due comparisons'}
            </span>
          )}
          {data.in_progress_count > 0 && (
            <button
              type="button"
              onClick={() => autoCompleteMutation.mutate()}
              disabled={autoCompleteMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-md border border-emerald-300 bg-white px-2.5 py-1 text-xs font-medium text-emerald-800 hover:bg-emerald-50 disabled:opacity-50"
            >
              {autoCompleteMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              Run due comparisons
            </button>
          )}
          {data.recent_completed.length > 0 && (
            <button
              type="button"
              onClick={() => setShowHistory((prev) => !prev)}
              className="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50"
            >
              History ({data.recent_completed.length})
              {showHistory ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          )}
        </div>
      </div>

      {showHistory && data.recent_completed.length > 0 && (
        <div className="mt-3 border-t border-emerald-200 pt-2.5 space-y-1.5">
          {data.recent_completed.map((item) => (
            <div
              key={item.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-white/80 px-3 py-1.5 text-xs border border-emerald-100"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="font-medium text-gray-900">
                    {item.comparison_name || `Comparison #${item.id}`}
                  </span>
                  {item.auto_created && (
                    <span className="rounded-sm bg-blue-100 px-1 py-0.5 text-[10px] font-medium text-blue-700">
                      Auto
                    </span>
                  )}
                  <span className="text-gray-400">·</span>
                  <span className="font-mono text-gray-500">{item.billing_id}</span>
                </div>
                {item.changes_summary && (
                  <div className="truncate font-mono text-[11px] text-gray-600" title={item.changes_summary}>
                    {item.changes_summary}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-4 shrink-0">
                <span
                  className={cn(
                    'font-medium',
                    item.avg_qps_delta !== null && item.avg_qps_delta < 0 && 'text-emerald-700',
                    item.avg_qps_delta !== null && item.avg_qps_delta > 0 && 'text-amber-700',
                    (item.avg_qps_delta === null || item.avg_qps_delta === 0) && 'text-gray-500'
                  )}
                >
                  {item.avg_qps_delta !== null ? formatSignedQps(item.avg_qps_delta) : '—'}
                </span>
                <span className="text-gray-600">
                  Waste {formatWasteDelta(item.waste_rate_delta_pct)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
