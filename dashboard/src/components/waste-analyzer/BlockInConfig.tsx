"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAccount } from "@/contexts/account-context";
import { createPendingChange, getPretargetingConfigDetail, getPretargetingConfigs, searchGeoTargets } from "@/lib/api";
import { blockChange, planBulkBlock, type BlockKind, type BulkBlockPlan } from "./stage-block";

export function BlockInConfig({ kind, value }: { kind: BlockKind; value: string }) {
  const [open, setOpen] = useState(false);
  const { selectedBuyerId } = useAccount();
  if (!selectedBuyerId) return null;
  return open ? (
    <ConfigSelector key={selectedBuyerId} buyer={selectedBuyerId} kind={kind} value={value} close={() => setOpen(false)} />
  ) : (
    <button type="button" onClick={() => setOpen(true)} className="whitespace-nowrap text-xs font-medium text-blue-700 hover:underline">
      {kind === "geo" ? "Exclude in Config…" : "Block in Config…"}
    </button>
  );
}

async function resolveTargetValue(kind: BlockKind, value: string): Promise<string> {
  if (kind !== "geo") return value;
  const countries = await searchGeoTargets(value, { type: "country", limit: 50 });
  const matches = countries.filter(
    (c) =>
      c.type === "country" &&
      [c.country_code, c.country_name, c.geo_id].some(
        (v) => v?.toUpperCase() === value.toUpperCase(),
      ),
  );
  if (matches.length !== 1) throw new Error("No unique Google country match. Review on Home.");
  return matches[0].geo_id;
}

function summarizeSkipReasons(skipped: BulkBlockPlan["skipped"]): string {
  const uniqueReasons = Array.from(
    new Set(skipped.map((s) => s.reason.replace(/\.$/, ""))),
  );
  return uniqueReasons.slice(0, 2).join("; ");
}

function ConfigSelector({ buyer, kind, value, close }: {
  buyer: string; kind: BlockKind; value: string; close: () => void;
}) {
  const client = useQueryClient();
  const [bulkPreview, setBulkPreview] = useState<BulkBlockPlan | null>(null);
  const configs = useQuery({
    queryKey: ["pretargeting-configs", buyer],
    queryFn: () => getPretargetingConfigs({ buyer_id: buyer }),
  });

  const validConfigs = (configs.data ?? []).filter(
    (c) => c.billing_id && c.billing_id.toLowerCase() !== "unknown",
  );

  const stage = useMutation({
    mutationFn: async (billingId: string) => {
      const detail = await getPretargetingConfigDetail(billingId);
      if (detail.billing_id !== billingId) throw new Error("Config changed. Refresh and try again.");
      const target = await resolveTargetValue(kind, value);
      await createPendingChange(blockChange(detail, kind, target));
      return billingId;
    },
    onSuccess: (id) => {
      client.invalidateQueries({ queryKey: ["pretargeting-detail", id] });
      client.invalidateQueries({ queryKey: ["pretargeting-configs", buyer] });
      client.invalidateQueries({ queryKey: ["pending-changes"] });
    },
  });

  const previewBulk = useMutation({
    mutationFn: async () => {
      if (!validConfigs.length) throw new Error("No configs for this seat.");
      const suspendedSkips = validConfigs
        .filter((c) => (c.state || "").toUpperCase() === "SUSPENDED")
        .map((c) => ({
          billing_id: c.billing_id!,
          name: c.user_name || c.display_name || c.config_id || c.billing_id!,
          reason: "Config is suspended.",
        }));
      const activeConfigs = validConfigs.filter(
        (c) => (c.state || "").toUpperCase() !== "SUSPENDED",
      );
      if (!activeConfigs.length) {
        return { stageable: [], skipped: suspendedSkips } satisfies BulkBlockPlan;
      }
      const target = await resolveTargetValue(kind, value);
      const details = await Promise.all(
        activeConfigs.map((c) => getPretargetingConfigDetail(c.billing_id!)),
      );
      const plan = planBulkBlock(details, kind, target);
      return {
        stageable: plan.stageable,
        skipped: [...suspendedSkips, ...plan.skipped],
      } satisfies BulkBlockPlan;
    },
    onSuccess: (plan) => {
      setBulkPreview(plan);
    },
  });

  const applyBulk = useMutation({
    mutationFn: async (plan: BulkBlockPlan) => {
      for (const change of plan.stageable) {
        await createPendingChange(change);
      }
      return plan.stageable.map((c) => c.billing_id);
    },
    onSuccess: (ids) => {
      setBulkPreview(null);
      for (const id of ids) {
        client.invalidateQueries({ queryKey: ["pretargeting-detail", id] });
      }
      client.invalidateQueries({ queryKey: ["pretargeting-configs", buyer] });
      client.invalidateQueries({ queryKey: ["pending-changes"] });
    },
  });

  const busy = configs.isLoading || stage.isPending || previewBulk.isPending || applyBulk.isPending;
  const activeError = configs.error || stage.error || previewBulk.error || applyBulk.error;

  return (
    <div className="text-xs max-w-64 ml-auto space-y-1.5 text-left">
      {stage.isSuccess ? (
        <p role="status" className="text-green-700">Staged for {stage.data}. Review on Home.</p>
      ) : applyBulk.isSuccess ? (
        <p role="status" className="text-green-700">
          Staged across {applyBulk.data.length} config{applyBulk.data.length === 1 ? "" : "s"}. Review on Home.
        </p>
      ) : bulkPreview ? (
        <div className="rounded border border-blue-200 bg-blue-50/70 p-2 space-y-1.5">
          {bulkPreview.stageable.length > 0 ? (
            <>
              <p className="text-gray-800">
                Will stage on <strong>{bulkPreview.stageable.length}</strong> config{bulkPreview.stageable.length === 1 ? "" : "s"}
                {bulkPreview.skipped.length > 0 && (
                  <> (skipping {bulkPreview.skipped.length}: {summarizeSkipReasons(bulkPreview.skipped)})</>
                )}
              </p>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={applyBulk.isPending}
                  onClick={() => applyBulk.mutate(bulkPreview)}
                  className="rounded bg-blue-600 px-2 py-0.5 font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                >
                  {applyBulk.isPending ? "Staging…" : "Confirm"}
                </button>
                <button
                  type="button"
                  disabled={applyBulk.isPending}
                  onClick={() => setBulkPreview(null)}
                  className="text-gray-600 underline"
                >
                  Cancel
                </button>
              </div>
            </>
          ) : (
            <>
              <p className="text-gray-700">
                No eligible active configs to stage
                {bulkPreview.skipped.length > 0 && (
                  <> (skipped {bulkPreview.skipped.length}: {summarizeSkipReasons(bulkPreview.skipped)})</>
                )}
                .
              </p>
              <button
                type="button"
                onClick={() => setBulkPreview(null)}
                className="text-gray-600 underline"
              >
                Back
              </button>
            </>
          )}
        </div>
      ) : (
        <>
          <select aria-label={`Stage ${kind} block for ${value}`} className="w-full border rounded p-1"
            disabled={busy} value=""
            onChange={event => stage.mutate(event.target.value)}>
            <option value="" disabled>{configs.isLoading ? "Loading…" : "Stage for config…"}</option>
            {validConfigs.map(c =>
              <option key={c.billing_id} value={c.billing_id!}>
                {c.user_name || c.display_name || c.config_id} · {c.billing_id}
              </option>)}
          </select>
          {validConfigs.length > 0 && (
            <button
              type="button"
              disabled={busy}
              onClick={() => previewBulk.mutate()}
              className="block text-left font-medium text-blue-700 hover:underline disabled:opacity-50"
            >
              {previewBulk.isPending ? "Checking active configs…" : "Block across all eligible active configs…"}
            </button>
          )}
        </>
      )}
      {activeError && <p role="alert" className="text-red-700">{activeError.message}</p>}
      {configs.data?.length === 0 && <p>No configs for this seat.</p>}
      <button type="button" disabled={busy} onClick={close} className="underline">Close</button>
    </div>
  );
}
