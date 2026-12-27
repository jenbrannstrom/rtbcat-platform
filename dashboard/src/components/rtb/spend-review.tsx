"use client";

import { useState } from "react";
import { Mail } from "lucide-react";
import type { ConfigInvestigation, SpendCreative } from "@/lib/api";
import { CopyButton } from "@/components/preview-modal/SharedComponents";

export function money(micros: number | null, currency?: string | null) {
  if (micros == null) return "—";
  const amount = micros / 1e6;
  if (!currency || !/^[A-Z]{3}$/.test(currency)) return amount.toFixed(2);
  return amount.toLocaleString(undefined, {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function pct(n?: number | null) {
  return n == null ? "—" : n.toFixed(1) + "%";
}

export function reviewBrief(data: ConfigInvestigation, name: string, selected?: SpendCreative) {
  const { period, currency, funnel, creatives, apps, outcomes } = data;
  const rows = selected ? [selected] : creatives.slice(0, 6);
  const goals = Array.from(new Map(rows.filter((r) => r.event_type).map((r) => [r.campaign_id, r])).values());
  const cash = (value: number | null) => money(value, currency);
  return [
    `Please review delivery for ${name} (${data.billing_id}), buyer ${data.buyer_id}.`,
    `${period.start_date} to ${period.end_date} · ${currency || "buyer currency"} · allocated spend · ${data.reporting_days}/${period.days} reporting days`,
    ...data.warnings,
    funnel &&
      `Delivery ${pct(funnel.delivery_pct)} vs buyer ${pct(funnel.buyer_delivery_pct)}. The ${funnel.delivery_gap_per_second.toFixed(1)}/s delivery gap does not estimate recoverable QPS.`,
    "",
    ...rows.map(
      (r) =>
        `${r.creative_id} · ${cash(r.spend_micros)} total · ${cash(r.daily_spend_micros)}/day reported · ${r.canonical_size || r.size || "Size unavailable"} · ${r.impressions.toLocaleString()} impressions · ${pct(r.delivery_pct)} delivery`,
    ),
    rows.some((r) => r.review_size_coverage)
      ? "Can we test an additional size on inventory you already buy? Keep the current creative running and protect qualified conversion volume."
      : null,
    ...goals.map(
      (r) =>
        `Campaign ${r.campaign_id} · ${r.event_type} · target CPA ${cash(Number(r.target_cpa) * 1e6)} · floor ${r.min_daily_conversions} conversions/day`,
    ),
    ...(data.publisher || []).slice(0, 3).map(
      p => `Config-wide publisher · ${p.publisher_name || p.name} · ${cash(p.spend_micros)}`,
    ),
    ...(apps || []).slice(0, 3).map((a) => `Observed app · ${a.app_name} · ${cash(a.spend_micros)}`),
    data.campaign?.events
      ? `Campaign-wide · ${data.campaign.events} qualifying events over ${data.campaign.event_days} reporting days · lowest reported day ${data.campaign.lowest_daily_events}.`
      : null,
    ...(data.qualifying_placements || [])
      .slice(0, 3)
      .map(
        (p) =>
          `Reported ${selected?.event_type} · ${[p.publisher_id, p.app_id, p.country].filter(Boolean).join(" / ")} · ${p.events} events`,
      ),
    ...(outcomes || [])
      .slice(0, 5)
      .map((o) => `${o.source_type} · ${o.events} ${o.event_type} events (attribution may be estimated)`),
    "",
    "Does this spend reflect your preferred inventory? Which placements should we protect or test for more delivery?",
    "Please confirm the qualifying event, attribution window, target CPA, minimum conversion volume and budget. Can you share AppsFlyer or server-to-server outcomes?",
    "No changes have been made. All targeting and QPS changes require your explicit approval.",
  ]
    .filter((line) => line != null)
    .join("\n");
}

export function ManagerBrief({
  data,
  name,
  selected,
}: {
  data: ConfigInvestigation;
  name: string;
  selected?: SpendCreative;
}) {
  const [open, setOpen] = useState(false);
  const brief = reviewBrief(data, name, selected);
  const subject = encodeURIComponent(`Placement review · ${name}`.replace(/[\r\n]/g, ""));
  return (
    <div className="text-xs">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="inline-flex items-center gap-1.5 rounded-md border bg-white px-3 py-2 font-medium text-blue-700 hover:bg-blue-50"
      >
        <Mail className="h-4 w-4" /> Campaign manager brief
      </button>
      {open && (
        <div className="mt-2 rounded-md border bg-white p-3">
          <p className="whitespace-pre-line break-words leading-relaxed">{brief}</p>
          <div className="mt-3 flex items-center gap-2">
            <a
              className="font-medium text-blue-700 underline"
              href={`mailto:?subject=${subject}&body=${encodeURIComponent(brief)}`}
            >
              Open email draft
            </a>
            <CopyButton text={brief} />
          </div>
        </div>
      )}
    </div>
  );
}

export function SpendReview({
  data,
  name,
  onSelect,
}: {
  data: ConfigInvestigation;
  name: string;
  onSelect: (row: SpendCreative) => void;
}) {
  const { funnel, creatives, period, currency } = data;
  const top = creatives[0];
  const sizeChecks = creatives.filter((r) => r.review_size_coverage);
  const cash = (n: number) => money(n, currency);
  return (
    <section className="mb-3 rounded-lg border bg-white p-4 text-sm text-gray-700">
      <div className="flex flex-wrap items-baseline justify-between gap-1">
        <h2 className="font-semibold text-gray-900">{name} · Spend and delivery</h2>
        <span className="text-xs text-gray-500">
          {period.start_date} – {period.end_date} · {data.reporting_days}/{period.days} reporting days ·{" "}
          {currency || "Buyer currency"}
        </span>
      </div>
      <div className="my-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          ["Allocated spend", top ? cash(top.config_spend_micros) : "—"],
          [
            "Per reporting day",
            top && data.reporting_days ? cash(top.config_spend_micros / data.reporting_days) : "—",
          ],
          [
            "Delivery / buyer",
            funnel ? pct(funnel.delivery_pct) + " / " + pct(funnel.buyer_delivery_pct) : "—",
          ],
          ["Delivery gap", funnel ? funnel.delivery_gap_per_second.toFixed(1) + "/s" : "—"],
        ].map(([label, value]) => (
          <div key={label}>
            <div className="text-xs text-gray-500">{label}</div>
            <strong className="text-lg font-semibold tabular-nums text-gray-900">{value}</strong>
          </div>
        ))}
      </div>
      {funnel && (
        <p className="text-xs">
          Delivery is impressions divided by reached queries. The gap of{" "}
          {funnel.delivery_gap_per_day.toLocaleString()} per day does not measure recoverable endpoint QPS.
        </p>
      )}
      {data.warnings.map((w) => (
        <p key={w} className="mt-1 text-xs text-amber-800">
          {w}
        </p>
      ))}
      {top && (
        <div className="mt-3 border-t pt-3">
          <p className="mb-2">
            Start with the highest spend. Confirm which placements deliver qualified conversions before
            changing traffic.
          </p>
          <div className="mb-3 flex flex-wrap gap-2">
            {creatives.slice(0, 3).map((r, i) => (
              <button
                key={r.creative_id}
                type="button"
                onClick={() => onSelect(r)}
                title={r.creative_id}
                className="rounded-md bg-blue-50 px-2.5 py-2 text-xs text-blue-800 hover:bg-blue-100"
              >
                #{i + 1} · {r.creative_id.slice(0, 6)}…{r.creative_id.slice(-5)} ·{" "}
                <b>{cash(r.spend_micros)}</b> · {pct(r.share_pct)} of spend →
              </button>
            ))}
          </div>
          {sizeChecks.length > 0 && (
            <div className="mb-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
              <b>Check size coverage</b> · {cash(sizeChecks.reduce((sum, r) => sum + r.spend_micros, 0))} on
              non-standard sizes with below-average config delivery.
              <div className="my-1 flex flex-wrap gap-3">
                {sizeChecks.slice(0, 3).map((r) => (
                  <button key={r.creative_id} className="font-semibold underline" onClick={() => onSelect(r)}>
                    {r.canonical_size} · {cash(r.spend_micros)} · {pct(r.delivery_pct)} delivery
                  </button>
                ))}
              </div>
              Ask about testing another size alongside the original. Confirm conversion quality, CPA and
              volume before moving traffic.
            </div>
          )}
          <ManagerBrief data={data} name={name} />
        </div>
      )}
    </section>
  );
}
