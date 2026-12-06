#!/usr/bin/env python3
"""poll_worker.py - poll the portal Spaces bucket and process new uploads.

Architecture decision: POLL, not webhooks. The box is behind Tailscale with
zero inbound ports; polling is outbound-only HTTPS and self-healing (a missed
cycle is caught by the next one). The bucket is the BGC portal's own
(uploads arrive via the portal's signed-PUT + ClamAV + confirm flow), so this
worker treats it as READ-ONLY for portal-managed prefixes and writes only to
its own reports/ and errors/ prefixes. Portal DB keys are never moved.

Layout (portal, nyc3):
  documents/{userId}/{taxYear}/{id}   <- poll this (confirmed uploads)
  reports/{userId}/{taxYear}/{id}.html/.json  <- worker writes here
  pending/, returns/, receipts/       <- never touched

State: SQLite (jobs table, one row per Spaces key) makes the poll idempotent
and crash-safe. Env vars: SPACES_ENDPOINT, SPACES_BUCKET, SPACES_KEY,
SPACES_SECRET, plus optional POLL_INTERVAL (default 60s), POLL_PREFIX,
STATE_DB, WORK_DIR.

Usage:
  python pipeline/poll_worker.py --once      # one pass (systemd timer friendly)
  python pipeline/poll_worker.py             # loop forever (systemd service)
"""

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent))
from process_bundle import process_file
from report_builder import render_report

IGNORED_PREFIXES = ("pending/", "returns/", "receipts/", "reports/", "errors/")
# NOTE: portal object keys are extensionless cuids/UUIDs (documents/{userId}/{taxYear}/{id})
# - the suffix filter from v1 is GONE and was a real bug: it silently skipped every
# real portal upload. The portal's confirm flow already guarantees allowed MIME types.
MAX_ATTEMPTS = 3


def env(name, default=None):
    v = os.environ.get(name) or default
    if not v:
        raise SystemExit(f"ERROR: env {name} is required")
    return v


def make_client():
    return boto3.client(
        "s3",
        endpoint_url=env("SPACES_ENDPOINT"),
        region_name=os.environ.get("SPACES_REGION", "nyc3"),
        aws_access_key_id=env("SPACES_KEY"),
        aws_secret_access_key=env("SPACES_SECRET"),
        config=boto3.session.Config(
            s3={"addressing_style": "path"}, retries={"max_attempts": 3}
        ),
    )


def init_state(db_path: str):
    conn = sqlite3.connect(db_path)
    conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
        key TEXT PRIMARY KEY, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
        error TEXT, report_key TEXT, updated_at TEXT)""")
    conn.commit()
    return conn


def known(conn, key: str) -> str | None:
    row = conn.execute("SELECT status FROM jobs WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def list_new_documents(client, bucket, prefix):
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/"):
                continue
            if any(key.startswith(p) for p in IGNORED_PREFIXES):
                continue
            yield key


def report_key_for(source_key: str) -> str:
    # documents/{userId}/{taxYear}/{id} -> reports/{userId}/{taxYear}/{id}
    parts = source_key.split("/")
    if len(parts) >= 2:
        return "reports/" + "/".join(parts[1:]) + ".html"
    return "reports/" + source_key + ".html"


def process_key(client, bucket, key: str, work_dir: Path, ollama_dpi: int) -> tuple[str, str]:
    """Download -> bundle -> report -> upload. Returns (report_key, error)."""
    tmp = work_dir / Path(key).name
    client.download_file(bucket, key, str(tmp))
    try:
        bundle = process_file(tmp, dpi=ollama_dpi, source_key=key)
        html_text = render_report(bundle)
        rkey = report_key_for(key)
        client.put_object(
            Bucket=bucket, Key=rkey, Body=html_text.encode("utf-8"),
            ContentType="text/html; charset=utf-8",
        )
        client.put_object(
            Bucket=bucket, Key=rkey.removesuffix(".html") + ".json",
            Body=json.dumps(bundle, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
        return rkey, ""
    finally:
        tmp.unlink(missing_ok=True)


def run_once(conn, client, bucket, prefix, work_dir, dpi) -> int:
    processed = 0
    for key in list_new_documents(client, bucket, prefix):
        status = known(conn, key)
        if status in ("done", "failed_permanent"):
            continue
        attempts = conn.execute(
            "SELECT attempts FROM jobs WHERE key = ?", (key,)).fetchone()
        n = (attempts[0] if attempts else 0) + 1
        print(f"[worker] processing {key} (attempt {n})", flush=True)
        try:
            rkey, err = process_key(client, bucket, key, work_dir, dpi)
            conn.execute(
                "INSERT OR REPLACE INTO jobs (key, status, attempts, error, report_key, updated_at) "
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (key, "done" if not err else "error", n, err, rkey))
            conn.commit()
            if err:
                print(f"[worker] ERROR on {key}: {err}", flush=True)
            else:
                processed += 1
                print(f"[worker] report -> {rkey}", flush=True)
        except Exception as e:
            final = "failed_permanent" if n >= MAX_ATTEMPTS else "error"
            trace = traceback.format_exc()
            conn.execute(
                "INSERT OR REPLACE INTO jobs (key, status, attempts, error, report_key, updated_at) "
                "VALUES (?, ?, ?, ?, NULL, datetime('now'))",
                (key, final, n, trace[-4000:]))
            conn.commit()
            print(f"[worker] FAILED {key} ({final}): {trace}", flush=True)
    return processed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="single pass then exit")
    ap.add_argument("--interval", type=int,
                    default=int(os.environ.get("POLL_INTERVAL", "60")))
    ap.add_argument("--prefix", default=os.environ.get("POLL_PREFIX", "documents/"))
    ap.add_argument("--dpi", type=int, default=150)
    args = ap.parse_args()

    bucket = env("SPACES_BUCKET")
    state_db = os.environ.get("STATE_DB", str(Path(__file__).resolve().parent.parent / "worker_state.db"))
    work_dir = Path(os.environ.get("WORK_DIR", "/tmp/mukulai-worker"))
    work_dir.mkdir(parents=True, exist_ok=True)

    client = make_client()
    conn = init_state(state_db)
    print(f"[worker] polling s3://{bucket}/{args.prefix} "
          f"(state: {state_db})", flush=True)

    while True:
        n = run_once(conn, client, bucket, args.prefix, work_dir, args.dpi)
        if args.once:
            print(f"[worker] single pass complete: {n} report(s) generated", flush=True)
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
