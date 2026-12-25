type CampaignMembership = {
  id: string;
  creative_ids: readonly (string | number)[];
};

/** Group the original payload by its first campaign owner, in selection order. */
export function groupCreativeIdsBySource<T extends string | number>(
  campaigns: readonly CampaignMembership[],
  idsToMove: readonly T[],
): Map<string, T[]> {
  const groups = new Map<string, T[]>();
  if (idsToMove.length === 0) return groups;

  // Keep the original native map/includes lookup for a single drag. A full
  // index or a JavaScript predicate can cost more on interpreter-only devices.
  if (idsToMove.length === 1) {
    const id = idsToMove[0];
    const key = String(id);
    let source = 'unassigned';
    for (const campaign of campaigns) {
      if (campaign.creative_ids.map(String).includes(key)) {
        source = campaign.id;
        break;
      }
    }
    groups.set(source, [id]);
    return groups;
  }

  // Track only selected IDs: O(selection) space rather than O(account) space.
  // Deleting a resolved key preserves the first owner for duplicate membership.
  const remaining = new Set(idsToMove.map(String));
  const sources = new Map<string, string>();
  scan: for (const campaign of campaigns) {
    for (const creativeId of campaign.creative_ids) {
      const key = String(creativeId);
      if (remaining.delete(key)) {
        sources.set(key, campaign.id);
        if (remaining.size === 0) break scan;
      }
    }
  }

  // Revisit the payload so group order, repeated IDs and their types stay intact.
  for (const id of idsToMove) {
    const source = sources.get(String(id)) ?? 'unassigned';
    const group = groups.get(source);
    if (group) group.push(id);
    else groups.set(source, [id]);
  }
  return groups;
}
