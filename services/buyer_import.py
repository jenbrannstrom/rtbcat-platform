"""Bounded, atomic imports of buyer-owned evidence. Never expose row values in errors."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import HTTPException
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from storage.postgres_database import pg_transaction_async

MAX_BYTES = 2_000_000
MAX_ROWS = 2000


class Row(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_min_length=1, str_max_length=200, allow_inf_nan=False
    )
    buyer_id: str


class Click(Row):
    click_id: str
    click_ts: AwareDatetime
    billing_id: str
    creative_id: str
    publisher_id: str | None = None
    country: str | None = None
    app_id: str | None = None
    domain: str | None = None
    placement_id: str | None = None
    ad_format: str | None = None

    @model_validator(mode="after")
    def property_check(self):
        if self.app_id and self.domain:
            raise ValueError("Supply one property")
        return self


class Conversion(Row):
    event_id: str
    event_ts: AwareDatetime
    click_id: str
    event_type: Literal[
        "install",
        "open",
        "registration",
        "tutorial_complete",
        "level_achieved",
        "first_purchase",
        "first_deposit",
        "purchase",
        "subscription",
        "add_to_cart",
        "checkout",
        "custom",
    ]
    attribution_type: Literal["last_click", "unknown"]
    fraud_status: Literal["clean", "suspected", "confirmed_fraud", "unknown"] = (
        "unknown"
    )
    event_value: Decimal | None = Field(None, max_digits=18, decimal_places=6)
    currency: str | None = Field(None, pattern="^[A-Z]{3}$")
    creative_id: str | None = None
    billing_id: str | None = None

    @model_validator(mode="after")
    def money(self):
        if (self.event_value is None) != (self.currency is None):
            raise ValueError("Supply both value and currency")
        return self


Count = Field(ge=0, le=10**15)


class Placement(Row):
    metric_date: date
    billing_id: str
    creative_id: str
    publisher_id: str
    inventory_type: Literal["app", "web"]
    property_id: str
    placement_id: str
    country: str
    ad_format: str
    requests: int = Count
    impressions: int = Count
    spend_micros: int = Count
    measured_impressions: int | None = None
    invalid_impressions: int | None = None

    @model_validator(mode="after")
    def counts(self):
        m, i = self.measured_impressions, self.invalid_impressions
        if (
            self.impressions > self.requests
            or (m is None) != (i is None)
            or (m is not None and not 0 <= i <= m <= self.impressions)
        ):
            raise ValueError("Inconsistent counts")
        return self


SPECS = {
    "clicks": (Click, "buyer_clicks", ("buyer_id", "click_id")),
    "conversions": (
        Conversion,
        "conversion_events",
        ("buyer_id", "source_type", "event_id"),
    ),
    "placements": (
        Placement,
        "buyer_placement_daily",
        (
            "buyer_id",
            "metric_date",
            "billing_id",
            "creative_id",
            "publisher_id",
            "inventory_type",
            "property_id",
            "placement_id",
            "country",
            "ad_format",
        ),
    ),
}


def parse_rows(kind, buyer, data):
    model = SPECS[kind][0]
    rows = []
    try:
        reader = csv.DictReader(
            io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True
        )
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields) or set(fields) - model.model_fields.keys():
            raise HTTPException(422, "Unexpected or duplicate CSV columns.")
        for line, raw in enumerate(reader, 2):
            if len(rows) >= MAX_ROWS:
                raise HTTPException(
                    413, "Split file into batches of at most 2000 rows."
                )
            if (
                None in raw
                or None in raw.values()
                or any(v != v.strip() or not v.isprintable() for v in raw.values() if v)
            ):
                raise HTTPException(422, f"Malformed CSV record {line}.")
            try:
                values = {k: v for k, v in raw.items() if v}
                for field in ("event_ts", "click_ts"):
                    if field in values:
                        stamp = datetime.fromisoformat(values[field])
                        if (
                            stamp.tzinfo is None
                            or stamp > datetime.now(UTC)
                            or stamp.year < 1970
                        ):
                            raise ValueError("Bad timestamp")
                        values[field] = stamp
                row = model.model_validate(values).model_dump()
            except ValidationError as exc:
                field = exc.errors(include_input=False)[0]["loc"]
                raise HTTPException(
                    422,
                    f"Invalid {field[0] if field else 'field combination'} at record {line}.",
                ) from None
            except ValueError:
                raise HTTPException(
                    422, f"Invalid timestamp at record {line}."
                ) from None
            if row["buyer_id"] != buyer:
                raise HTTPException(403, "CSV buyer does not match credential.")
            if kind == "conversions":
                row["source_type"] = "manual_csv"
                row["event_time_inferred"] = False
                row["buyer_verified"] = True
            rows.append(row)
    except (csv.Error, UnicodeError):
        raise HTTPException(422, "Invalid UTF-8 CSV.") from None
    if not rows:
        raise HTTPException(422, "No data rows.")
    return rows


async def import_csv(kind, buyer, data, commit=False):
    _, table, keys = SPECS[kind]
    rows = parse_rows(kind, buyer, data)
    # Identifiers are exclusively declared model fields, never CSV headings.
    cols = ",".join(rows[0])
    insert = f"INSERT INTO {table} ({cols}) VALUES ({','.join(['%s'] * len(rows[0]))}) ON CONFLICT DO NOTHING"

    def db_column(name):
        return "coalesce(provider_event_id,event_id)" if name == "event_id" else name

    projection = ",".join(f"{db_column(k)} AS {k}" for k in rows[0])
    lookup = f"SELECT {projection} FROM {table} WHERE " + " AND ".join(
        db_column(k) + "=%s" for k in keys
    )

    def run(conn):
        with conn.transaction(force_rollback=not commit):
            conn.execute("SET LOCAL lock_timeout='3s'")
            seat = conn.execute(
                "SELECT currency_code FROM buyer_seats WHERE buyer_id=%s AND active",
                (buyer,),
            ).fetchone()
            if not seat:
                raise HTTPException(403, "Active buyer required.")
            retention = (
                conn.execute(
                    """
                SELECT raw_retention_days,summary_retention_days FROM retention_config
                WHERE seat_id::text=%s OR seat_id IS NULL
                ORDER BY seat_id IS NULL, updated_at DESC LIMIT 1
            """,
                    (buyer,),
                ).fetchone()
                or {}
            )
            days = (
                retention.get("summary_retention_days", 365)
                if kind == "placements"
                else retention.get("raw_retention_days", 90)
            )
            today = datetime.now(UTC).date()
            cutoff = today - timedelta(days=days) if days else None
            inserted = 0
            for line, row in enumerate(rows, 2):
                day = row.get("metric_date")
                if day is None:
                    day = (
                        (row.get("click_ts") or row["event_ts"]).astimezone(UTC).date()
                    )
                if day > today or (cutoff and day < cutoff):
                    raise HTTPException(
                        422, f"Record {line} is outside the permitted retention period."
                    )
                if conn.execute(insert, tuple(row.values())).rowcount:
                    inserted += 1
                elif (
                    conn.execute(lookup, tuple(row[k] for k in keys)).fetchone() != row
                ):
                    raise HTTPException(
                        409,
                        f"Conflicting existing or repeated key at record {line}. Batch rolled back.",
                    )
            result = {
                "buyer_id": buyer,
                "kind": kind,
                "committed": commit,
                "new_rows": inserted,
                "duplicates": len(rows) - inserted,
                "buyer_currency": seat["currency_code"],
            }
            if kind != "placements":
                condition = (
                    "e.click_id=ANY(%s)"
                    if kind == "clicks"
                    else "e.source_type='manual_csv' AND coalesce(e.provider_event_id,e.event_id)=ANY(%s)"
                )
                matches = conn.execute(
                    f"""
                    SELECT j.reason,count(*) n FROM conversion_events e
                    JOIN conversion_attribution_joins j ON j.conversion_event_id=e.id AND j.buyer_id=e.buyer_id
                    WHERE e.buyer_id=%s AND j.join_mode='exact_clickid' AND {condition} GROUP BY j.reason
                """,
                    (buyer, [r[keys[-1]] for r in rows]),
                ).fetchall()
                result["event_matches"] = {r["reason"]: r["n"] for r in matches}
            return result

    return await pg_transaction_async(run)
