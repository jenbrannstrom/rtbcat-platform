import { afterEach, describe, expect, it, vi } from "vitest";
import { buildNavTree, readLabel, resolveActiveNav } from "@/lib/nav-tree";
import { isBuyerScopedPath, splitBuyerPath, toBuyerScopedPath } from "@/lib/buyer-routes";
import { getBidFilteringAnalysis } from "@/lib/api/bid-filtering";
import { en } from "@/lib/i18n";

const readOnly = { restricted: false, hasSeatAdminAccess: false, isSudo: false };

describe("bid-filtering route & nav registration", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("registers /qps/bid-filtering under optimize with buyer scoping", () => {
    const groups = buildNavTree(readOnly);
    const optimize = groups.find((g) => g.key === "optimize");
    expect(optimize).toBeDefined();

    const item = optimize?.items.find((i) => i.key === "bidFilteringQps");
    expect(item?.kind).toBe("leaf");
    if (item && item.kind === "leaf") {
      expect(item.href).toBe("/qps/bid-filtering");
      expect(item.buyerScoped).toBe(true);
      expect(readLabel(en, item.labelKey)).toBe("Bid Filtering");
    }

    expect(resolveActiveNav("/qps/bid-filtering", groups)).toEqual({
      itemKey: "bidFilteringQps",
      parentKey: null,
      groupKey: "optimize",
    });
  });

  it("treats /qps/bid-filtering as buyer-scoped", () => {
    expect(isBuyerScopedPath("/qps/bid-filtering")).toBe(true);
    expect(toBuyerScopedPath("/qps/bid-filtering", "42")).toBe("/42/qps/bid-filtering");
    expect(splitBuyerPath("/42/qps/bid-filtering")).toEqual({
      buyerIdInPath: "42",
      hasBuyerPrefix: true,
      pathWithoutBuyer: "/qps/bid-filtering",
    });
  });

  it("calls /api/analytics/bid-filtering with days and buyer_id params", async () => {
    const mockPayload = {
      period_days: 14,
      buyer_id: "42",
      bidder_id: null,
      total_bids_filtered: 1200,
      total_opportunity_cost_usd: 45.5,
      filtering_reasons: [],
      count: 0,
    };

    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => mockPayload,
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await getBidFilteringAnalysis({ days: 14, buyer_id: "42" });
    expect(res).toEqual(mockPayload);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/analytics/bid-filtering?days=14&buyer_id=42");
  });
});
