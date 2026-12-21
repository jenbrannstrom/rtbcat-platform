"""Business logic for applying pretargeting changes and rollbacks."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, TYPE_CHECKING

from googleapiclient.errors import HttpError

from collectors import PretargetingClient
from services.changes_service import ChangesService
from services.pretargeting_service import PretargetingService, build_config_row
from services.snapshots_service import SnapshotsService
from utils.list_payloads import parse_list_payload

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from services.seats_service import SeatsService


class ActionsService:
    """Service layer for apply/suspend/activate/rollback workflows."""

    def __init__(
        self,
        changes_service: ChangesService | None = None,
        pretargeting_service: PretargetingService | None = None,
        snapshots_service: SnapshotsService | None = None,
        seats_service: "SeatsService | None" = None,
    ) -> None:
        self._changes = changes_service or ChangesService()
        self._pretargeting = pretargeting_service or PretargetingService()
        self._snapshots = snapshots_service or SnapshotsService()
        # Lazily import to avoid circular imports
        if seats_service is None:
            from services.seats_service import SeatsService
            seats_service = SeatsService()
        self._seats = seats_service

    @staticmethod
    def _parse_json_list(value: Any) -> list:
        parsed = parse_list_payload(value)
        if parsed:
            return parsed
        if value not in (None, "", "[]", "{}"):
            logger.warning(
                "Failed to parse list payload in ActionsService; defaulting to []",
                extra={"value_preview": str(value)[:120]},
            )
        return []

    @staticmethod
    def _resolve_major_change_type(changes: list[dict[str, Any]]) -> str:
        publisher_change_types = {"add_publisher", "remove_publisher", "set_publisher_mode"}
        categories: set[str] = set()
        for change in changes:
            change_type = str(change.get("change_type") or "")
            if change_type == "set_maximum_qps":
                categories.add("qps")
            elif change_type in publisher_change_types:
                categories.add("publisher")
            else:
                categories.add("targeting")
        if not categories:
            return "none"
        if len(categories) == 1:
            return next(iter(categories))
        return "mixed"

    async def _get_pretargeting_client(
        self,
        billing_id: str,
    ) -> tuple[PretargetingClient, Any, str]:
        config = await self._pretargeting.get_config(billing_id)
        if not config:
            raise ValueError(f"Config not found for billing_id: {billing_id}")

        bidder_id = config["bidder_id"]
        config_id = config["config_id"]

        # Use the service account that owns this config's bidder. Falling back to
        # the first active account only makes sense for single-account installs.
        service_account = await self._seats.get_service_account_for_bidder(str(bidder_id))
        if service_account is None:
            accounts = await self._seats.get_service_accounts(active_only=True)
            if not accounts:
                raise ValueError("No service account configured")
            if len(accounts) != 1:
                raise ValueError(
                    f"No service account linked to bidder {bidder_id}; link one before applying changes."
                )
            service_account = accounts[0]
            logger.warning(
                "No service account linked to bidder %s; falling back to %s",
                bidder_id, service_account.display_name,
            )
        if not service_account.credentials_path:
            raise ValueError("Credentials path not configured")

        creds_path = Path(service_account.credentials_path).expanduser()
        if not creds_path.exists():
            raise ValueError("Credentials file not found")

        client = PretargetingClient(
            credentials_path=str(creds_path),
            account_id=bidder_id,
        )
        return client, config_id, bidder_id

    async def apply_pending_change(
        self,
        billing_id: str,
        change_id: int,
        dry_run: bool,
        refresh_local: bool = True,
        actor: str = "system",
    ) -> dict[str, Any]:
        change = await self._changes.get_pending_change(change_id)
        if not change or change["billing_id"] != billing_id:
            raise ValueError("Pending change not found")
        if change["status"] != "pending":
            raise ValueError(f"Change is not pending: {change['status']}")

        if dry_run:
            return {
                "status": "dry_run",
                "change_id": change_id,
                "dry_run": True,
                "message": f"Would apply {change['change_type']}: {change['value']} to {change['field_name']}",
            }

        client, config_id, bidder_id = await self._get_pretargeting_client(billing_id)
        await self._patch_changes([change], client, config_id, billing_id)

        await self._changes.mark_pending_change_applied(change_id, applied_by=actor)
        local_refresh_succeeded = None
        if refresh_local:
            local_refresh_succeeded = await self._refresh_local_config(client, config_id, bidder_id, billing_id)
        await self._pretargeting.add_history(
            config_id=str(config_id),
            bidder_id=str(bidder_id),
            change_type="api_write",
            field_changed=change["field_name"],
            old_value=None,
            new_value=f"{change['change_type']}:{change['value']}",
            changed_by=actor,
            change_source="api",
        )

        return {
            "status": "applied",
            "change_id": change_id,
            "dry_run": False,
            "local_refresh_succeeded": local_refresh_succeeded,
            "message": f"Successfully applied {change['change_type']}: {change['value']}",
        }

    async def apply_all_pending_changes(
        self,
        billing_id: str,
        dry_run: bool,
        actor: str = "system",
    ) -> dict[str, Any]:
        # Never push a cached list that may include cancelled changes.
        ChangesService.clear_list_pending_changes_cache()
        changes = await self._changes.list_pending_changes(
            billing_id=billing_id, status="pending", limit=501
        )
        if not changes:
            return {
                "status": "no_changes",
                "dry_run": dry_run,
                "changes_applied": 0,
                "changes_failed": 0,
                "message": "No pending changes to apply",
            }

        if len(changes) > 500:
            raise ValueError("More than 500 pending changes. Split the batch before applying.")

        # Service returns newest-first; apply oldest-first for deterministic batches.
        changes = list(reversed(changes))
        major_change_type = self._resolve_major_change_type(changes)

        if dry_run:
            change_list = [f"{c['change_type']}: {c['value']}" for c in changes]
            return {
                "status": "dry_run",
                "dry_run": True,
                "changes_applied": 0,
                "changes_failed": 0,
                "message": f"Would apply {len(changes)} changes: {', '.join(change_list)}",
            }

        before_snapshot = await self._snapshots.create_snapshot(
            billing_id=billing_id,
            snapshot_name="Auto-snapshot before changes",
            snapshot_type="before_change",
            notes="Created before applying pending changes",
        )
        snapshot_id = (
            before_snapshot.get("id")
            if isinstance(before_snapshot, dict)
            else before_snapshot if isinstance(before_snapshot, int) else None
        )

        local_refresh_succeeded = None
        error = None
        try:
            client, config_id, bidder_id = await self._get_pretargeting_client(billing_id)
            await self._patch_changes(changes, client, config_id, billing_id)
        except Exception as exc:
            error = str(exc)
            logger.exception("Failed to apply pending changes for billing %s", billing_id)

        applied = len(changes) if error is None else 0
        failed = len(changes) - applied
        commit_changes = []
        for change in changes:
            record = {key: change.get(key) for key in ("change_type", "field_name", "value", "reason")}
            record["change_id"] = change["id"]
            record["status"] = "applied" if applied else "failed"
            if applied:
                await self._changes.mark_pending_change_applied(change["id"], applied_by=actor)
            else:
                record["error"] = error
            commit_changes.append(record)
        if applied:
            local_refresh_succeeded = await self._refresh_local_config(client, config_id, bidder_id, billing_id)

        config = await self._pretargeting.get_config(billing_id)
        config_id = str(config.get("config_id")) if config and config.get("config_id") else None
        bidder_id = str(config.get("bidder_id")) if config and config.get("bidder_id") else None
        if config_id and bidder_id:
            await self._pretargeting.add_history(
                config_id=config_id,
                bidder_id=bidder_id,
                change_type="major_commit",
                field_changed="batch",
                old_value=None,
                new_value=f"{major_change_type}:{applied}/{len(changes)}",
                changed_by=actor,
                change_source="api",
                raw_config_snapshot={
                    "major_change_type": major_change_type,
                    "total_changes": len(changes),
                    "changes_applied": applied,
                    "changes_failed": failed,
                    "changes": commit_changes,
                },
            )

        if applied > 0 and snapshot_id:
            try:
                summary_items = [
                    f"{c.get('change_type')}: {c.get('value')}"
                    for c in changes[:5]
                ]
                if len(changes) > 5:
                    summary_items.append(f"+{len(changes) - 5} more")
                changes_summary = ", ".join(summary_items)
                comparison_name = f"Push ({applied} change{'s' if applied != 1 else ''})"
                await self._snapshots.create_comparison(
                    billing_id=billing_id,
                    comparison_name=comparison_name,
                    before_snapshot_id=snapshot_id,
                    before_start_date=None,
                    before_end_date=None,
                    auto_created=True,
                    changes_summary=changes_summary,
                )
            except Exception:
                logger.warning(
                    "Auto-creating post-push comparison failed for billing %s (snapshot_id=%s)",
                    billing_id,
                    snapshot_id,
                    exc_info=True,
                )

        return {
            "status": "completed",
            "dry_run": False,
            "changes_applied": applied,
            "changes_failed": failed,
            "local_refresh_succeeded": local_refresh_succeeded,
            "message": f"Applied {applied} changes, {failed} failed",
        }

    async def suspend_config(self, billing_id: str, actor: str = "system") -> dict[str, Any]:
        await self._snapshots.create_snapshot(
            billing_id=billing_id,
            snapshot_name="Auto-snapshot before suspend",
            snapshot_type="before_change",
            notes="Automatically created before suspend operation",
        )

        client, config_id, bidder_id = await self._get_pretargeting_client(billing_id)
        try:
            await client.suspend_pretargeting_config(config_id)
        except HttpError as ex:
            if ex.resp.status == 404:
                logger.warning(
                    "Google returned 404 for config %s (billing %s, bidder %s) — marking inactive.",
                    config_id, billing_id, bidder_id,
                )
                await self._pretargeting.update_state(billing_id, "DELETED")
                raise ValueError(
                    "This pretargeting config is no longer available in Google. "
                    "Run Sync to refresh your settings."
                ) from ex
            raise
        await self._pretargeting.update_state(billing_id, "SUSPENDED")
        await self._pretargeting.add_history(
            config_id=str(config_id),
            bidder_id=str(bidder_id),
            change_type="state_change",
            field_changed="state",
            old_value="ACTIVE",
            new_value="SUSPENDED",
            changed_by=actor,
            change_source="api",
        )
        return {
            "status": "success",
            "billing_id": billing_id,
            "new_state": "SUSPENDED",
            "message": "Config suspended. Auto-snapshot created for rollback.",
        }

    async def activate_config(self, billing_id: str, actor: str = "system") -> dict[str, Any]:
        client, config_id, bidder_id = await self._get_pretargeting_client(billing_id)
        try:
            await client.activate_pretargeting_config(config_id)
        except HttpError as ex:
            if ex.resp.status == 404:
                logger.warning(
                    "Google returned 404 for config %s (billing %s, bidder %s) — marking inactive.",
                    config_id, billing_id, bidder_id,
                )
                await self._pretargeting.update_state(billing_id, "DELETED")
                raise ValueError(
                    "This pretargeting config is no longer available in Google. "
                    "Run Sync to refresh your settings."
                ) from ex
            raise
        await self._pretargeting.update_state(billing_id, "ACTIVE")
        await self._pretargeting.add_history(
            config_id=str(config_id),
            bidder_id=str(bidder_id),
            change_type="state_change",
            field_changed="state",
            old_value="SUSPENDED",
            new_value="ACTIVE",
            changed_by=actor,
            change_source="api",
        )
        return {
            "status": "success",
            "billing_id": billing_id,
            "new_state": "ACTIVE",
            "message": "Config activated. QPS consumption resumed.",
        }

    async def rollback_to_snapshot(
        self,
        billing_id: str,
        snapshot_id: int,
        dry_run: bool,
        reason: str | None = None,
        proposal_id: str | None = None,
        initiated_by: str | None = None,
    ) -> dict[str, Any]:
        snapshot = await self._snapshots.get_snapshot(snapshot_id)
        if not snapshot or snapshot["billing_id"] != billing_id:
            raise ValueError("Snapshot not found")

        current = await self._pretargeting.get_config(billing_id)
        if not current:
            raise ValueError("Config not found")

        current_sizes = set(self._parse_json_list(current.get("included_sizes")))
        snapshot_sizes = set(self._parse_json_list(snapshot.get("included_sizes")))
        current_geos = set(self._parse_json_list(current.get("included_geos")))
        snapshot_geos = set(self._parse_json_list(snapshot.get("included_geos")))
        current_formats = set(self._parse_json_list(current.get("included_formats")))
        snapshot_formats = set(self._parse_json_list(snapshot.get("included_formats")))

        changes: list[str] = []
        for size in snapshot_sizes - current_sizes:
            changes.append(f"add_size: {size}")
        for size in current_sizes - snapshot_sizes:
            changes.append(f"remove_size: {size}")
        for geo in snapshot_geos - current_geos:
            changes.append(f"add_geo: {geo}")
        for geo in current_geos - snapshot_geos:
            changes.append(f"remove_geo: {geo}")
        for fmt in snapshot_formats - current_formats:
            changes.append(f"add_format: {fmt}")
        for fmt in current_formats - snapshot_formats:
            changes.append(f"remove_format: {fmt}")
        if snapshot.get("state") and current.get("state") != snapshot.get("state"):
            changes.append(f"state: {current.get('state')} -> {snapshot.get('state')}")

        raw = current.get("raw_config") or {}
        if isinstance(raw, str):
            raw = json.loads(raw)
        publisher = raw.get("publisherTargeting") or {}
        mode = current.get("publisher_targeting_mode") or publisher.get("targetingMode")
        values = current.get("publisher_targeting_values") or publisher.get("values")
        restore_publishers = snapshot.get("publisher_targeting_mode") is not None or snapshot.get("publisher_targeting_values") is not None
        publisher_changed = restore_publishers and (
            (mode or "EXCLUSIVE") != (snapshot.get("publisher_targeting_mode") or "EXCLUSIVE")
        )
        if publisher_changed:
            changes.append(f"publisher_targeting_mode: {mode} -> {snapshot.get('publisher_targeting_mode')}")
        fields = [("excluded_geos", current.get("excluded_geos"))]
        if restore_publishers:
            fields.append(("publisher_targeting_values", values))
        for key, live in fields:
            old, target = set(parse_list_payload(live)), set(parse_list_payload(snapshot.get(key)))
            if old != target:
                if key == "publisher_targeting_values":
                    publisher_changed = True
                changes.append(f"{key}: {sorted(old)} -> {sorted(target)}")
        cap = current.get("maximum_qps", raw.get("maximumQps"))
        restore_cap = snapshot.get("qps_captured") or snapshot.get("maximum_qps") is not None
        cap_changed = restore_cap and str(cap) != str(snapshot.get("maximum_qps"))
        if cap_changed:
            changes.append(f"maximum_qps: {cap} -> {snapshot.get('maximum_qps')}")

        if not changes:
            return {
                "status": "no_changes",
                "dry_run": dry_run,
                "snapshot_id": snapshot_id,
                "changes_made": [],
                "message": "Config matches snapshot - no changes needed",
            }

        if dry_run:
            return {
                "status": "dry_run",
                "dry_run": True,
                "snapshot_id": snapshot_id,
                "changes_made": changes,
                "message": f"Would apply {len(changes)} changes to restore snapshot",
            }

        client, config_id, bidder_id = await self._get_pretargeting_client(billing_id)

        # A field outside the preview must never be overwritten by a restore.
        update_body: dict[str, Any] = {}
        if current_sizes != snapshot_sizes:
            dimensions = []
            for size in sorted(snapshot_sizes):
                width, height = map(int, size.split("x"))
                dimensions.append({"width": width, "height": height})
            update_body["includedCreativeDimensions"] = dimensions
        excluded = parse_list_payload(snapshot.get("excluded_geos"))
        if current_geos != snapshot_geos or set(excluded) != set(parse_list_payload(current.get("excluded_geos"))):
            update_body["geoTargeting"] = {"includedIds": sorted(snapshot_geos), "excludedIds": excluded}
        if current_formats != snapshot_formats:
            update_body["includedFormats"] = sorted(snapshot_formats)
        if cap_changed:
            update_body["maximumQps"] = snapshot.get("maximum_qps")
        if publisher_changed:
            update_body["publisherTargeting"] = {
                "targetingMode": snapshot.get("publisher_targeting_mode") or "EXCLUSIVE",
                "values": parse_list_payload(snapshot.get("publisher_targeting_values")),
            }
        if update_body:
            await client.patch_pretargeting_config(
                config_id=config_id,
                update_body=update_body,
                update_mask=",".join(update_body),
            )

        if snapshot.get("state") == "SUSPENDED" and current.get("state") == "ACTIVE":
            await client.suspend_pretargeting_config(config_id)
        elif snapshot.get("state") == "ACTIVE" and current.get("state") == "SUSPENDED":
            await client.activate_pretargeting_config(config_id)

        local_refresh_succeeded = await self._refresh_local_config(client, config_id, bidder_id, billing_id)

        history_payload = {
            "snapshot_id": snapshot_id,
            "proposal_id": proposal_id,
            "reason": reason,
            "initiated_by": initiated_by,
            "changes_made": changes,
        }
        history_id = await self._pretargeting.add_history(
            config_id=str(config_id),
            bidder_id=str(bidder_id),
            change_type="rollback",
            field_changed="all",
            old_value=None,
            new_value=f"snapshot_{snapshot_id}",
            changed_by=initiated_by or "system",
            change_source="optimizer" if proposal_id else "api",
            raw_config_snapshot=history_payload,
        )

        return {
            "status": "applied",
            "dry_run": False,
            "snapshot_id": snapshot_id,
            "changes_made": changes,
            "message": f"Rolled back to snapshot. Applied {len(changes)} changes.",
            "history_id": history_id,
            "local_refresh_succeeded": local_refresh_succeeded,
        }

    async def _refresh_local_config(
        self,
        client: PretargetingClient,
        config_id: str,
        bidder_id: str,
        billing_id: str,
    ) -> bool:
        """Store Google's current view of the config so the UI reflects the push.

        Refreshes the pretargeting_configs row (maximum QPS, sizes, geos,
        formats, raw_config), which otherwise only changes on a sync. The
        pretargeting_publishers table is still rewritten only by the sync
        endpoint, which the dashboard calls after a push with the config's
        billing_id. A failure here must not undo an already-applied change, so
        it is logged and reported separately from the Google write result.
        """
        try:
            live = await client.get_pretargeting_config_by_id(str(config_id))
            if not live:
                logger.warning(
                    "Config %s (billing %s) not returned by Google after apply; local row left as-is",
                    config_id, billing_id,
                )
                return False
            if (
                str(live.get("configId")) != str(config_id)
                or str(live.get("billingId") or "").strip() != str(billing_id)
            ):
                raise ValueError("Google refresh returned a different config or missing billing ID")
            await self._pretargeting.save_config(build_config_row(str(bidder_id), live))
            return True
        except Exception:
            logger.exception(
                "Applied change to config %s (billing %s) but failed to refresh the local row",
                config_id, billing_id,
            )
            return False

    @staticmethod
    async def _patch_changes(changes, client: PretargetingClient, config_id: str, billing_id: str) -> None:
        """Fold oldest-first changes into one Google update mask and one PATCH."""
        current = {}
        if any(c["change_type"] != "set_maximum_qps" for c in changes):
            current = await client.get_pretargeting_config_by_id(config_id)
            if (not current or str(current.get("billingId")) != str(billing_id)
                    or str(current.get("configId")) != str(config_id)):
                raise ValueError("Cannot verify pretargeting config")
        body = {}
        for change in changes:
            kind = change["change_type"]
            value = str(change["value"]).strip()
            if not value:
                raise ValueError("Empty targeting value")
            if kind == "set_maximum_qps":
                if int(value) < 0:
                    raise ValueError("QPS limit must be >= 0")
                body["maximumQps"] = int(value)
                continue
            if kind == "set_publisher_mode":
                if value not in ("INCLUSIVE", "EXCLUSIVE"):
                    raise ValueError("Invalid publisher targeting mode")
                body["publisherTargeting"] = {"targetingMode": value, "values": []}
                continue
            operation, _, field = kind.partition("_")
            if operation not in ("add", "remove"):
                raise ValueError(f"Unsupported change type: {kind}")
            if field in ("geo", "excluded_geo"):
                geo = current.get("geoTargeting") or {}
                target = body.setdefault("geoTargeting", {
                    k: list(geo.get(k) or []) for k in ("includedIds", "excludedIds")
                })
                items = target["includedIds" if field == "geo" else "excludedIds"]
            elif field == "publisher":
                pub = current.get("publisherTargeting") or {}
                items = body.setdefault("publisherTargeting", {
                    "targetingMode": pub.get("targetingMode") or "EXCLUSIVE",
                    "values": list(pub.get("values") or []),
                })["values"]
            elif field in ("size", "format"):
                key = "includedFormats" if field == "format" else "includedCreativeDimensions"
                items = body.setdefault(key, list(current.get(key) or []))
                if field == "size":
                    width, height = map(int, value.split("x"))
                    value = {"width": width, "height": height}
            else:
                raise ValueError(f"Unsupported change type: {kind}")
            if operation == "add" and value not in items:
                items.append(value)
            if operation == "remove" and value in items:
                items.remove(value)
        await client.patch_pretargeting_config(
            config_id=config_id, update_body=body, update_mask=",".join(body)
        )
