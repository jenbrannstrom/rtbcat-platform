"""QPS Optimizer - JOIN queries for full QPS optimization analysis.

This module provides the QPSOptimizer class that joins data across:
- rtb_bidstream (bid pipeline metrics)
- rtb_daily (creative/app performance)
- rtb_bid_filtering (bid filtering reasons)
- rtb_quality (fraud/viewability signals)

These JOIN queries enable AI-driven QPS optimization recommendations.

Usage:
    from analytics.qps_optimizer import QPSOptimizer

    optimizer = QPSOptimizer()
    report = await optimizer.get_full_optimization_report(days=7)
"""

import logging
from typing import Optional, List, Dict, Any
from datetime import datetime

from storage.serving_database import db_query
from services.qps_rates import qps_rates, _safe_rate

logger = logging.getLogger(__name__)


class QPSOptimizer:
    """
    QPS Optimization engine that JOINs funnel + daily + quality data
    to generate actionable QPS recommendations.
    """

    @staticmethod
    async def _delivery_by(dimension: str, days: int, bidder_id: Optional[str]) -> list[dict]:
        if dimension not in {"publisher_id", "platform"}:
            raise ValueError("Unsupported breakdown")
        scope = "AND bidder_id = %s" if bidder_id else ""
        params = (days, bidder_id) if bidder_id else (days,)
        report = "buyer_spend" if dimension == "platform" else "performance_detail"
        # Bidstream owns reach and impressions. Missing spend rows must never imply zero wins.
        rows = await db_query(f"""
            WITH funnel AS (
                SELECT {dimension}, MAX(publisher_name) AS publisher_name,
                       SUM(bid_requests) AS bid_requests, SUM(bids) AS bids,
                       SUM(auctions_won) AS auctions_won, SUM(bids_in_auction) AS bids_in_auction,
                       SUM(reached_queries) AS reached_queries, SUM(impressions) AS impressions
                FROM rtb_bidstream
                WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                  AND source_report = 'rtb_bidstream_publisher' AND {dimension} <> '' {scope}
                GROUP BY {dimension}
            ), costs AS (
                SELECT {dimension}, SUM(spend_micros) AS spend_micros
                FROM rtb_daily
                WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                  AND source_report = %s {scope}
                GROUP BY {dimension}
            )
            SELECT f.*, c.spend_micros FROM funnel f LEFT JOIN costs c USING ({dimension})
            ORDER BY bid_requests DESC, {dimension}
        """, (*params, days, report, *params[1:]))
        result = []
        for row in rows:
            metrics = qps_rates(row["impressions"], row["reached_queries"], row["auctions_won"], row["bids_in_auction"])
            item = {key: int(row[key] or 0) for key in (
                "bid_requests", "bids", "auctions_won", "bids_in_auction", "impressions", "reached_queries"
            )}
            item.update(metrics)
            item[dimension] = row[dimension]
            if dimension == "publisher_id":
                item["publisher_name"] = row["publisher_name"] or row[dimension]
            item["spend_usd"] = float(row["spend_micros"] or 0) / 1_000_000
            item["win_rate_pct"] = round(_safe_rate(row["auctions_won"], row["bids"]), 1)
            item["waste_pct"] = metrics["qps_waste_pct"]
            result.append(item)
        return result

    async def get_publisher_waste_ranking(
        self, days: int = 7, limit: int = 50, bidder_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        rows = await self._delivery_by("publisher_id", days, bidder_id)
        return sorted((r for r in rows if r["reached_queries"] > 0),
                      key=lambda r: r["reached_queries"] * r["qps_waste_pct"], reverse=True)[:limit]

    async def get_platform_efficiency(
        self, days: int = 7, bidder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        platforms = await self._delivery_by("platform", days, bidder_id)
        ranked = sorted((p for p in platforms if p["reached_queries"]), key=lambda p: p["delivery_win_rate_pct"])
        return {
            "platforms": platforms,
            "best_platform": ranked[-1]["platform"] if ranked else None,
            "worst_platform": ranked[0]["platform"] if ranked else None,
        }

    async def get_hourly_patterns(
        self,
        days: int = 7,
        bidder_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Analyze hourly patterns for QPS throttling recommendations.

        Returns:
            List of 24 hourly stats:
            - hour (0-23)
            - bid_requests, bids, auctions_won
            - bid_rate_pct, win_rate_pct
        """
        bidder_filter = "AND bidder_id = ?" if bidder_id else ""
        params = [f'-{days - 1} days']
        if bidder_id:
            params.append(bidder_id)

        rows = await db_query(f"""
            SELECT
                hour,
                SUM(bid_requests) as bid_requests,
                SUM(bids) as bids,
                SUM(auctions_won) as auctions_won,
                SUM(impressions) as impressions,
                CASE
                    WHEN SUM(bid_requests) > 0
                    THEN 100.0 * SUM(bids) / SUM(bid_requests)
                    ELSE 0
                END as bid_rate_pct,
                CASE
                    WHEN SUM(bids) > 0
                    THEN 100.0 * SUM(auctions_won) / SUM(bids)
                    ELSE 0
                END as win_rate_pct
            FROM rtb_bidstream
            WHERE metric_date BETWEEN date('now', ?) AND CURRENT_DATE
              AND source_report = 'rtb_bidstream_publisher' AND hour IS NOT NULL
              {bidder_filter}
            GROUP BY hour
            ORDER BY hour
        """, params)

        return [
            {
                "hour": row["hour"],
                "bid_requests": row["bid_requests"] or 0,
                "bids": row["bids"] or 0,
                "auctions_won": row["auctions_won"] or 0,
                "impressions": row["impressions"] or 0,
                "bid_rate_pct": round(row["bid_rate_pct"] or 0, 1),
                "win_rate_pct": round(row["win_rate_pct"] or 0, 1),
            }
            for row in rows
        ]

    async def get_size_coverage_gaps(
        self,
        days: int = 7,
        bidder_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Find creative sizes with high demand but low wins.

        Returns:
            Sizes where reached_queries >> impressions (coverage gaps).
            AI uses this to recommend new creative sizes.
        """
        bidder_filter = "AND bidder_id = ?" if bidder_id else ""
        params = [f'-{days - 1} days']
        if bidder_id:
            params.append(bidder_id)

        rows = await db_query(f"""
            SELECT
                creative_size,
                creative_format,
                SUM(reached_queries) as reached_queries,
                SUM(impressions) as impressions,
                SUM(spend_micros) as spend_micros,
                CASE
                    WHEN SUM(reached_queries) > 0
                    THEN 100.0 * SUM(impressions) / SUM(reached_queries)
                    ELSE 0
                END as win_rate_pct
            FROM rtb_daily
            WHERE metric_date BETWEEN date('now', ?) AND CURRENT_DATE
              AND COALESCE(source_report, 'performance_detail') = 'performance_detail'
              AND creative_size IS NOT NULL
              {bidder_filter}
            GROUP BY creative_size, creative_format
            HAVING SUM(reached_queries) > SUM(impressions) * 2
            ORDER BY (SUM(reached_queries) - SUM(impressions)) DESC
            LIMIT 20
        """, params)

        return [
            {
                "size": row["creative_size"],
                "format": row["creative_format"] or "BANNER",
                "reached_queries": row["reached_queries"] or 0,
                "impressions": row["impressions"] or 0,
                "spend_usd": (row["spend_micros"] or 0) / 1_000_000,
                "win_rate_pct": round(row["win_rate_pct"] or 0, 1),
                "gap_queries": (row["reached_queries"] or 0) - (row["impressions"] or 0),
            }
            for row in rows
        ]

    async def get_pretargeting_efficiency(
        self,
        days: int = 7,
        bidder_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Analyze pretargeting efficiency: inventory_matches vs bid_requests.

        Returns:
            Countries/publishers where pretargeting filters too much (or too little).
            AI uses this to tune pretargeting configs.
        """
        bidder_filter = "AND bidder_id = ?" if bidder_id else ""
        params = [f'-{days - 1} days']
        if bidder_id:
            params.append(bidder_id)

        rows = await db_query(f"""
            SELECT
                country,
                SUM(bid_requests) as bid_requests,
                SUM(inventory_matches) as inventory_matches,
                SUM(impressions) as impressions,
                SUM(bids_in_auction) as bids_in_auction,
                SUM(reached_queries) as reached_queries,
                SUM(bids) as bids,
                SUM(auctions_won) as auctions_won,
                CASE
                    WHEN SUM(bid_requests) > 0
                    THEN 100.0 * SUM(inventory_matches) / SUM(bid_requests)
                    ELSE 0
                END as pretarget_match_pct,
                CASE
                    WHEN SUM(inventory_matches) > 0
                    THEN 100.0 * SUM(reached_queries) / SUM(inventory_matches)
                    ELSE 0
                END as reach_rate_pct
            FROM rtb_bidstream
            WHERE metric_date BETWEEN date('now', ?) AND CURRENT_DATE
              AND source_report = 'rtb_bidstream_publisher' AND country IS NOT NULL
              {bidder_filter}
            GROUP BY country
            ORDER BY bid_requests DESC
        """, params)

        return [
            {
                "country": row["country"],
                "bid_requests": row["bid_requests"] or 0,
                "inventory_matches": row["inventory_matches"] or 0,
                "impressions": row["impressions"] or 0,
                "bids_in_auction": row["bids_in_auction"] or 0,
                **qps_rates(row["impressions"], row["reached_queries"], row["auctions_won"], row["bids_in_auction"]),
                "reached_queries": row["reached_queries"] or 0,
                "bids": row["bids"] or 0,
                "auctions_won": row["auctions_won"] or 0,
                "pretarget_match_pct": round(row["pretarget_match_pct"] or 0, 1),
                "reach_rate_pct": round(row["reach_rate_pct"] or 0, 1),
            }
            for row in rows
        ]

    async def get_bid_filtering_analysis(
        self,
        days: int = 7,
        bidder_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Analyze bid filtering reasons from rtb_bid_filtering table.

        Returns:
            Reasons why bids are filtered, ranked by volume and opportunity cost,
            including share of filtered bids and top 5 offending creatives per reason.
        """
        scope_clauses: list[str] = []
        scope_params: list[Any] = []
        if buyer_id:
            scope_clauses.append("AND buyer_account_id = %s")
            scope_params.append(buyer_id)
        if bidder_id:
            scope_clauses.append("AND bidder_id = %s")
            scope_params.append(bidder_id)
        scope_sql = " ".join(scope_clauses)

        rows = await db_query(f"""
            SELECT
                filtering_reason,
                COUNT(DISTINCT country) AS countries_affected,
                SUM(bids) AS total_bids_filtered,
                SUM(bids_in_auction) AS bids_in_auction,
                SUM(opportunity_cost_micros) AS opportunity_cost_micros
            FROM rtb_bid_filtering
            WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
              AND filtering_reason IS NOT NULL AND filtering_reason <> ''
              {scope_sql}
            GROUP BY filtering_reason
            ORDER BY total_bids_filtered DESC, filtering_reason ASC
            LIMIT 20
        """, (days, *scope_params))

        if not rows:
            return []

        reasons = [row["filtering_reason"] for row in rows]
        creative_rows = await db_query(f"""
            WITH creative_totals AS (
                SELECT
                    filtering_reason,
                    creative_id,
                    SUM(bids) AS bids_filtered,
                    SUM(opportunity_cost_micros) AS opportunity_cost_micros
                FROM rtb_bid_filtering
                WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                  AND filtering_reason = ANY(%s)
                  AND creative_id IS NOT NULL AND creative_id <> ''
                  {scope_sql}
                GROUP BY filtering_reason, creative_id
            ),
            ranked AS (
                SELECT
                    filtering_reason,
                    creative_id,
                    bids_filtered,
                    opportunity_cost_micros,
                    ROW_NUMBER() OVER (
                        PARTITION BY filtering_reason
                        ORDER BY bids_filtered DESC, creative_id ASC
                    ) AS rn
                FROM creative_totals
            )
            SELECT filtering_reason, creative_id, bids_filtered, opportunity_cost_micros
            FROM ranked
            WHERE rn <= 5
            ORDER BY filtering_reason, rn
        """, (days, reasons, *scope_params))

        top_creatives_by_reason: Dict[str, List[Dict[str, Any]]] = {}
        for crow in creative_rows:
            reason_key = crow["filtering_reason"]
            top_creatives_by_reason.setdefault(reason_key, []).append({
                "creative_id": str(crow["creative_id"]),
                "bids_filtered": int(crow["bids_filtered"] or 0),
                "opportunity_cost_usd": round(float(crow["opportunity_cost_micros"] or 0) / 1_000_000, 2),
            })

        total_filtered = sum(int(row["total_bids_filtered"] or 0) for row in rows)

        return [
            {
                "reason": row["filtering_reason"],
                "countries_affected": int(row["countries_affected"] or 0),
                "bids_filtered": int(row["total_bids_filtered"] or 0),
                "pct_of_filtered": round(_safe_rate(row["total_bids_filtered"] or 0, total_filtered), 2),
                "bids_in_auction": int(row["bids_in_auction"] or 0),
                "opportunity_cost_usd": round(float(row["opportunity_cost_micros"] or 0) / 1_000_000, 2),
                "top_creatives": top_creatives_by_reason.get(row["filtering_reason"], []),
            }
            for row in rows
        ]

    async def get_fraud_risk_publishers(
        self,
        days: int = 7,
        threshold_pct: float = 5.0,
        bidder_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Find publishers with high IVT (Invalid Traffic) rates from rtb_quality.

        Returns:
            Publishers with IVT rate > threshold.
            AI uses this to recommend blocking fraudulent publishers.

        Args:
            days: Analysis period
            threshold_pct: IVT rate threshold (default 5%)
            bidder_id: Optional filter
        """
        bidder_filter = "AND bidder_id = ?" if bidder_id else ""
        params = [f'-{days - 1} days']
        if bidder_id:
            params.append(bidder_id)

        params.append(threshold_pct)
        rows = await db_query(f"""
            SELECT
                publisher_id,
                publisher_name,
                SUM(impressions) as impressions,
                SUM(ivt_credited_impressions) as ivt_impressions,
                SUM(pre_filtered_impressions) as pre_filtered,
                CASE
                    WHEN SUM(impressions) > 0
                    THEN 100.0 * SUM(ivt_credited_impressions) / SUM(impressions)
                    ELSE 0
                END as ivt_rate_pct
            FROM rtb_quality
            WHERE metric_date BETWEEN date('now', ?) AND CURRENT_DATE
              {bidder_filter}
            GROUP BY publisher_id, publisher_name
            HAVING 100.0 * SUM(ivt_credited_impressions) / NULLIF(SUM(impressions), 0) > ?
            ORDER BY ivt_rate_pct DESC
            LIMIT 30
        """, params)

        return [
            {
                "publisher_id": row["publisher_id"],
                "publisher_name": row["publisher_name"] or row["publisher_id"],
                "impressions": row["impressions"] or 0,
                "ivt_impressions": row["ivt_impressions"] or 0,
                "pre_filtered": row["pre_filtered"] or 0,
                "ivt_rate_pct": round(row["ivt_rate_pct"] or 0, 2),
                "risk_level": "high" if (row["ivt_rate_pct"] or 0) > 10 else "medium",
            }
            for row in rows
        ]

    async def get_viewability_waste(
        self,
        days: int = 7,
        threshold_pct: float = 50.0,
        bidder_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Find publishers with low viewability but high spend (JOIN quality + daily).

        Returns:
            Publishers with viewability < threshold but significant spend.
            AI uses this to recommend reducing bids on low-viewability inventory.

        Args:
            days: Analysis period
            threshold_pct: Viewability threshold (default 50%)
            bidder_id: Optional filter
        """
        scope = "AND bidder_id = %s" if bidder_id else ""
        params = (days, bidder_id) if bidder_id else (days,)
        rows = await db_query(f"""
            WITH quality AS (
                SELECT publisher_id, MAX(publisher_name) AS publisher_name,
                       SUM(measurable_impressions) AS measurable, SUM(viewable_impressions) AS viewable,
                       100.0 * SUM(viewable_impressions) / NULLIF(SUM(measurable_impressions), 0) AS viewability_pct
                FROM rtb_quality
                WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE {scope}
                GROUP BY publisher_id
            ), costs AS (
                SELECT publisher_id, SUM(spend_micros) AS spend_micros
                FROM rtb_daily
                WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE {scope}
                  AND source_report = 'performance_detail'
                GROUP BY publisher_id
            )
            SELECT q.*, c.spend_micros FROM quality q LEFT JOIN costs c USING (publisher_id)
            WHERE viewability_pct > 0 AND viewability_pct < %s
            ORDER BY spend_micros DESC NULLS LAST LIMIT 30
        """, (*params, *params, threshold_pct))

        return [
            {
                "publisher_id": row["publisher_id"],
                "publisher_name": row["publisher_name"] or row["publisher_id"],
                "measurable_impressions": row["measurable"] or 0,
                "viewable_impressions": row["viewable"] or 0,
                "spend_usd": (row["spend_micros"] or 0) / 1_000_000,
                "viewability_pct": round(row["viewability_pct"] or 0, 1),
                "wasted_spend_estimate_usd": float(row["spend_micros"] or 0) / 1_000_000 * (1 - float(row["viewability_pct"] or 0) / 100),
            }
            for row in rows
        ]

    async def get_full_optimization_report(
        self,
        days: int = 7,
        bidder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Generate complete QPS optimization report.

        Calls all analysis methods and generates actionable recommendations.

        Returns:
            {
                "summary": {...},
                "recommendations": [...],
                "publisher_waste": [...],
                "platform_efficiency": {...},
                "hourly_patterns": [...],
                "bid_filtering": [...],
                "fraud_risk": [...],
                "viewability_issues": [...]
            }
        """
        # Get all data in parallel (Python 3.11+ taskgroup would be ideal)
        publisher_waste = await self.get_publisher_waste_ranking(days, 30, bidder_id)
        platform_efficiency = await self.get_platform_efficiency(days, bidder_id)
        hourly_patterns = await self.get_hourly_patterns(days, bidder_id)
        size_gaps = await self.get_size_coverage_gaps(days, bidder_id)
        pretargeting = await self.get_pretargeting_efficiency(days, bidder_id)
        bid_filtering = await self.get_bid_filtering_analysis(days, bidder_id)
        fraud_risk = await self.get_fraud_risk_publishers(days, 5.0, bidder_id)
        viewability_issues = await self.get_viewability_waste(days, 50.0, bidder_id)

        # Calculate summary stats
        total_bid_requests = sum(p.get("bid_requests", 0) for p in pretargeting)
        total_auctions_won = sum(p.get("auctions_won", 0) for p in pretargeting)
        total_reached = sum(p["reached_queries"] for p in pretargeting)
        total_impressions = sum(p["impressions"] for p in pretargeting)
        total_auction_bids = sum(p["bids_in_auction"] for p in pretargeting)
        overall_efficiency = _safe_rate(total_auctions_won, total_bid_requests)

        # Estimate waste
        wasted_bid_requests = max(0, total_bid_requests - total_auctions_won)
        estimated_waste_usd = sum(p.get("spend_usd", 0) * (p.get("waste_pct", 0) / 100) for p in publisher_waste[:10])

        # Generate recommendations
        recommendations = []

        # Recommend blocking high-waste publishers
        for pub in publisher_waste[:5]:
            if pub["waste_pct"] > 80 and pub["reached_queries"] > 10000:
                recommendations.append({
                    "type": "block_publisher",
                    "publisher_id": pub["publisher_id"],
                    "publisher_name": pub["publisher_name"],
                    "reason": f"Very high waste ({pub['waste_pct']:.0f}%) with {pub['reached_queries']:,} reached queries",
                    "impact_pct": round(_safe_rate(pub["reached_queries"], total_reached), 1),
                })

        # Recommend new creative sizes for gaps
        for gap in size_gaps[:3]:
            if gap["gap_queries"] > 50000:
                recommendations.append({
                    "type": "add_creative_size",
                    "size": gap["size"],
                    "format": gap["format"],
                    "reason": f"Missing {gap['gap_queries']:,} opportunities",
                    "opportunity_queries": gap["gap_queries"],
                })

        # Recommend blocking fraud publishers
        for fraud in fraud_risk[:3]:
            if fraud["ivt_rate_pct"] > 10:
                recommendations.append({
                    "type": "block_fraud_publisher",
                    "publisher_id": fraud["publisher_id"],
                    "publisher_name": fraud["publisher_name"],
                    "reason": f"High IVT rate ({fraud['ivt_rate_pct']:.1f}%)",
                    "ivt_rate_pct": fraud["ivt_rate_pct"],
                })

        # Recommend reducing bids on low-viewability
        for view in viewability_issues[:3]:
            if view["viewability_pct"] < 30 and view["spend_usd"] > 100:
                recommendations.append({
                    "type": "reduce_bids_viewability",
                    "publisher_id": view["publisher_id"],
                    "publisher_name": view["publisher_name"],
                    "reason": f"Low viewability ({view['viewability_pct']:.0f}%) but ${view['spend_usd']:.0f} spend",
                    "estimated_waste_usd": view["wasted_spend_estimate_usd"],
                })

        # Platform recommendations
        if platform_efficiency.get("best_platform") and platform_efficiency.get("worst_platform"):
            best = platform_efficiency["best_platform"]
            worst = platform_efficiency["worst_platform"]
            platforms = {p["platform"]: p for p in platform_efficiency.get("platforms", [])}
            if best in platforms and worst in platforms:
                best_rate = platforms[best]["delivery_win_rate_pct"]
                worst_rate = platforms[worst]["delivery_win_rate_pct"]
                if best_rate > worst_rate * 1.5:  # 50% better
                    recommendations.append({
                        "type": "adjust_platform_bids",
                        "best_platform": best,
                        "worst_platform": worst,
                        "reason": f"{best} has {best_rate:.0f}% win rate vs {worst} at {worst_rate:.0f}%",
                        "recommendation": f"Increase bids on {best}, reduce on {worst}",
                    })

        return {
            "generated_at": datetime.now().isoformat(),
            "period_days": days,
            "summary": {
                "total_bid_requests": total_bid_requests,
                "total_auctions_won": total_auctions_won,
                "total_reached_queries": total_reached,
                "total_impressions": total_impressions,
                **qps_rates(total_impressions, total_reached, total_auctions_won, total_auction_bids),
                "overall_efficiency_pct": round(overall_efficiency, 1),
                "wasted_bid_requests": wasted_bid_requests,
                "estimated_waste_usd": round(estimated_waste_usd, 2),
            },
            "recommendations": recommendations,
            "publisher_waste": publisher_waste,
            "platform_efficiency": platform_efficiency,
            "hourly_patterns": hourly_patterns,
            "size_gaps": size_gaps,
            "pretargeting_efficiency": pretargeting,
            "bid_filtering": bid_filtering,
            "fraud_risk": fraud_risk,
            "viewability_issues": viewability_issues,
        }
