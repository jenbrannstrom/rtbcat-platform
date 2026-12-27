'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Target,
  AlertTriangle,
  TrendingDown,
  Lightbulb,
  X,
  ExternalLink,
  Copy,
  CheckCircle,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import Link from 'next/link';
import { toBuyerScopedPath } from '@/lib/buyer-routes';
import { useAccount } from '@/contexts/account-context';
import { useTranslation } from '@/contexts/i18n-context';
import {
  getQPSSizeCoverage,
  getRTBFunnelConfigs,
  type PretargetingRecommendation,
  type SizeGap,
  type ConfigPerformanceItem,
} from '@/lib/api';

interface RecommendedOptimizationsPanelProps {
  days?: number;
}

function formatNumber(n: number): string {
  if (n >= 1000000) return `${(n / 1000000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
  return n.toLocaleString();
}

function formatQps(qps: number): string {
  if (!Number.isFinite(qps) || qps <= 0) return '0';
  if (qps >= 1000) return `${(qps / 1000).toFixed(1)}K`;
  if (qps >= 10) return qps.toFixed(1);
  if (qps >= 1) return qps.toFixed(1);
  return qps.toFixed(2);
}

// Individual recommendation card
function RecommendationCard({
  recommendation,
  days,
  onDismiss,
}: {
  recommendation: PretargetingRecommendation;
  days: number;
  onDismiss: () => void;
}) {
  const { selectedBuyerId } = useAccount();
  const { t } = useTranslation();
  const [showDetails, setShowDetails] = useState(false);
  const [copied, setCopied] = useState(false);

  // Determine icon and color based on type
  const getTypeStyles = () => {
    switch (recommendation.type) {
      case 'size_mismatch':
        return {
          icon: AlertTriangle,
          color: 'text-red-600',
          bgColor: 'bg-red-50',
          borderColor: 'border-red-200',
          label: t.pretargeting.recommendationsLabelHighImpact,
        };
      case 'config_underperforming':
        return {
          icon: TrendingDown,
          color: 'text-orange-600',
          bgColor: 'bg-orange-50',
          borderColor: 'border-orange-200',
          label: t.pretargeting.recommendationsLabelInvestigate,
        };
      case 'opportunity':
        return {
          icon: Lightbulb,
          color: 'text-blue-600',
          bgColor: 'bg-blue-50',
          borderColor: 'border-blue-200',
          label: t.pretargeting.recommendationsLabelOpportunity,
        };
      default:
        return {
          icon: Target,
          color: 'text-gray-600',
          bgColor: 'bg-gray-50',
          borderColor: 'border-gray-200',
          label: t.pretargeting.recommendationsLabelSuggestion,
        };
    }
  };

  const styles = getTypeStyles();
  const Icon = styles.icon;

  const handleCopy = () => {
    if (recommendation.data?.sizes) {
      navigator.clipboard.writeText(recommendation.data.sizes.join(', '));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className={cn('border rounded-lg', styles.borderColor, styles.bgColor)}>
      <div className="p-4">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className={cn('p-2 rounded-lg', styles.bgColor)}>
              <Icon className={cn('h-5 w-5', styles.color)} />
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-1">
                <span className={cn('text-xs font-semibold uppercase', styles.color)}>
                  {styles.label}
                </span>
              </div>
              <h4 className="font-medium text-gray-900">{recommendation.title}</h4>
              <p className="text-sm text-gray-600 mt-1">{recommendation.description}</p>

              {(recommendation.estimated_savings || recommendation.wasted_qps !== undefined) && (
                <div className="mt-2 inline-flex items-center gap-1.5 px-2 py-1 bg-green-100 text-green-700 rounded-sm text-xs font-medium">
                  {recommendation.wasted_qps !== undefined && recommendation.wasted_qps > 0 ? (
                    <span>
                      ~{formatQps(recommendation.wasted_qps)} {recommendation.type === 'config_underperforming' ? 'delivery gap/s' : 'wasted QPS'}
                      {recommendation.estimated_savings?.qps_per_day
                        ? ` (${formatNumber(Math.round(recommendation.estimated_savings.qps_per_day))} queries/day)`
                        : ''}
                    </span>
                  ) : recommendation.estimated_savings ? (
                    t.pretargeting.recommendationsSaveQpsPerDay.replace(
                      '{count}',
                      formatNumber(recommendation.estimated_savings.qps_per_day)
                    )
                  ) : null}
                  {recommendation.estimated_savings?.usd_per_month && (
                    <span>
                      {t.pretargeting.recommendationsPerMonthSuffix.replace(
                        '{amount}',
                        String(recommendation.estimated_savings.usd_per_month)
                      )}
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Actions */}
          <div className="flex items-center gap-2 shrink-0">
            <button
              onClick={() => setShowDetails(!showDetails)}
              className="px-3 py-1.5 text-sm text-gray-600 hover:text-gray-900 hover:bg-white/50 rounded-sm transition-colors"
            >
              {showDetails ? t.pretargeting.recommendationsHideDetails : t.pretargeting.recommendationsShowDetails}
            </button>

            {recommendation.data?.billing_id ? (
              <Link
                className="px-2.5 py-1 text-xs font-medium rounded-sm bg-blue-600 text-white hover:bg-blue-700 transition-colors"
                href={toBuyerScopedPath(`/bill_id/${encodeURIComponent(recommendation.data.billing_id)}`, selectedBuyerId) + `?days=${days}`}
              >
                Investigate spend
              </Link>
            ) : (
              <Link
                className="px-2.5 py-1 text-xs font-medium rounded-sm bg-blue-600 text-white hover:bg-blue-700 transition-colors"
                href={toBuyerScopedPath("/qps/size", selectedBuyerId)}
              >
                Stage Block
              </Link>
            )}

            <button
              onClick={onDismiss}
              className="p-1.5 text-gray-400 hover:text-gray-600 hover:bg-white/50 rounded-sm transition-colors"
              title={t.pretargeting.recommendationsDismiss}
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Expanded details */}
        {showDetails && (
          <div className="mt-4 pt-4 border-t border-gray-200">
            {recommendation.data?.sizes && (
              <div className="mb-3">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-sm font-medium text-gray-700">
                    {t.pretargeting.recommendationsSizesToBlockCount.replace(
                      '{count}',
                      String(recommendation.data.sizes.length)
                    )}
                  </span>
                  <button
                    onClick={handleCopy}
                    className="flex items-center gap-1 px-2 py-1 text-xs bg-gray-100 text-gray-600 rounded-sm hover:bg-gray-200"
                  >
                    {copied ? <CheckCircle className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                    {copied ? t.common.copied : t.common.copy}
                  </button>
                </div>
                <div className="flex flex-wrap gap-1">
                  {recommendation.data.sizes.map((size: string) => (
                    <span
                      key={size}
                      className="px-2 py-0.5 bg-white border border-gray-200 rounded-sm text-xs font-mono"
                    >
                      {size}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {recommendation.reasoning && (
              <div className="text-sm text-gray-600">
                <span className="font-medium">{t.pretargeting.recommendationsWhyPrefix} </span>
                {recommendation.reasoning}
              </div>
            )}

            {recommendation.type === 'size_mismatch' && (
              <div className="mt-3 p-2 bg-amber-50 border border-amber-200 rounded-sm text-xs text-amber-800">
                <strong>{t.pretargeting.recommendationsNoteLabel}</strong>{' '}
                {t.pretargeting.recommendationsSizeFilteringIncludeOnlyNote}{' '}
                <a
                  href="https://developers.google.com/authorized-buyers/apis/guides/rtb-api/pretargeting-configs"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-0.5 text-amber-700 underline"
                >
                  {t.pretargeting.recommendationsLearnMore} <ExternalLink className="h-3 w-3" />
                </a>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export function RecommendedOptimizationsPanel({
  days = 7,
}: RecommendedOptimizationsPanelProps) {
  const { t } = useTranslation();
  const enabled = process.env.NEXT_PUBLIC_ENABLE_RECOMMENDED_OPTIMIZATIONS !== 'false';
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(new Set());
  const { selectedBuyerId: buyerId } = useAccount();

  // Fetch size coverage to generate size mismatch recommendations
  const { data: sizeCoverage, isLoading: sizeLoading } = useQuery({
    queryKey: ['size-coverage', days, buyerId],
    queryFn: () => getQPSSizeCoverage(days, undefined, buyerId || undefined),
    enabled: enabled && !!buyerId,
  });

  // Fetch config performance for underperforming recommendations (filtered by selected buyer)
  const { data: configPerformance, isLoading: configPerfLoading } = useQuery({
    queryKey: ['rtb-funnel-configs', days, buyerId],
    queryFn: () => getRTBFunnelConfigs(days, buyerId || undefined),
    enabled: enabled && !!buyerId,
  });

  const recsLoading = sizeLoading || configPerfLoading;

  // Generate recommendations from size coverage and config performance
  const recommendations: PretargetingRecommendation[] = [];
  const windowSeconds = Math.max(configPerformance?.effective_days ?? days, 1) * 86400;

  // Size mismatch recommendations
  if (sizeCoverage?.gaps && sizeCoverage.gaps.length > 0) {
    const highPriorityGaps = sizeCoverage.gaps.filter(
      (g: SizeGap) => g.recommendation === 'BLOCK_IN_PRETARGETING'
    );
    if (highPriorityGaps.length > 0) {
      const totalDailyQueries = highPriorityGaps.reduce(
        (sum: number, g: SizeGap) => sum + (g.daily_estimate || g.queries_received / Math.max(days, 1)),
        0
      );
      const totalWastedQps = Math.round((totalDailyQueries / 86400) * 1000) / 1000;
      recommendations.push({
        id: 'size-mismatch-1',
        type: 'size_mismatch',
        title: t.pretargeting.recommendationsSizeMismatchTitle.replace('{count}', String(highPriorityGaps.length)),
        description: t.pretargeting.recommendationsSizeMismatchDescription.replace('{count}', String(highPriorityGaps.length)),
        reasoning:
          t.pretargeting.recommendationsSizeMismatchReasoning,
        wasted_qps: totalWastedQps,
        estimated_savings: {
          qps_per_day: totalDailyQueries,
          wasted_qps: totalWastedQps,
        },
        data: {
          sizes: highPriorityGaps.map((g: SizeGap) => g.size),
        },
      });
    }
  }

  // Config underperforming recommendations — rank by highest wasted_qps
  if (configPerformance?.configs && configPerformance.configs.length > 0) {
    const reached = configPerformance.configs.reduce((sum, c) => sum + Number(c.reached), 0);
    const impressions = configPerformance.configs.reduce((sum, c) => sum + Number(c.impressions), 0);
    const avgWinRate = reached ? Math.min(100, 100 * impressions / reached) : 0;
    const getConfigWastedQps = (c: ConfigPerformanceItem): number => {
      if (c.wasted_qps !== undefined && Number.isFinite(c.wasted_qps)) {
        return c.wasted_qps;
      }
      const wastedQueries = Math.max(Number(c.reached) - Number(c.impressions), 0);
      return Math.round((wastedQueries / windowSeconds) * 1000) / 1000;
    };
    const underperforming = configPerformance.configs
      .filter((c: ConfigPerformanceItem) => c.win_rate_pct < avgWinRate * 0.7 && c.reached > 1000)
      .sort((a, b) => getConfigWastedQps(b) - getConfigWastedQps(a));
    for (const config of underperforming.slice(0, 2)) {
      const configWastedQps = getConfigWastedQps(config);
      const configDailyWaste = Math.max(Number(config.reached) - Number(config.impressions), 0) / Math.max(configPerformance.effective_days ?? days, 1);
      recommendations.push({
        id: `config-underperforming-${config.billing_id}`,
        type: 'config_underperforming',
        title: t.pretargeting.recommendationsUnderperformingTitle.replace(
          '{name}',
          config.name || config.billing_id
        ),
        description: t.pretargeting.recommendationsUnderperformingDescription
          .replace('{winRate}', String(config.win_rate_pct?.toFixed(1) ?? 0))
          .replace('{avgWinRate}', String(avgWinRate.toFixed(1))),
        reasoning:
          t.pretargeting.recommendationsUnderperformingReasoning,
        wasted_qps: configWastedQps,
        estimated_savings: {
          qps_per_day: configDailyWaste,
          wasted_qps: configWastedQps,
        },
        data: {
          billing_id: config.billing_id,
          config_name: config.name ?? undefined,
          current_win_rate: config.win_rate_pct,
          avg_win_rate: avgWinRate,
        },
      });
    }
  }

  // Opportunity recommendations (sizes with high traffic we could serve)
  if (sizeCoverage?.gaps) {
    const opportunities = sizeCoverage.gaps
      .filter(
        (g: SizeGap) =>
          g.recommendation === 'CONSIDER_ADDING_CREATIVE' && (g.daily_estimate || g.queries_received / Math.max(days, 1)) > 5000
      )
      .sort(
        (a, b) =>
          (b.daily_estimate || b.queries_received / Math.max(days, 1)) -
          (a.daily_estimate || a.queries_received / Math.max(days, 1))
      );
    if (opportunities.length > 0) {
      const topOpp = opportunities[0];
      const dailyQueries = topOpp.daily_estimate || topOpp.queries_received / Math.max(days, 1);
      const oppWastedQps = Math.round((dailyQueries / 86400) * 1000) / 1000;
      recommendations.push({
        id: 'opportunity-size-1',
        type: 'opportunity',
        title: t.pretargeting.recommendationsOpportunityTitle
          .replace('{size}', topOpp.size)
          .replace('{qps}', formatQps(oppWastedQps)),
        description: t.pretargeting.recommendationsOpportunityDescription,
        reasoning: t.pretargeting.recommendationsOpportunityReasoning,
        wasted_qps: oppWastedQps,
        data: {
          sizes: [topOpp.size],
        },
      });
    }
  }

  // Rank all recommendations by highest wasted_qps DESC
  recommendations.sort((a, b) => (b.wasted_qps ?? 0) - (a.wasted_qps ?? 0));

  const handleDismiss = (id: string) => {
    setDismissedIds((prev) => new Set([...prev, id]));
  };

  // Filter out dismissed recommendations
  const visibleRecs = (recommendations || []).filter((r) => !dismissedIds.has(r.id));

  if (!enabled) {
    return null;
  }

  // Hide panel entirely when no recommendations and not loading
  if (!recsLoading && visibleRecs.length === 0) {
    return null;
  }

  return (
    <div className="bg-white border border-gray-200 rounded-xl p-6">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Target className="h-5 w-5 text-blue-600" />
          <h3 className="font-semibold text-gray-900">{t.pretargeting.recommendationsPanelTitle}</h3>
          {visibleRecs.length > 0 && (
            <span className="px-2 py-0.5 bg-blue-100 text-blue-700 text-xs font-medium rounded-full">
              {t.pretargeting.recommendationsActionsCount.replace('{count}', String(visibleRecs.length))}
            </span>
          )}
        </div>
      </div>

      {recsLoading ? (
        <div className="space-y-3">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-24 bg-gray-200 rounded-lg animate-pulse" />
          ))}
        </div>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-gray-600 mb-4">
            {t.pretargeting.recommendationsIntroByDays.replace('{days}', String(days))}
          </p>
          {visibleRecs.map((rec, index) => (
            <RecommendationCard
              key={rec.id}
              recommendation={{ ...rec, id: rec.id || `rec-${index}` }}
              days={configPerformance?.effective_days ?? days}
              onDismiss={() => handleDismiss(rec.id || `rec-${index}`)}
            />
          ))}
        </div>
      )}

    </div>
  );
}
