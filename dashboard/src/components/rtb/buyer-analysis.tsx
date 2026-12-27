"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  buyerAnalysis,
  type BuyerCoverage,
  type BuyerPlan,
  type SegmentReport,
  type TrafficScenario,
} from "@/lib/api/conversions";
import { money, pct } from "./spend-review";
import { CopyButton } from "@/components/preview-modal/SharedComponents";

const number = (v?: number | null) =>
  v == null ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: 3 });
const floor = (ok?: boolean | null) =>
  ok == null ? "Unverified" : ok ? "Met in model" : "At risk";
const control = "rounded border bg-white p-2 text-sm text-gray-900";
const panel = "rounded-lg border bg-white p-4 text-sm space-y-3";
const action =
  "rounded bg-primary-700 px-3 py-2 font-medium text-white disabled:opacity-40";

export function trackingAdvice(status: string) {
  switch (status) {
    case "no_recorded_activity":
      return "No recorded feed activity in this period. Confirm delivery with a test event.";
    case "activity_without_stored_events":
      return "Tracking activity was recorded, but no events were stored in this window. Check rejected events, duplicates and event timestamps.";
    case "events_without_config_attribution":
      return "Stored events are missing from configuration reports. Check billing and creative IDs and the latest aggregation run.";
    case "check_attribution":
      return "No exact click-ID matches were recorded. Check click IDs before using conversions to adjust traffic.";
    case "exact_matches_observed":
      return null;
    default:
      return "Tracking status unavailable. Verify coverage before making decisions.";
  }
}

export function BuyerAnalysis({
  buyerId,
  name,
}: {
  buyerId: string;
  name: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const coverage = useQuery({
    queryKey: ["buyer-evidence", buyerId],
    queryFn: () => buyerAnalysis<BuyerCoverage>("get_data_coverage", buyerId),
    staleTime: 60_000,
  });
  if (coverage.isError)
    return (
      <div className={panel}>
        {name} · Coverage unavailable.{" "}
        <button onClick={() => coverage.refetch()} className="underline">
          Retry
        </button>
      </div>
    );
  if (!coverage.data) return <div className={panel}>Checking {name}…</div>;
  const { tracking, spend, traffic, missing_data, currency } = coverage.data;
  const advice = trackingAdvice(tracking.status);
  return (
    <section className={panel}>
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="font-semibold">{name}</h3>
          <p className="text-xs text-gray-500">
            {coverage.data.start_date} – {coverage.data.end_date} UTC ·{" "}
            {spend.days_reported} spend days
          </p>
        </div>
        <button
          type="button"
          aria-expanded={expanded}
          className={action}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Close review" : "Review traffic and draft"}
        </button>
      </header>
      <dl className="grid gap-3 grid-cols-2 md:grid-cols-4">
        {[
          ["Reported spend", money(spend.canonical_spend_micros, currency)],
          ["Stored events", number(tracking.events)],
          [
            "Latest event",
            tracking.last_stored_event?.slice(0, 10) ?? "None recorded",
          ],
          ["Campaign goals", number(tracking.goals)],
          ["Impressions / 1M requests", number(traffic.imp_per_million)],
          ["Spend / 1M requests", number(traffic.spend_per_million)],
          [
            "Creative spend",
            spend.reliable_allocation ? "Reconciled" : "Withheld",
          ],
          ["Days with app rows", number(spend.app_days)],
        ].map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-gray-500">{label}</dt>
            <dd className="font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {advice && <p className="text-amber-800">{advice}</p>}
      {tracking.sources.map((source) => (
        <div key={source.source_type} className="rounded bg-gray-50 p-3">
          <strong>{source.source_type}</strong> · {number(source.attempts)}{" "}
          attempts · {number(source.accepted)} accepted ·{" "}
          {number(source.rejected)} rejected · {number(source.duplicates)}{" "}
          duplicates · {number(source.failures)} failures
          <p>
            {number(source.exact_matches)} exact matches ·{" "}
            {number(source.fallback_matches)} estimated matches
          </p>
          {source.event_types?.map((event) => (
            <p key={event.event_type}>
              {event.event_type} · {number(event.events)} events ·{" "}
              {number(event.valued)} with positive value in buyer currency
            </p>
          ))}
        </div>
      ))}
      {expanded && (
        <>
          <ul className="list-disc pl-4 text-gray-600">
            {missing_data.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
          <TrafficReview buyerId={buyerId} currency={currency} />
        </>
      )}
    </section>
  );
}

function TrafficReview({
  buyerId,
  currency,
}: {
  buyerId: string;
  currency: string | null;
}) {
  const [dimension, setDimension] = useState("geo");
  const [offset, setOffset] = useState(0);
  const [segment, setSegment] = useState("");
  const plan = useQuery({
    queryKey: ["buyer-plan", buyerId, dimension],
    queryFn: () =>
      buyerAnalysis<BuyerPlan>("generate_optimization_plan", buyerId, {
        dimension,
      }),
    staleTime: 60_000,
  });
  const traffic = useQuery({
    queryKey: ["buyer-inventory", buyerId, dimension, offset],
    queryFn: () =>
      buyerAnalysis<SegmentReport>("compare_placement_efficiency", buyerId, {
        dimension,
        offset,
      }),
    staleTime: 60_000,
  });
  const rows = traffic.data?.placements ?? [];
  return (
    <div className="space-y-4 border-t pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-semibold">Where requests turn into impressions</h4>
        <select
          aria-label="Inventory breakdown"
          className={control}
          value={dimension}
          onChange={(e) => {
            setDimension(e.target.value);
            setOffset(0);
            setSegment("");
          }}
        >
          <option value="geo">Countries</option>
          <option value="publisher">Publishers</option>
        </select>
      </div>
      <p className="text-xs text-gray-600">
        Select a row to model a change. QPS is total traffic. Missing evidence
        appears as —. Country and publisher totals overlap.
      </p>
      {traffic.isError ? (
        <p role="alert">Inventory unavailable.</p>
      ) : !traffic.data ? (
        <p>Loading traffic…</p>
      ) : !rows.length ? (
        <p>No eligible traffic.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full whitespace-nowrap text-right text-xs tabular-nums">
            <thead>
              <tr>
                {[
                  "Inventory",
                  "Spend",
                  "Days",
                  "QPS",
                  "Request share",
                  "Impression share",
                  "Imps / 1M",
                  "Spend / 1M",
                  "Qualified events",
                ].map((k) => (
                  <th key={k} className="p-2 first:text-left">
                    {k}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr
                  key={r.segment}
                  className={segment === r.segment ? "bg-blue-50" : "border-t"}
                >
                  <td className="p-2 text-left">
                    <button
                      className="text-primary-700 underline"
                      onClick={() => setSegment(r.segment)}
                    >
                      {r.label || r.segment}
                    </button>
                  </td>
                  {[
                    money(r.spend_micros, currency),
                    r.days_observed,
                    number(r.avg_qps),
                    pct(r.request_share_pct),
                    pct(r.impression_share_pct),
                    number(r.imp_per_million),
                    number(r.spend_per_million),
                    number(r.observed_qualified),
                  ].map((v, i) => (
                    <td key={i} className="p-2">
                      {v}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(traffic.data?.matches ?? 0) > 50 && (
        <div className="flex gap-3">
          <button
            disabled={!offset}
            onClick={() => {
              setOffset(offset - 50);
              setSegment("");
            }}
          >
            Previous
          </button>
          <button
            disabled={offset + 50 >= (traffic.data?.matches ?? 0)}
            onClick={() => {
              setOffset(offset + 50);
              setSegment("");
            }}
          >
            Next
          </button>
        </div>
      )}
      {segment && (
        <Simulator
          key={dimension + segment}
          {...{ segment, dimension, buyerId, currency, rows }}
        />
      )}
      {plan.isError && <p role="alert">Manager brief unavailable.</p>}
      {plan.data?.campaigns
        .filter((c) => c.event_type)
        .map((c) => (
          <p key={c.campaign_id}>
            <b>{c.name || c.campaign_id}</b> · {number(c.qualified)} qualified{" "}
            {c.event_type} events · CPA {number(c.observed_cpa)} vs target{" "}
            {c.target_cpa} · daily floor {c.min_daily_conversions} (
            {c.daily_floor_met == null
              ? "unverified"
              : c.daily_floor_met
                ? "met"
                : "at risk"}
            ) · ROAS {number(c.roas)}
          </p>
        ))}
      {plan.data && (
        <details>
          <summary className="cursor-pointer text-primary-700 font-medium">
            Campaign manager email · unsent
          </summary>
          <div className="flex gap-2 py-2">
            <strong>{plan.data.draft.subject}</strong>
            <CopyButton
              text={plan.data.draft.subject + "\n\n" + plan.data.draft.body}
            />
          </div>
          <p className="whitespace-pre-wrap break-words">
            {plan.data.draft.body}
          </p>
        </details>
      )}
    </div>
  );
}

function Simulator({
  buyerId,
  currency,
  dimension,
  segment,
  rows,
}: {
  buyerId: string;
  currency: string | null;
  dimension: string;
  segment: string;
  rows: SegmentReport["placements"];
}) {
  const [percent, setPercent] = useState("5");
  const [retain, setRetain] = useState("99");
  const [destination, setDestination] = useState("");
  const scenario = useQuery({
    queryKey: [
      "review-scenario",
      buyerId,
      dimension,
      segment,
      destination,
      percent,
      retain,
    ],
    enabled: false,
    retry: false,
    queryFn: () =>
      buyerAnalysis<TrafficScenario>(
        destination
          ? "simulate_inventory_reallocation"
          : "simulate_qps_reduction",
        buyerId,
        {
          dimension,
          segment,
          percent: Number(percent),
          retain_pct: Number(retain),
          ...(destination ? { destination } : {}),
        },
      ),
  });
  const result = scenario.data?.simulation;
  return (
    <div className="space-y-3 rounded-lg bg-gray-50 p-4">
      <strong>
        Read-only scenario ·{" "}
        {rows.find((r) => r.segment === segment)?.label || segment}
      </strong>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void scenario.refetch();
        }}
      >
        <label>
          Reduce by %
          <input
            className={control + " block w-24"}
            required
            type="number"
            min="0.01"
            max="100"
            step="0.01"
            value={percent}
            onChange={(e) => setPercent(e.target.value)}
          />
        </label>
        <label>
          Retain buyer spend and impressions %
          <input
            className={control + " block w-24"}
            type="number"
            required
            min="0.01"
            max="100"
            step="0.01"
            value={retain}
            onChange={(e) => setRetain(e.target.value)}
          />
        </label>
        <label>
          Replacement
          <select
            value={destination}
            onChange={(e) => setDestination(e.target.value)}
            className={control + " block max-w-48"}
          >
            <option value="">Release capacity</option>
            {rows
              .filter((r) => r.segment !== segment)
              .map((r) => (
                <option key={r.segment} value={r.segment}>
                  {r.label || r.segment}
                </option>
              ))}
          </select>
        </label>
        <button disabled={scenario.isFetching} className={action}>
          Simulate
        </button>
      </form>
      {scenario.isError && (
        <p role="alert">Could not model the selected inventory.</p>
      )}
      {result && (
        <>
          <p>
            {number(result.freed_qps)} QPS freed ·{" "}
            {number(result.impressions_at_risk)} impressions at risk ·{" "}
            {number(result.net_impressions)} net impressions ·{" "}
            {money(result.spend_at_risk_micros, currency)} spend at risk ·{" "}
            {money(result.net_spend_micros, currency)} net spend
          </p>
          <p>
            Buyer floors · {floor(result.proxy_floors_met)}. Campaign floors ·{" "}
            {floor(result.projected_floors_met)}.
          </p>
          {result.max_reduction_qps_at_both_floors != null && (
            <p>
              Modeled cut limit for spend and impressions ·{" "}
              {number(result.max_reduction_qps_at_both_floors)} QPS.
              {result.max_qps_with_modeled_campaign_floors != null
                ? ` Including campaign floors · ${number(result.max_qps_with_modeled_campaign_floors)} QPS.`
                : " Campaign limit unverified."}
            </p>
          )}
          {result.campaign_scenarios?.map((r) => (
            <p key={r.campaign_id}>
              {r.campaign_id} · {number(r.net_qualified_events)} net qualified
              events · lowest modeled day {number(r.projected_minimum)} vs daily
              floor {r.min_daily_conversions} · {floor(r.projected_floor_met)}
            </p>
          ))}
          <p className="text-xs text-gray-600">
            {result.assumptions} All changes require campaign-manager approval.
          </p>
        </>
      )}
    </div>
  );
}
