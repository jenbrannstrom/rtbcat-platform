"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getBatchPerformance,
  getConfigInvestigation,
  getCreativeCountries,
  getCreativeGeoMismatch,
  saveCampaignGoal,
  type CampaignGoal,
  type ConfigInvestigation,
  type SpendCreative,
} from "@/lib/api";
import type { Creative, CreativeDestinationDiagnostics, CreativePerformanceSummary } from "@/types/api";
import { ManagerBrief, money, pct } from "@/components/rtb/spend-review";
import { useTranslation } from "@/contexts/i18n-context";
import { DataNotesSection, MetricCard } from "./SharedComponents";
import { formatNumber, getDataNotes, getGeoLinguisticBadgeStatus } from "./utils";

export interface ReviewConfig {
  buyerId: string;
  billingId: string;
  name: string;
  onReview: (tab: "creative" | "geo" | "size" | "publisher") => void;
}

const events = [
  "install",
  "open",
  "registration",
  "tutorial_complete",
  "level_achieved",
  "first_purchase",
  "first_deposit",
  "purchase",
  "subscription",
  "add_to_cart",
  "checkout",
  "custom",
];

export function campaignAssessment(data: ConfigInvestigation, row: SpendCreative) {
  const total = data.campaign;
  if (!row.event_type || !row.target_cpa || !row.min_daily_conversions)
    return "Confirm the campaign goal with the manager.";
  if (
    !total?.events ||
    !total.spend_micros ||
    total.event_days !== data.period.days ||
    total.lowest_daily_events == null ||
    data.reporting_days !== data.period.days ||
    data.provenance.allocation.allocation_status !== "reconciled" ||
    data.warnings.length > 0
  )
    return "Insufficient evidence to compare campaign CPA and volume.";
  const daily = total.events / data.period.days;
  const cpa = total.spend_micros / total.events;
  const volumeLow = total.lowest_daily_events < row.min_daily_conversions;
  const cpaHigh = cpa > row.target_cpa * 1e6;
  return (
    `Campaign estimate · ${daily.toFixed(2)}/day · lowest day ${total.lowest_daily_events} · ${money(cpa, data.currency)} CPA. ` +
    (volumeLow
      ? "Below the volume floor. Protect delivery and review quality before reducing traffic."
      : cpaHigh
        ? "Volume meets the floor. Look for lower-cost placements that preserve volume."
        : "Both targets met. Confirm quality and budget before testing more delivery.")
  );
}

function CampaignTargets({ data, row }: { data: ConfigInvestigation; row: SpendCreative }) {
  const [editing, setEditing] = useState(false);
  const client = useQueryClient();
  const save = useMutation({
    mutationFn: (goal: CampaignGoal) => saveCampaignGoal(data.buyer_id, row.campaign_id!, goal),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["config-investigation", data.buyer_id] });
      setEditing(false);
    },
  });
  if (!row.campaign_id) return <p>Assign this creative to a campaign to set conversion targets.</p>;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap justify-between gap-2 font-medium">
        <span>
          Campaign {row.campaign_id} ·{" "}
          {row.event_type
            ? `${row.event_type} · target CPA ${money(Number(row.target_cpa) * 1e6, data.currency)} · minimum ${row.min_daily_conversions}/day`
            : "Goal pending"}
        </span>
        <button className="text-blue-700" onClick={() => setEditing(!editing)}>
          {editing ? "Cancel" : "Set campaign goal"}
        </button>
      </div>
      <p>{campaignAssessment(data, row)}</p>
      {editing && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            const fields = new FormData(e.currentTarget);
            save.mutate({
              event_type: String(fields.get("event")),
              target_cpa: Number(fields.get("cpa")),
              min_daily_conversions: Number(fields.get("floor")),
            });
          }}
        >
          <label>
            Qualifying event
            <select
              required
              name="event"
              defaultValue={row.event_type || ""}
              className="block rounded border p-1"
            >
              <option value="">Select event</option>
              {events.map((event) => (
                <option key={event} value={event}>
                  {event.replaceAll("_", " ")}
                </option>
              ))}
            </select>
          </label>
          <label>
            Target CPA ({data.currency || "buyer currency"})
            <input
              required
              className="block w-28 rounded border p-1"
              name="cpa"
              type="number"
              min="0.000001"
              step="0.000001"
              defaultValue={row.target_cpa ?? ""}
            />
          </label>
          <label>
            Min. events/day
            <input
              required
              className="block w-28 rounded border p-1"
              type="number"
              name="floor"
              min="1"
              defaultValue={row.min_daily_conversions ?? ""}
            />
          </label>
          <button className="rounded bg-blue-700 px-3 py-1.5 text-white" disabled={save.isPending}>
            Save goal
          </button>
          {save.isError && (
            <p role="alert" className="text-red-700">
              {save.error.message}
            </p>
          )}
        </form>
      )}
    </div>
  );
}

export function PlacementReview({
  creative,
  config,
  days,
  performance,
  diagnostics,
}: {
  creative: Creative;
  config?: ReviewConfig;
  days: number;
  performance?: CreativePerformanceSummary;
  diagnostics: CreativeDestinationDiagnostics | null;
}) {
  const { t } = useTranslation();
  const detail = useQuery({
    queryKey: ["config-investigation", config?.buyerId, config?.billingId, days, creative.id],
    queryFn: () => getConfigInvestigation(config!.buyerId, config!.billingId, days, creative.id),
    enabled: !!config,
    retry: 1,
  });
  const all = useQuery({
    queryKey: ["creative-summary", creative.buyer_id, creative.id, days],
    queryFn: () =>
      getBatchPerformance(
        [creative.id],
        days === 30 ? "30d" : days === 14 ? "14d" : "7d",
        creative.buyer_id ?? undefined,
      ),
    enabled: !config && !performance,
    retry: 1,
  });
  const markets = useQuery({
    queryKey: ["creative-markets", creative.id, days],
    queryFn: () => getCreativeCountries(creative.id, days),
    retry: 1,
  });
  const { data: signal } = useQuery({
    queryKey: ["creative-mismatch", creative.id, days, creative.detected_language_code],
    queryFn: () => getCreativeGeoMismatch(creative.id, days),
    retry: 1,
  });
  const data = detail.data;
  const row = data?.creatives.find((r) => r.creative_id === creative.id);
  const metrics = performance ?? (!config ? all.data?.performance[creative.id] : undefined);
  const spend = row?.spend_micros ?? metrics?.total_spend_micros;
  const cpm = row ? row.avg_cpm_micros : metrics?.avg_cpm_micros;
  const cash = (n: number | null | undefined) => money(n ?? null, data?.currency);
  const countries = markets.data?.countries || [];
  const flags = new Set(signal?.alert?.mismatched_countries.map((c) => c.toUpperCase()));
  const flagged = countries.filter((c) => flags.has(c.country_code) || flags.has(c.country_iso3 || ""));
  const [expanded, setExpanded] = useState(false);
  const [showApps, setShowApps] = useState(false);
  const geoStatus = getGeoLinguisticBadgeStatus(signal);
  const hasClicks = metrics?.clicks_available !== false && metrics?.has_data;
  const names = t.previewModal;
  const matched =
    data?.provenance.allocation.allocation_status === "reconciled" &&
    data.reporting_days === days &&
    data.warnings.length === 0;
  return (
    <div className="space-y-4 p-4 text-sm text-gray-700">
      <div className="flex flex-wrap justify-between gap-1 text-xs font-medium text-gray-600">
        <span>
          {config ? `${config.name} · ${config.billingId} · Allocated spend` : "Across configurations"}
        </span>
        <span>
          {data ? `${data.period.start_date} – ${data.period.end_date}` : `${days} days`} ·{" "}
          {data?.currency || "Buyer currency"}
        </span>
      </div>
      {(row || metrics?.has_data) && spend != null ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <MetricCard label={names.spend} value={cash(spend)} />
            <MetricCard
              label={row ? "Per reporting day" : "Average / day"}
              value={cash(row ? row.daily_spend_micros : spend / days)}
            />
            <MetricCard
              label="Impressions"
              value={formatNumber(row?.impressions ?? metrics?.total_impressions)}
            />
            <MetricCard label={names.cpm} value={cash(cpm)} />
          </div>
          {row && (
            <p className="text-xs">
              {pct(row.share_pct)} of config spend · {pct(row.delivery_pct)} delivery · {row.days_observed}/
              {days} days with rows · latest {row.latest_date}
            </p>
          )}
          {hasClicks && (
            <p className="text-xs">
              {formatNumber(metrics.total_clicks)} {names.clicks} · {pct(metrics.ctr_percent)} CTR ·{" "}
              {cash(metrics.avg_cpc_micros)} CPC
            </p>
          )}
          <DataNotesSection notes={getDataNotes(creative, metrics)} />
        </>
      ) : (
        <p>
          {detail.isLoading || all.isLoading ? t.common.loading : "No performance available for this scope."}
        </p>
      )}
      {detail.isError && (
        <p role="alert">Config comparison unavailable. Review the figures from the selected row.</p>
      )}
      <section className="space-y-2 rounded-md border border-blue-100 bg-blue-50/50 p-3 text-xs leading-relaxed">
        <h3 className="text-sm font-semibold text-gray-900">Placement review</h3>
        {data?.warnings.map((w) => (
          <p key={w} className="text-amber-800">
            {w}
          </p>
        ))}
        {row?.review_size_coverage && (
          <p>
            <b>Check size coverage.</b> {row.canonical_size}. Review sizes already attracting spend and ask
            the manager about testing another format alongside this one.
          </p>
        )}
        {row && (
          <p>
            {row.peer_cpm_micros && cpm != null
              ? `CPM is ${Math.abs(100 * (cpm / row.peer_cpm_micros - 1)).toFixed(1)}% ${cpm >= row.peer_cpm_micros ? "above" : "below"} ${cash(row.peer_cpm_micros)} across ${row.peer_count} other creatives of this format and size in this config.`
              : "No comparable CPM for the same format and size in this config."}
          </p>
        )}
        {diagnostics && !diagnostics.resolved_destination_url && (
          <p className="text-amber-900">
            <b>Verify destination.</b> No eligible click URL was confirmed. Check the declared URL and click
            path before expanding delivery.
          </p>
        )}
        {diagnostics && !diagnostics.has_click_macro && creative.format === "HTML" && (
          <p className="text-amber-900">
            No click macro detected in the click path. Review tracking before judging click performance.
          </p>
        )}
        {creative.is_disapproved && (
          <p className="text-red-700">Resolve the disapproval in Google before testing delivery.</p>
        )}
        {flagged.length > 0 && (
          <p className="text-amber-900">
            Check language fit for {flagged.map((c) => c.country_code).join(", ")} ·{" "}
            {cash(flagged.reduce((n, c) => n + c.spend_micros, 0))} across configurations. Confirm the
            audience before excluding markets.
          </p>
        )}
        {signal?.currency_flag_status === "red" && <p>{signal.currency_flag_reason}</p>}
        {geoStatus && geoStatus !== "green" && <p>{signal?.geo_linguistic_reason}</p>}
        {data && row && <CampaignTargets data={data} row={row} />}
        {data &&
          row &&
          (data.outcomes?.length ? (
            <>
              <p>Reported events for this creative in this configuration. Attribution may be estimated.</p>
              {data.outcomes.map((o) => (
                <p key={o.source_type + o.event_type}>
                  {o.source_type} · {o.event_type} · {o.events} events
                  {matched && o.events > 0 && ` · ${cash(row.spend_micros / o.events)} per event`}
                  {matched &&
                    o.revenue != null &&
                    row.spend_micros > 0 &&
                    ` · ${((o.revenue * 1e6) / row.spend_micros).toFixed(2)}× reported ROAS`}
                </p>
              ))}
            </>
          ) : (
            <p>
              No attributed events available. Spend signals interest. Confirm conversion quality and volume
              with the campaign manager.
            </p>
          ))}
        {!!data?.qualifying_placements?.length && (
          <div>
            <b>Placements reporting {row?.event_type} events</b>
            {data.qualifying_placements.slice(0, 5).map((p, i) => (
              <p key={i}>
                {[p.publisher_id, p.app_id, p.country, p.source_type].filter(Boolean).join(" · ")} ·{" "}
                {p.events} events
              </p>
            ))}
          </div>
        )}
        {config && (
          <div className="flex flex-wrap gap-2 pt-1">
            {(["geo", "size", "publisher", "creative"] as const).map((tab, i) => (
              <button
                key={tab}
                onClick={() => config.onReview(tab)}
                className="rounded border bg-white px-2 py-1.5 font-medium text-blue-700 hover:bg-blue-50"
              >
                {["Review geo", "Review sizes", "Inspect publishers", "Compare creatives"][i]}
              </button>
            ))}
          </div>
        )}
        {config && (
          <p>
            These views cover the whole configuration. All targeting and QPS changes require manager approval.
          </p>
        )}
        {data && row && config && <ManagerBrief data={data} name={config.name} selected={row} />}
      </section>
      {config && data && (
        <section className="space-y-1 text-xs">
          <h3 className="text-sm font-semibold">Observed apps in this configuration</h3>
          {data.apps?.length ? (
            <>
              {data.apps.slice(0, showApps ? 25 : 4).map((a) => (
                <div key={a.app_name + a.app_id} className="flex justify-between gap-3 border-b py-1.5">
                  <span className="break-all">
                    {a.app_name} {a.app_id}
                  </span>
                  <span className="shrink-0">
                    {formatNumber(a.impressions)} imps · {cash(a.spend_micros)}
                  </span>
                </div>
              ))}
              {data.apps.length > 4 && (
                <button onClick={() => setShowApps(!showApps)} className="text-blue-700">
                  {showApps ? names.seeLess : "Show up to 25 apps"}
                </button>
              )}
            </>
          ) : (
            <p>No app-level delivery rows link this creative and config.</p>
          )}
        </section>
      )}
      <section className="space-y-1 text-xs">
        <h3 className="text-sm font-semibold">Creative spend by country · all configurations</h3>
        {countries.length ? (
          <>
            <table className="w-full text-right text-xs tabular-nums">
              <thead>
                <tr className="text-gray-500">
                  <th className="text-left">Market</th>
                  <th>Spend</th>
                  <th>Share</th>
                  <th>CPM</th>
                </tr>
              </thead>
              <tbody>
                {countries.slice(0, expanded ? countries.length : 4).map((c) => (
                  <tr className="border-b" key={c.country_code}>
                    <td className="py-2 text-left">
                      {c.country_name}{" "}
                      {flagged.includes(c) && <span className="text-amber-800">· Check language</span>}
                    </td>
                    <td>{cash(c.spend_micros)}</td>
                    <td>{pct(c.spend_percent)}</td>
                    <td>{cash(c.impressions ? (c.spend_micros * 1000) / c.impressions : null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {countries.length > 4 && (
              <button onClick={() => setExpanded(!expanded)} className="text-blue-700">
                {expanded ? names.seeLess : names.showAllCountries}
              </button>
            )}
          </>
        ) : (
          <p>{markets.isLoading ? t.common.loading : names.noCountryDataAvailable}</p>
        )}
      </section>
    </div>
  );
}
