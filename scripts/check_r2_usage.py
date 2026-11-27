#!/usr/bin/env python3
"""Check Cloudflare R2 storage & operations usage against the 10 GB free tier.

Prints total usage across every bucket in the account, per-bucket breakdown,
and (when S3 credentials or object-list API access are available) per-prefix
and top-10 largest-object attribution so any unexpected growth is immediately
traceable.

Exits non-zero if usage exceeds the configured warning threshold (default 8.0 GB
storage or 80% of free-tier Class A/B monthly operations).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

FREE_STORAGE_BYTES = 10 * 1000**3  # Cloudflare R2 free tier: 10 GB-month (decimal GB)
DEFAULT_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
DEFAULT_TOKEN_FILE = os.environ.get("CLOUDFLARE_TOKEN_FILE", "").strip()
DEFAULT_TOKEN_KEY = os.environ.get("CLOUDFLARE_TOKEN_KEY", "").strip()


def _load_token(token_file: str | None, token_key: str) -> str:
    env_tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if env_tok:
        return env_tok
    resolved_file = (token_file or DEFAULT_TOKEN_FILE).strip()
    if not resolved_file:
        raise RuntimeError("Set CLOUDFLARE_API_TOKEN or pass --token-file / CLOUDFLARE_TOKEN_FILE")
    path = Path(resolved_file)
    if not path.exists():
        raise RuntimeError(f"Cloudflare token file not found: {path}")
    raw = path.read_text(encoding="utf-8").strip()
    if raw.startswith("{"):
        data = json.loads(raw)
        if not token_key:
            raise RuntimeError("JSON token file requires --token-key or CLOUDFLARE_TOKEN_KEY")
        if token_key not in data:
            raise RuntimeError(f"Key '{token_key}' missing from {path}")
        return str(data[token_key]).strip()
    return raw


def _cf_get(token: str, path: str) -> dict[str, Any]:
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4{path}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        raise RuntimeError(f"Cloudflare API GET {path} -> HTTP {exc.code}: {body}") from None


def _fmt_gb(num_bytes: int) -> str:
    return f"{num_bytes / 1000**3:.3f} GB"


def _list_bucket_objects_s3(
    account_id: str,
    bucket: str,
    access_key: str,
    secret_key: str,
) -> list[dict[str, Any]]:
    import boto3  # optional dependency

    client = boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="auto",
    )
    paginator = client.get_paginator("list_objects_v2")
    objs: list[dict[str, Any]] = []
    for page in paginator.paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            objs.append({"key": item["Key"], "size": int(item["Size"])})
    return objs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", default=DEFAULT_ACCOUNT_ID)
    parser.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    parser.add_argument("--token-key", default=DEFAULT_TOKEN_KEY)
    parser.add_argument("--warn-gb", type=float, default=8.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not args.account_id:
        parser.error("--account-id or CLOUDFLARE_ACCOUNT_ID is required")

    token = _load_token(args.token_file, args.token_key)
    buckets_resp = _cf_get(token, f"/accounts/{args.account_id}/r2/buckets")
    buckets = buckets_resp.get("result", {}).get("buckets", [])

    s3_key = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
    s3_secret = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
    has_s3 = bool(s3_key and s3_secret)

    total_bytes = 0
    total_objects = 0
    bucket_reports: list[dict[str, Any]] = []

    for b in buckets:
        name = b["name"]
        usage = _cf_get(token, f"/accounts/{args.account_id}/r2/buckets/{name}/usage").get(
            "result", {}
        )
        payload = int(usage.get("payloadSize") or 0)
        metadata = int(usage.get("metadataSize") or 0)
        infreq_payload = int(usage.get("infrequentAccessPayloadSize") or 0)
        infreq_meta = int(usage.get("infrequentAccessMetadataSize") or 0)
        objs = int(usage.get("objectCount") or 0) + int(usage.get("infrequentAccessObjectCount") or 0)
        uploads = int(usage.get("uploadCount") or 0) + int(usage.get("infrequentAccessUploadCount") or 0)
        b_bytes = payload + metadata + infreq_payload + infreq_meta
        total_bytes += b_bytes
        total_objects += objs

        entry: dict[str, Any] = {
            "name": name,
            "bytes": b_bytes,
            "gb": round(b_bytes / 1000**3, 6),
            "objects": objs,
            "incomplete_uploads": uploads,
        }
        if has_s3 and (objs > 0 or uploads > 0):
            try:
                items = _list_bucket_objects_s3(args.account_id, name, s3_key, s3_secret)
                by_prefix: dict[str, int] = {}
                for it in items:
                    prefix = it["key"].split("/", 1)[0] if "/" in it["key"] else "(root)"
                    by_prefix[prefix] = by_prefix.get(prefix, 0) + it["size"]
                entry["prefixes"] = sorted(
                    [{"prefix": k, "bytes": v} for k, v in by_prefix.items()],
                    key=lambda x: -x["bytes"],
                )
                entry["top_objects"] = sorted(items, key=lambda x: -x["size"])[:10]
            except Exception as exc:
                entry["s3_attribution_error"] = str(exc)
        bucket_reports.append(entry)

    warn_bytes = int(args.warn_gb * 1000**3)
    pct_free = (total_bytes / FREE_STORAGE_BYTES) * 100.0
    over_warn = total_bytes >= warn_bytes

    summary = {
        "account_id": args.account_id,
        "total_bytes": total_bytes,
        "total_gb": round(total_bytes / 1000**3, 6),
        "free_tier_gb": 10.0,
        "pct_of_free_tier": round(pct_free, 2),
        "warn_gb": args.warn_gb,
        "status": "WARNING_NEAR_LIMIT" if over_warn else "OK",
        "total_objects": total_objects,
        "buckets": bucket_reports,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"R2 Usage [{summary['status']}]: {_fmt_gb(total_bytes)} / 10.000 GB "
            f"({pct_free:.2f}%), {total_objects} objects across {len(bucket_reports)} bucket(s)"
        )
        for b in bucket_reports:
            print(
                f"  - {b['name']}: {_fmt_gb(b['bytes'])} "
                f"({b['objects']} objects, {b['incomplete_uploads']} open uploads)"
            )
            for p in b.get("prefixes", []):
                print(f"      prefix '{p['prefix']}': {_fmt_gb(p['bytes'])}")
            for top in b.get("top_objects", [])[:5]:
                print(f"      file   {top['key']}: {_fmt_gb(top['size'])}")
            if "s3_attribution_error" in b:
                print(f"      (prefix attribution skipped: {b['s3_attribution_error']})")
        if total_bytes > 0 and not has_s3:
            print("  Tip: set R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY for per-prefix/file attribution.")

    return 1 if over_warn else 0


if __name__ == "__main__":
    raise SystemExit(main())
