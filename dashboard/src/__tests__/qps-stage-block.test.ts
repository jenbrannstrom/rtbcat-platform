import { describe, expect, it } from "vitest";
import { blockChange, planBulkBlock } from "@/components/waste-analyzer/stage-block";
import type { ConfigDetail } from "@/lib/api";

const config = {
  config_id: "cfg-1",
  billing_id: "config1",
  display_name: "Config One",
  user_name: null,
  state: "ACTIVE",
  effective_sizes: ["300x250", "320x50"],
  included_sizes: ["300x250", "320x50"],
  effective_geos: [],
  excluded_geos: [],
  pending_changes: [],
} as unknown as ConfigDetail;

describe("QPS targeting actions", () => {
  it("adds to a denylist and removes from an allowlist without switching modes", () => {
    expect(blockChange(config, "publisher", "p").change_type).toBe("add_publisher");
    const allowed = { ...config, effective_publisher_targeting_mode: "INCLUSIVE",
      effective_publisher_targeting_values: ["p", "other"] };
    expect(blockChange(allowed, "publisher", "p").change_type).toBe("remove_publisher");
    expect(() => blockChange(allowed, "publisher", "absent")).toThrow();
  });
  it("never clears the final included size or removes an absent one", () => {
    expect(blockChange(config, "size", "320x50").change_type).toBe("remove_size");
    expect(() => blockChange({ ...config, effective_sizes: ["320x50"] }, "size", "320x50")).toThrow();
    expect(() => blockChange(config, "size", "1x1")).toThrow();
  });
  it("only stages country criterion IDs", () => {
    expect(() => blockChange(config, "geo", "US")).toThrow();
    expect(blockChange(config, "geo", "2840").change_type).toBe("add_excluded_geo");
  });
});

describe("planBulkBlock", () => {
  it("enforces size safety rails across active and suspended configs", () => {
    const configs = [
      { ...config, billing_id: "c1", user_name: "Eligible", effective_sizes: ["300x250", "320x50"] },
      { ...config, billing_id: "c2", user_name: "Suspended", state: "SUSPENDED", effective_sizes: ["300x250", "320x50"] },
      { ...config, billing_id: "c3", user_name: "Last Size", effective_sizes: ["320x50"] },
      { ...config, billing_id: "c4", user_name: "Not Targeted", effective_sizes: ["300x250"] },
      { ...config, billing_id: "c5", user_name: "All Sizes", effective_sizes: [] },
      {
        ...config,
        billing_id: "c6",
        user_name: "Already Pending",
        effective_sizes: ["300x250", "320x50"],
        pending_changes: [{ change_type: "remove_size", value: "320x50" }],
      },
    ] as unknown as ConfigDetail[];

    const plan = planBulkBlock(configs, "size", "320x50");
    expect(plan.stageable).toHaveLength(1);
    expect(plan.stageable[0]).toMatchObject({
      billing_id: "c1",
      change_type: "remove_size",
      field_name: "included_sizes",
      value: "320x50",
    });
    expect(plan.skipped).toHaveLength(5);
    expect(plan.skipped.find((s) => s.billing_id === "c2")?.reason).toMatch(/suspended/i);
    expect(plan.skipped.find((s) => s.billing_id === "c3")?.reason).toMatch(/last size/i);
    expect(plan.skipped.find((s) => s.billing_id === "c4")?.reason).toMatch(/outside/i);
    expect(plan.skipped.find((s) => s.billing_id === "c5")?.reason).toMatch(/all sizes/i);
    expect(plan.skipped.find((s) => s.billing_id === "c6")?.reason).toMatch(/pending/i);
  });

  it("enforces geo safety rails (skip already excluded, pending, and last included geo)", () => {
    const configs = [
      { ...config, billing_id: "g1", effective_geos: ["2840", "2826"], excluded_geos: [] },
      { ...config, billing_id: "g2", effective_geos: [], excluded_geos: [] },
      { ...config, billing_id: "g3", effective_geos: ["2840"], excluded_geos: [] },
      { ...config, billing_id: "g4", effective_geos: [], excluded_geos: ["2840"] },
      {
        ...config,
        billing_id: "g5",
        effective_geos: [],
        excluded_geos: [],
        pending_changes: [{ change_type: "add_excluded_geo", value: "2840" }],
      },
    ] as unknown as ConfigDetail[];

    const plan = planBulkBlock(configs, "geo", "2840");
    expect(plan.stageable.map((c) => [c.billing_id, c.change_type])).toEqual([
      ["g1", "remove_geo"],
      ["g2", "add_excluded_geo"],
    ]);
    expect(plan.skipped.map((s) => s.billing_id)).toEqual(["g3", "g4", "g5"]);
  });

  it("enforces publisher safety rails across INCLUSIVE and EXCLUSIVE configs", () => {
    const configs = [
      {
        ...config,
        billing_id: "p1",
        effective_publisher_targeting_mode: "EXCLUSIVE",
        effective_publisher_targeting_values: [],
      },
      {
        ...config,
        billing_id: "p2",
        effective_publisher_targeting_mode: "EXCLUSIVE",
        effective_publisher_targeting_values: ["pub-1"],
      },
      {
        ...config,
        billing_id: "p3",
        effective_publisher_targeting_mode: "INCLUSIVE",
        effective_publisher_targeting_values: ["pub-1", "pub-2"],
      },
      {
        ...config,
        billing_id: "p4",
        effective_publisher_targeting_mode: "INCLUSIVE",
        effective_publisher_targeting_values: ["pub-1"],
      },
      {
        ...config,
        billing_id: "p5",
        effective_publisher_targeting_mode: "INCLUSIVE",
        effective_publisher_targeting_values: ["pub-2"],
      },
    ] as unknown as ConfigDetail[];

    const plan = planBulkBlock(configs, "publisher", "pub-1");
    expect(plan.stageable.map((c) => [c.billing_id, c.change_type])).toEqual([
      ["p1", "add_publisher"],
      ["p3", "remove_publisher"],
    ]);
    expect(plan.skipped.map((s) => s.billing_id)).toEqual(["p2", "p4", "p5"]);
  });
});
