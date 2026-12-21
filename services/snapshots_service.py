"""Business logic for pretargeting snapshots and comparisons."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import copy
import json
import logging
import time
from typing import Any

from storage.postgres_repositories.comparisons_repo import ComparisonsRepository
from storage.postgres_repositories.performance_repo import PerformanceRepository
from storage.postgres_repositories.pretargeting_repo import PretargetingRepository
from storage.postgres_repositories.snapshots_repo import SnapshotsRepository
from utils.list_payloads import parse_list_payload

logger = logging.getLogger(__name__)


class SnapshotsService:
    """Service layer for snapshot and comparison workflows."""

    _LIST_CACHE_TTL_SECONDS = 15.0
    _SNAPSHOTS_LIST_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
    _COMPARISONS_LIST_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def __init__(
        self,
        snapshots_repo: SnapshotsRepository | None = None,
        pretargeting_repo: PretargetingRepository | None = None,
        performance_repo: PerformanceRepository | None = None,
        comparisons_repo: ComparisonsRepository | None = None,
    ) -> None:
        self._snapshots = snapshots_repo or SnapshotsRepository()
        self._pretargeting = pretargeting_repo or PretargetingRepository()
        self._performance = performance_repo or PerformanceRepository()
        self._comparisons = comparisons_repo or ComparisonsRepository()

    @classmethod
    def clear_caches(cls) -> None:
        cls._SNAPSHOTS_LIST_CACHE.clear()
        cls._COMPARISONS_LIST_CACHE.clear()

    @staticmethod
    def _snapshots_list_cache_key(
        billing_id: str | None,
        limit: int,
    ) -> str:
        return f"billing:{billing_id or '__all__'}:limit:{limit}"

    @staticmethod
    def _comparisons_list_cache_key(
        billing_id: str | None,
        status: str | None,
        limit: int,
    ) -> str:
        return (
            f"billing:{billing_id or '__all__'}:"
            f"status:{status or '__all__'}:"
            f"limit:{limit}"
        )

    @classmethod
    def _read_cached_rows(
        cls,
        cache: dict[str, tuple[float, list[dict[str, Any]]]],
        key: str,
    ) -> list[dict[str, Any]] | None:
        cached = cache.get(key)
        if not cached:
            return None
        expires_at, rows = cached
        if expires_at <= time.monotonic():
            cache.pop(key, None)
            return None
        return copy.deepcopy(rows)

    @classmethod
    def _write_cached_rows(
        cls,
        cache: dict[str, tuple[float, list[dict[str, Any]]]],
        key: str,
        rows: list[dict[str, Any]],
    ) -> None:
        cache[key] = (
            time.monotonic() + cls._LIST_CACHE_TTL_SECONDS,
            copy.deepcopy(rows),
        )

    async def create_snapshot(
        self,
        billing_id: str,
        snapshot_name: str | None,
        snapshot_type: str | None,
        notes: str | None,
    ) -> dict[str, Any]:
        if not billing_id:
            raise ValueError("billing_id is required")

        config = await self._pretargeting.get_config_by_billing_id(billing_id)
        if not config:
            raise ValueError(f"Config not found for billing_id: {billing_id}")

        perf = await self._performance.get_performance_aggregates(billing_id)
        raw_config = config.get("raw_config") or {}
        if isinstance(raw_config, str):
            raw_config = json.loads(raw_config)
        publisher_targeting = raw_config.get("publisherTargeting") or {}
        publisher_mode = publisher_targeting.get("targetingMode") or config.get("publisher_targeting_mode")
        publisher_values = parse_list_payload(publisher_targeting.get("values", config.get("publisher_targeting_values")))

        config_data = {
            "included_formats": parse_list_payload(config.get("included_formats")),
            "included_platforms": parse_list_payload(config.get("included_platforms")),
            "included_sizes": parse_list_payload(config.get("included_sizes")),
            "included_geos": parse_list_payload(config.get("included_geos")),
            "excluded_geos": parse_list_payload(config.get("excluded_geos")),
            "state": config.get("state"),
        }
        config_data["maximum_qps"] = config.get("maximum_qps")
        if config_data["maximum_qps"] is None:
            config_data["maximum_qps"] = raw_config.get("maximumQps")
        performance_data = self._metrics(perf)

        snapshot_id = await self._snapshots.create_snapshot(
            billing_id=billing_id,
            snapshot_name=snapshot_name,
            snapshot_type=snapshot_type or "manual",
            config_data=config_data,
            performance_data=performance_data,
            publisher_targeting_mode=publisher_mode,
            publisher_targeting_values=publisher_values or None,
            notes=notes,
        )

        snapshot = await self._snapshots.get_snapshot(snapshot_id)
        if not snapshot:
            raise ValueError("Failed to create snapshot")
        self._SNAPSHOTS_LIST_CACHE.clear()
        return snapshot

    async def list_snapshots(
        self,
        billing_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        cache_key = self._snapshots_list_cache_key(billing_id, limit)
        cached = self._read_cached_rows(self._SNAPSHOTS_LIST_CACHE, cache_key)
        if cached is not None:
            return cached

        rows = await self._snapshots.list_snapshots(
            billing_id=billing_id,
            limit=limit,
        )
        self._write_cached_rows(self._SNAPSHOTS_LIST_CACHE, cache_key, rows)
        return rows

    async def get_snapshot(self, snapshot_id: int) -> dict[str, Any] | None:
        if snapshot_id <= 0:
            raise ValueError("snapshot_id must be positive")
        return await self._snapshots.get_snapshot(snapshot_id)

    async def create_comparison(
        self,
        billing_id: str,
        comparison_name: str | None,
        before_snapshot_id: int,
        before_start_date: str | None = None,
        before_end_date: str | None = None,
        *,
        buyer_account_id: str | None = None,
        auto_created: bool = False,
        changes_summary: str | None = None,
    ) -> dict[str, Any]:
        if not billing_id:
            raise ValueError("billing_id is required")
        if before_snapshot_id <= 0:
            raise ValueError("before_snapshot_id must be positive")

        before_snapshot = await self._snapshots.get_snapshot(before_snapshot_id)
        if not before_snapshot or before_snapshot["billing_id"] != billing_id:
            raise ValueError("Before snapshot not found")

        anchor = before_snapshot.get("created_at") or datetime.now(timezone.utc)
        start, end = self._window(before_start_date, before_end_date, anchor)
        comparison_id = await self._comparisons.create_comparison(
            billing_id=billing_id,
            comparison_name=comparison_name or "QPS comparison",
            before_snapshot_id=before_snapshot_id,
            before_start_date=start,
            before_end_date=end,
            buyer_account_id=buyer_account_id,
            auto_created=auto_created,
            changes_summary=changes_summary,
        )
        comparison = await self._comparisons.get_comparison(comparison_id)
        if not comparison:
            raise ValueError("Failed to create comparison")
        self._COMPARISONS_LIST_CACHE.clear()
        return comparison

    async def list_comparisons(
        self,
        billing_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        cache_key = self._comparisons_list_cache_key(
            billing_id=billing_id,
            status=status,
            limit=limit,
        )
        cached = self._read_cached_rows(self._COMPARISONS_LIST_CACHE, cache_key)
        if cached is not None:
            return cached

        rows = await self._comparisons.list_comparisons(
            billing_id=billing_id,
            status=status,
            limit=limit,
        )
        self._write_cached_rows(self._COMPARISONS_LIST_CACHE, cache_key, rows)
        return rows

    @staticmethod
    def _metrics(perf: dict) -> dict:
        days = perf.get("days_tracked") or 0
        reached = int(perf.get("total_reached_queries") or 0)
        imps = int(perf.get("total_impressions") or 0)
        clicks = perf.get("total_clicks")
        spend = perf.get("total_spend_usd")
        win = max(0, min(100, 100 * imps / reached)) if reached else None
        return {
            **perf, "total_reached_queries": reached, "total_impressions": imps,
            "avg_qps": reached / (86400 * days) if days else None,
            "win_rate_pct": win, "waste_rate_pct": 100 - win if win is not None else None,
            "avg_daily_impressions": imps / days if days else None,
            "avg_daily_spend_usd": spend / days if days and spend is not None else None,
            "ctr_pct": 100 * clicks / imps if imps and clicks is not None else None,
            "cpm_usd": 1000 * spend / imps if imps and spend is not None else None,
        }

    @staticmethod
    def _window(start, end, anchor):
        end = date.fromisoformat(str(end)) if end else anchor.date() - timedelta(days=1)
        start = date.fromisoformat(str(start)) if start else end - timedelta(days=6)
        if start > end or end >= datetime.now(timezone.utc).date():
            raise ValueError("Choose an ordered baseline of completed days")
        return start, end

    async def complete_comparison(self, comparison_id: int, billing_id: str) -> dict:
        row = await self._comparisons.get_comparison(comparison_id)
        if not row or row["billing_id"] != billing_id or row["status"] != "in_progress":
            raise ValueError("No open comparison for this config")
        start, end = self._window(row.get("before_start_date"), row.get("before_end_date"), row["created_at"])
        # Skip the transition day. Delayed completion must measure the same experiment.
        after = max(end, row["created_at"].date()) + timedelta(days=1)
        last = after + (end - start)
        if last >= datetime.now(timezone.utc).date():
            raise ValueError(f"Wait for data through {last} before completing")
        windows = []
        for lo, hi in [(start, end), (after, last)]:
            perf = await self._performance.get_performance_aggregates(billing_id, lo, hi)
            if perf.get("days_tracked") != (hi - lo).days + 1:
                raise ValueError(f"Incomplete coverage for {lo} through {hi}")
            windows.append(self._metrics(perf))
        before, post = windows
        if (post.get("total_reached_queries") or 0) <= 0:
            raise ValueError(f"No reached queries in after window ({after} through {last})")
        metrics = dict(before_start_date=start, before_end_date=end, after_start_date=after, after_end_date=last)
        for key, name in [("total_reached_queries", "reached_queries"), ("total_impressions", "impressions"),
                          ("total_spend_usd", "spend"), ("ctr_pct", "ctr"), ("cpm_usd", "cpm"),
                          ("avg_qps", "avg_qps"), ("waste_rate_pct", "waste_rate")]:
            x, y = before.get(key), post.get(key)
            delta = y - x if x is not None and y is not None else None
            if name == "waste_rate":
                metrics["waste_rate_delta_pct"] = delta  # percentage points
            else:
                metrics["spend_delta_usd" if name == "spend" else name + "_delta"] = delta
                metrics[name + "_delta_pct"] = 100 * delta / x if x and delta is not None else None
        updated = await self._comparisons.complete_comparison(comparison_id, metrics)
        if not updated:
            raise ValueError("Comparison already closed")
        self._COMPARISONS_LIST_CACHE.clear()
        return updated

    async def get_comparison(self, comparison_id: int) -> dict | None:
        return await self._comparisons.get_comparison(comparison_id)

    async def auto_complete_due_comparisons(
        self,
        min_age_days: int = 7,
        allowed_buyer_ids: list[str] | None = None,
    ) -> dict[str, int]:
        due_rows = await self._comparisons.list_due_in_progress_comparisons(
            min_age_days=min_age_days,
            allowed_buyer_ids=allowed_buyer_ids,
        )
        checked = len(due_rows)
        completed = 0
        skipped = 0
        for row in due_rows:
            comparison_id = row["id"]
            billing_id = row["billing_id"]
            try:
                await self.complete_comparison(comparison_id, billing_id)
                completed += 1
            except ValueError:
                skipped += 1
            except Exception:
                logger.warning(
                    "Auto-complete skipped comparison %s (billing_id=%s) due to error",
                    comparison_id,
                    billing_id,
                    exc_info=True,
                )
                skipped += 1
        if completed > 0:
            self._COMPARISONS_LIST_CACHE.clear()
        return {
            "checked": checked,
            "completed": completed,
            "skipped": skipped,
        }

    async def get_reclaimed_qps_summary(
        self,
        buyer_id: str | None = None,
        days: int = 30,
    ) -> dict[str, Any]:
        completed_rows = await self._comparisons.list_completed_comparisons_for_buyer(
            buyer_id=buyer_id,
            days=days,
        )
        in_progress_count = await self._comparisons.count_in_progress_comparisons_for_buyer(
            buyer_id=buyer_id,
        )
        completed_count = len(completed_rows)

        wasted_qps_reclaimed = 0.0
        net_qps_delta = 0.0
        total_reached_queries_delta = 0
        waste_deltas: list[float] = []

        for row in completed_rows:
            avg_qps_delta = row.get("avg_qps_delta")
            if avg_qps_delta is not None:
                delta_val = float(avg_qps_delta)
                net_qps_delta += delta_val
                if delta_val < 0:
                    wasted_qps_reclaimed += -delta_val

            reached_delta = row.get("reached_queries_delta")
            if reached_delta is not None:
                total_reached_queries_delta += int(reached_delta)

            waste_delta = row.get("waste_rate_delta_pct")
            if waste_delta is not None:
                waste_deltas.append(float(waste_delta))

        wasted_qps_reclaimed_rounded = round(wasted_qps_reclaimed, 3)
        net_qps_delta_rounded = round(net_qps_delta, 3)
        avg_waste_rate_delta_pct = (
            round(sum(waste_deltas) / len(waste_deltas), 2)
            if waste_deltas
            else None
        )

        return {
            "buyer_id": buyer_id,
            "days": days,
            "completed_count": completed_count,
            "in_progress_count": in_progress_count,
            "total_qps_reclaimed": wasted_qps_reclaimed_rounded,
            "wasted_qps_reclaimed": wasted_qps_reclaimed_rounded,
            "net_qps_delta": net_qps_delta_rounded,
            "total_reached_queries_delta": total_reached_queries_delta,
            "avg_waste_rate_delta_pct": avg_waste_rate_delta_pct,
            "recent_completed": completed_rows[:5],
        }
