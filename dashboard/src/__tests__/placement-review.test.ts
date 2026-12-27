import { describe, expect, it } from "vitest";
import type { ConfigInvestigation, SpendCreative } from "@/lib/api";
import { campaignAssessment } from "@/components/preview-modal/PlacementReview";
import { reviewBrief } from "@/components/rtb/spend-review";

const row: SpendCreative = {
  creative_id: "creative-1",
  campaign_id: "campaign-1",
  event_type: "purchase",
  target_cpa: 10,
  min_daily_conversions: 5,
  size: "360x754",
  canonical_size: "Non-Standard (360x754)",
  format: "HTML",
  spend_micros: 160000000,
  impressions: 254000,
  reached: 7600000,
  daily_spend_micros: 22857143,
  config_spend_micros: 400000000,
  creative_count: 4,
  share_pct: 40,
  delivery_pct: 3.3,
  avg_cpm_micros: 630000,
  peer_count: 0,
  peer_cpm_micros: null,
  days_observed: 7,
  latest_date: "2026-08-07",
  review_size_coverage: true,
};

const data: ConfigInvestigation = {
  buyer_id: "1",
  billing_id: "2",
  reporting_days: 7,
  currency: "USD",
  period: { start_date: "2026-08-01", end_date: "2026-08-07", days: 7 },
  creatives: [row],
  publisher: [{ name: "publisher-1", publisher_name: "Example", spend_micros: 3000000 }],
  funnel: null,
  warnings: [],
  provenance: { allocation: { allocation_status: "reconciled" } },
  campaign: { spend_micros: 180000000, events: 36, event_days: 7, lowest_daily_events: 4 },
};

describe("campaign review", () => {
  it("protects conversion volume even when cost is low", () => {
    expect(campaignAssessment(data, row)).toContain("Below the volume floor");
    expect(campaignAssessment(data, { ...row, min_daily_conversions: 4 })).toContain("Both targets met");
    expect(campaignAssessment(data, { ...row, target_cpa: 4, min_daily_conversions: 4 })).toContain(
      "lower-cost",
    );
  });

  it("does not recommend expansion using missing, partial or unreconciled outcomes", () => {
    for (const partial of [
      { campaign: undefined },
      { campaign: { ...data.campaign!, event_days: 6 } },
      { reporting_days: 6 },
      { provenance: { allocation: { allocation_status: "non_reconciling" } } },
    ]) {
      expect(campaignAssessment({ ...data, ...partial }, row)).toContain("Insufficient evidence");
    }
  });

  it("drafts a scoped size test and requests approval", () => {
    const brief = reviewBrief(data, "PHL", row);
    expect(brief).toContain("PHL (2)");
    expect(brief).toContain("7/7 reporting days");
    expect(brief).toContain("Campaign campaign-1");
    expect(brief).toContain("5 conversions/day");
    expect(brief).toContain("test an additional size");
    expect(brief).toContain("explicit approval");
    expect(brief).toContain("Config-wide publisher · Example");
  });
});
