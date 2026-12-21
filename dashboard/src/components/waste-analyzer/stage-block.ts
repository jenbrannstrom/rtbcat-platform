import type { ConfigDetail } from "@/lib/api";

export type BlockKind = "size" | "geo" | "publisher";

export interface PendingChangeInput {
  billing_id: string;
  change_type: string;
  field_name: string;
  value: string;
  reason: string;
}

export interface BulkBlockSkip {
  billing_id: string;
  name: string;
  reason: string;
}

export interface BulkBlockPlan {
  stageable: PendingChangeInput[];
  skipped: BulkBlockSkip[];
}

export function blockChange(config: ConfigDetail, kind: BlockKind, value: string): PendingChangeInput {
  if (!value.trim()) throw new Error("Missing targeting value.");
  const base = { billing_id: config.billing_id, value, reason: `QPS review · ${kind} ${value}` };
  if (kind === "size") {
    const sizes = config.effective_sizes ?? config.included_sizes;
    if (!sizes.length) throw new Error("This config accepts all sizes. Define an include list on Home first.");
    if (!sizes.includes(value)) throw new Error("This size is already outside the include list.");
    if (sizes.length === 1) throw new Error("Removing the last size could allow all sizes.");
    return { ...base, change_type: "remove_size", field_name: "included_sizes" };
  }
  if (kind === "geo") {
    if (!/^\d+$/.test(value)) throw new Error("A Google country ID is required.");
    if (config.excluded_geos.includes(value) || config.pending_changes.some(
      c => c.change_type === "add_excluded_geo" && c.value === value
    )) throw new Error("This country is already excluded or pending exclusion.");
    if (config.effective_geos.includes(value)) {
      if (config.effective_geos.length === 1) throw new Error("Review the only included country on Home.");
      return { ...base, change_type: "remove_geo", field_name: "included_geos" };
    }
    return { ...base, change_type: "add_excluded_geo", field_name: "excluded_geos" };
  }
  const mode = config.effective_publisher_targeting_mode || config.publisher_targeting_mode || "EXCLUSIVE";
  const values = config.effective_publisher_targeting_values ?? config.publisher_targeting_values ?? [];
  if (mode !== "INCLUSIVE" && mode !== "EXCLUSIVE") throw new Error("Unknown publisher mode.");
  const inclusive = mode === "INCLUSIVE";
  if (inclusive !== values.includes(value)) throw new Error("Publisher is already outside this config’s targeting.");
  if (inclusive && values.length === 1) throw new Error("Review the only included publisher on Home.");
  return { ...base, change_type: inclusive ? "remove_publisher" : "add_publisher", field_name: "publisher_targeting" };
}

export function planBulkBlock(
  configs: ConfigDetail[],
  kind: BlockKind,
  value: string,
): BulkBlockPlan {
  const stageable: PendingChangeInput[] = [];
  const skipped: BulkBlockSkip[] = [];

  for (const config of configs) {
    const billingId = config.billing_id || "";
    const name = config.user_name || config.display_name || config.config_id || billingId || "Unknown config";

    if (!billingId || billingId.toLowerCase() === "unknown") {
      skipped.push({ billing_id: billingId, name, reason: "Invalid billing ID." });
      continue;
    }

    if ((config.state || "").toUpperCase() === "SUSPENDED") {
      skipped.push({ billing_id: billingId, name, reason: "Config is suspended." });
      continue;
    }

    try {
      const change = blockChange(config, kind, value);
      const alreadyPending = (config.pending_changes ?? []).some(
        (pending) =>
          pending.change_type === change.change_type && pending.value === change.value,
      );
      if (alreadyPending) {
        skipped.push({
          billing_id: billingId,
          name,
          reason: "Already staged as a pending change.",
        });
        continue;
      }
      stageable.push(change);
    } catch (error) {
      skipped.push({
        billing_id: billingId,
        name,
        reason: error instanceof Error ? error.message : String(error),
      });
    }
  }

  return { stageable, skipped };
}
