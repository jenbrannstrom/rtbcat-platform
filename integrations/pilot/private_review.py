"""Offline buyer-level CPA example. Python 3.10+. Uses no network or credentials."""

import csv
import json
import sys
from datetime import date, timedelta
from decimal import Decimal


def review(report, outcomes, buyer):
    currency = report["buyer"]["currency"]
    if report["buyer"]["buyer_id"] != buyer or not currency:
        raise ValueError("Expected one buyer and known currency.")
    start = date.fromisoformat(report["period"]["start_date"])
    end = date.fromisoformat(report["period"]["end_date"])
    if not 0 <= (end - start).days < 90 or report["summary"]["complete"] is not True:
        raise ValueError("Supply a complete 1–90 day spend window.")
    expected = {
        (start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)
    }
    spend, conversions = {}, {}
    for row in report["rows"]:
        day = row["metric_date"]
        cost = row["spend_micros"]
        if (
            row["buyer_account_id"] != buyer
            or row["source_status"] != "present"
            or type(cost) is not int
            or cost < 0
            or day in spend
        ):
            raise ValueError("Invalid, duplicate or missing buyer spend.")
        spend[day] = cost
    if sum(spend.values()) != report["summary"]["total_spend_micros"]:
        raise ValueError("Spend does not match the report total.")
    for row in outcomes:
        day = row["acquisition_date_utc"]
        quantity = int(row["qualified_conversions"])
        if (
            row["buyer_id"] != buyer
            or quantity < 0
            or day in conversions
            or row["mature"].lower() != "true"
        ):
            raise ValueError("Check buyer, dates, counts and attribution maturity.")
        conversions[day] = quantity
    if set(spend) != expected or set(conversions) != expected:
        raise ValueError(
            "Supply one spend and one outcome row per day, including real zeros."
        )
    total = Decimal(sum(spend.values())) / 1_000_000
    count = sum(conversions.values())
    return {
        "days": len(expected),
        "currency": currency,
        "spend": str(total),
        "qualified_conversions": count,
        "lowest_daily": min(conversions.values()),
        "buyer_cpa": str(round(total / count, 2)) if count else None,
    }


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("Usage: python3 private_review.py daily.json outcomes.csv BUYER_ID")
    try:
        with (
            open(sys.argv[1], encoding="utf-8") as spend_file,
            open(sys.argv[2], encoding="utf-8-sig", newline="") as local_file,
        ):
            print(
                json.dumps(
                    review(
                        json.load(spend_file), csv.DictReader(local_file), sys.argv[3]
                    ),
                    indent=2,
                )
            )
    except (ValueError, KeyError, OSError, TypeError, AttributeError):
        sys.exit(
            "Review stopped. Check buyer, date coverage, currency, units and outcome maturity."
        )
