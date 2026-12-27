import { describe, expect, it } from "vitest";
import { trackingAdvice } from "@/components/rtb/buyer-analysis";

describe("conversion coverage", () => {
  it.each([
    ["no_recorded_activity", "test event"],
    ["activity_without_stored_events", "rejected events"],
    ["events_without_config_attribution", "billing and creative IDs"],
    ["check_attribution", "click IDs"],
    ["unavailable", "Verify coverage"],
  ])("gives a specific verification step for %s", (status, clue) => {
    expect(trackingAdvice(status)).toContain(clue);
  });

  it("does not show a feed warning for recorded exact matches", () => {
    expect(trackingAdvice("exact_matches_observed")).toBeNull();
  });
});
