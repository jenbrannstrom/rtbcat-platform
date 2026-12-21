import { describe, expect, it } from "vitest";
import { blockChange } from "@/components/waste-analyzer/stage-block";
import type { ConfigDetail } from "@/lib/api";

const config = {
  billing_id: "config1", effective_sizes: ["300x250", "320x50"],
  effective_geos: [], excluded_geos: [], pending_changes: [],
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
