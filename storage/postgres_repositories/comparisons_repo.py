"""Postgres repository for snapshot comparisons (SQL only)."""

from __future__ import annotations

from typing import Any

from storage.postgres_database import pg_query, pg_query_one


class ComparisonsRepository:
    """SQL-only repository for snapshot comparisons."""

    async def create_comparison(
        self,
        billing_id: str,
        comparison_name: str | None,
        before_snapshot_id: int,
        before_start_date: str | None,
        before_end_date: str | None,
        *,
        buyer_account_id: str | None = None,
        auto_created: bool = False,
        changes_summary: str | None = None,
    ) -> int:
        row = await pg_query_one(
            """
            INSERT INTO snapshot_comparisons
            (
                billing_id,
                comparison_name,
                before_snapshot_id,
                before_start_date,
                before_end_date,
                status,
                buyer_account_id,
                auto_created,
                changes_summary
            )
            VALUES (%s, %s, %s, %s, %s, 'in_progress', %s, %s, %s)
            RETURNING id
            """,
            (
                billing_id,
                comparison_name,
                before_snapshot_id,
                before_start_date,
                before_end_date,
                buyer_account_id,
                auto_created,
                changes_summary,
            ),
        )
        return row["id"] if row else 0

    async def get_comparison(self, comparison_id: int) -> dict[str, Any] | None:
        row = await pg_query_one(
            "SELECT * FROM snapshot_comparisons WHERE id = %s",
            (comparison_id,),
        )
        return dict(row) if row else None

    async def list_comparisons(
        self,
        billing_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        conditions = []
        params: list[Any] = []

        if billing_id:
            conditions.append("billing_id = %s")
            params.append(billing_id)
        if status:
            conditions.append("status = %s")
            params.append(status)

        params.append(limit)
        where_clause = " AND ".join(conditions) if conditions else "1=1"

        rows = await pg_query(
            f"""
            SELECT * FROM snapshot_comparisons
            WHERE {where_clause}
            ORDER BY created_at DESC LIMIT %s
            """,
            tuple(params),
        )
        return [dict(row) for row in rows]

    async def complete_comparison(self, comparison_id: int, metrics: dict) -> dict | None:
        row = await pg_query_one(
            """
            UPDATE snapshot_comparisons SET
                status = 'completed', completed_at = CURRENT_TIMESTAMP,
                before_start_date = %(before_start_date)s, before_end_date = %(before_end_date)s,
                after_start_date = %(after_start_date)s, after_end_date = %(after_end_date)s,
                reached_queries_delta = %(reached_queries_delta)s,
                reached_queries_delta_pct = %(reached_queries_delta_pct)s,
                avg_qps_delta = %(avg_qps_delta)s, waste_rate_delta_pct = %(waste_rate_delta_pct)s,
                impressions_delta = %(impressions_delta)s, impressions_delta_pct = %(impressions_delta_pct)s,
                spend_delta_usd = %(spend_delta_usd)s, spend_delta_pct = %(spend_delta_pct)s,
                ctr_delta_pct = %(ctr_delta_pct)s, cpm_delta_pct = %(cpm_delta_pct)s
            WHERE id = %(id)s AND status = 'in_progress' RETURNING *
            """,
            dict(metrics, id=comparison_id),
        )
        return dict(row) if row else None

    async def list_due_in_progress_comparisons(
        self,
        min_age_days: int = 7,
        allowed_buyer_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        conditions = [
            "sc.status = 'in_progress'",
            "sc.created_at <= NOW() - (%s * INTERVAL '1 day')",
        ]
        params: list[Any] = [min_age_days]

        if allowed_buyer_ids is not None:
            if not allowed_buyer_ids:
                return []
            conditions.append(
                """
                (
                    sc.buyer_account_id = ANY(%s)
                    OR (
                        sc.buyer_account_id IS NULL
                        AND EXISTS (
                            SELECT 1
                            FROM pretargeting_configs pc
                            JOIN buyer_seats bs ON bs.bidder_id = pc.bidder_id
                            WHERE pc.billing_id = sc.billing_id
                              AND bs.buyer_id = ANY(%s)
                        )
                    )
                )
                """
            )
            params.extend([allowed_buyer_ids, allowed_buyer_ids])

        where_clause = " AND ".join(conditions)
        rows = await pg_query(
            f"""
            SELECT sc.*
            FROM snapshot_comparisons sc
            WHERE {where_clause}
            ORDER BY sc.created_at ASC
            """,
            tuple(params),
        )
        return [dict(row) for row in rows]

    async def list_completed_comparisons_for_buyer(
        self,
        buyer_id: str | None = None,
        days: int = 30,
    ) -> list[dict[str, Any]]:
        conditions = [
            "sc.status = 'completed'",
            "COALESCE(sc.completed_at, sc.created_at) >= NOW() - (%s * INTERVAL '1 day')",
        ]
        params: list[Any] = [days]

        if buyer_id:
            conditions.append(
                """
                (
                    sc.buyer_account_id = %s
                    OR (
                        sc.buyer_account_id IS NULL
                        AND EXISTS (
                            SELECT 1
                            FROM pretargeting_configs pc
                            JOIN buyer_seats bs ON bs.bidder_id = pc.bidder_id
                            WHERE pc.billing_id = sc.billing_id
                              AND bs.buyer_id = %s
                        )
                    )
                )
                """
            )
            params.extend([buyer_id, buyer_id])

        where_clause = " AND ".join(conditions)
        rows = await pg_query(
            f"""
            SELECT sc.*
            FROM snapshot_comparisons sc
            WHERE {where_clause}
            ORDER BY COALESCE(sc.completed_at, sc.created_at) DESC, sc.id DESC
            """,
            tuple(params),
        )
        return [dict(row) for row in rows]

    async def count_in_progress_comparisons_for_buyer(
        self,
        buyer_id: str | None = None,
    ) -> int:
        conditions = ["sc.status = 'in_progress'"]
        params: list[Any] = []

        if buyer_id:
            conditions.append(
                """
                (
                    sc.buyer_account_id = %s
                    OR (
                        sc.buyer_account_id IS NULL
                        AND EXISTS (
                            SELECT 1
                            FROM pretargeting_configs pc
                            JOIN buyer_seats bs ON bs.bidder_id = pc.bidder_id
                            WHERE pc.billing_id = sc.billing_id
                              AND bs.buyer_id = %s
                        )
                    )
                )
                """
            )
            params.extend([buyer_id, buyer_id])

        where_clause = " AND ".join(conditions)
        row = await pg_query_one(
            f"""
            SELECT COUNT(*) AS cnt
            FROM snapshot_comparisons sc
            WHERE {where_clause}
            """,
            tuple(params),
        )
        return int(row["cnt"]) if row and row.get("cnt") is not None else 0
