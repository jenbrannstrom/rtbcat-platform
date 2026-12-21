"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAccount } from "@/contexts/account-context";
import { createPendingChange, getPretargetingConfigDetail, getPretargetingConfigs, searchGeoTargets } from "@/lib/api";
import { blockChange, type BlockKind } from "./stage-block";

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

function ConfigSelector({ buyer, kind, value, close }: {
  buyer: string; kind: BlockKind; value: string; close: () => void;
}) {
  const client = useQueryClient();
  const configs = useQuery({
    queryKey: ["pretargeting-configs", buyer],
    queryFn: () => getPretargetingConfigs({ buyer_id: buyer }),
  });
  const stage = useMutation({
    mutationFn: async (billingId: string) => {
      const detail = await getPretargetingConfigDetail(billingId);
      if (detail.billing_id !== billingId) throw new Error("Config changed. Refresh and try again.");
      let target = value;
      if (kind === "geo") {
        const countries = await searchGeoTargets(value, { type: "country", limit: 50 });
        const matches = countries.filter(c => c.type === "country" &&
          [c.country_code, c.country_name, c.geo_id].some(v => v?.toUpperCase() === value.toUpperCase()));
        if (matches.length !== 1) throw new Error("No unique Google country match. Review on Home.");
        target = matches[0].geo_id;
      }
      await createPendingChange(blockChange(detail, kind, target));
      return billingId;
    },
    onSuccess: (id) => {
      client.invalidateQueries({ queryKey: ["pretargeting-detail", id] });
      client.invalidateQueries({ queryKey: ["pretargeting-configs", buyer] });
      client.invalidateQueries({ queryKey: ["pending-changes"] });
    },
  });
  return (
    <div className="text-xs max-w-60 ml-auto space-y-1 text-left">
      {stage.isSuccess ? <p role="status" className="text-green-700">Staged for {stage.data}. Review on Home.</p> : (
        <select aria-label={`Stage ${kind} block for ${value}`} className="w-full border rounded p-1"
          disabled={configs.isLoading || stage.isPending} value=""
          onChange={event => stage.mutate(event.target.value)}>
          <option value="" disabled>{configs.isLoading ? "Loading…" : "Stage for config…"}</option>
          {configs.data?.filter(c => c.billing_id && c.billing_id.toLowerCase() !== "unknown").map(c =>
            <option key={c.billing_id} value={c.billing_id!}>
              {c.user_name || c.display_name || c.config_id} · {c.billing_id}
            </option>)}
        </select>
      )}
      {(configs.error || stage.error) && <p role="alert" className="text-red-700">{(configs.error || stage.error)?.message}</p>}
      {configs.data?.length === 0 && <p>No configs for this seat.</p>}
      <button type="button" disabled={stage.isPending} onClick={close} className="underline">Close</button>
    </div>
  );
}
