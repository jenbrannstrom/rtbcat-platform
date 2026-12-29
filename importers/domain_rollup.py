"""Domain rollup: deduplicated domain aggregation + top-N + __OTHER__ for web_domain_daily.

Combines repeated publisher_domain rows within each
(metric_date, buyer_account_id, billing_id, country, inventory_type) scope
BEFORE ranking, preserves unknown (None) metrics using completeness-preserving
sums, clears publisher_id when multiple distinct publishers share a domain,
and marks remainder rows with is_remainder=True.
"""

from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from typing import Any, Optional

DOMAIN_TOP_N = int(os.getenv("CATSCAN_DOMAIN_TOP_N", "200"))


def _completeness_sum(rows: list[dict[str, Any]], key: str) -> Optional[int]:
    """Sum integer metric only when every row in the group has a non-None value."""
    values = [r.get(key) for r in rows]
    if not values or any(v is None for v in values):
        return None
    return sum(int(v) for v in values)


def _merge_publisher_ids(rows: list[dict[str, Any]]) -> tuple[Optional[str], int]:
    """Resolve publisher_id across merged rows.

    Returns (publisher_id, publisher_count):
    - 1 distinct non-empty publisher_id -> (that id, 1)
    - >1 distinct non-empty publisher_ids -> (None, count)
    - 0 distinct non-empty publisher_ids -> ("", 0)
    """
    distinct = sorted(
        {
            str(r.get("publisher_id")).strip()
            for r in rows
            if r.get("publisher_id") is not None and str(r.get("publisher_id")).strip() != ""
        }
    )
    if len(distinct) == 1:
        return distinct[0], 1
    if len(distinct) > 1:
        return None, len(distinct)
    return "", 0


def _domain_row_hash(row: dict[str, Any]) -> str:
    keys = [
        str(row.get("metric_date", "")),
        str(row.get("buyer_account_id", "")),
        str(row.get("billing_id", "")),
        str(row.get("country", "")),
        str(row.get("inventory_type", "")),
        str(row.get("publisher_domain", "")),
    ]
    return hashlib.md5("|".join(keys).encode("utf-8")).hexdigest()


def _combine_rows(rows: list[dict[str, Any]], *, publisher_domain: str, is_remainder: bool) -> dict[str, Any]:
    merged = dict(rows[0])
    merged["publisher_domain"] = publisher_domain
    pub_id, pub_count = _merge_publisher_ids(rows)
    merged["publisher_id"] = pub_id
    merged["publisher_count"] = pub_count if pub_count > 0 else 1
    merged["is_remainder"] = is_remainder
    merged["impressions"] = _completeness_sum(rows, "impressions")
    merged["reached_queries"] = _completeness_sum(rows, "reached_queries")
    merged["spend_micros"] = _completeness_sum(rows, "spend_micros")
    merged["row_hash"] = _domain_row_hash(merged)
    return merged


def rollup_domains(rows: list[dict], top_n: int = DOMAIN_TOP_N) -> list[dict]:
    """Per (metric_date, buyer_account_id, billing_id, country, inventory_type),
    combine repeated domains first, keep top N domains by ranking metric, and
    aggregate any remainder into a single __OTHER__ row (is_remainder=True).

    Ranking metric: impressions if any row in the group has impressions > 0,
    else fall back to spend_micros.
    """
    if not rows:
        return []

    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        key = (
            row.get("metric_date", ""),
            row.get("buyer_account_id", ""),
            row.get("billing_id", ""),
            row.get("country", ""),
            row.get("inventory_type", ""),
        )
        groups[key].append(row)

    result: list[dict] = []

    for _group_key, group_rows in groups.items():
        # Step 1: Combine repeated publisher_domain rows BEFORE ranking (7 + 23 = 30)
        by_domain: dict[str, list[dict]] = defaultdict(list)
        for row in group_rows:
            domain = row.get("publisher_domain") or "__NO_DOMAIN__"
            by_domain[domain].append(row)

        combined_rows = [
            _combine_rows(domain_rows, publisher_domain=domain, is_remainder=False)
            for domain, domain_rows in by_domain.items()
        ]

        if len(combined_rows) <= top_n:
            result.extend(combined_rows)
            continue

        # Step 2: Determine ranking metric: impressions if any > 0, else spend_micros
        has_impressions = any(
            (row.get("impressions") or 0) > 0 for row in combined_rows
        )
        rank_key = "impressions" if has_impressions else "spend_micros"

        # Deterministic descending sort by ranking metric, tie-broken by publisher_domain
        sorted_rows = sorted(
            combined_rows,
            key=lambda r: (-(r.get(rank_key) or 0), str(r.get("publisher_domain", ""))),
        )

        top_rows = sorted_rows[:top_n]
        remainder = sorted_rows[top_n:]

        result.extend(top_rows)
        result.append(
            _combine_rows(remainder, publisher_domain="__OTHER__", is_remainder=True)
        )

    return result
