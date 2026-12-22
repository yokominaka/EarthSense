#!/usr/bin/env python3
"""Viva Demo 4 — Decoupling: stop PostgreSQL, keep staging & queueing, then recover.

Steps:
1. Stop PostgreSQL (`docker compose stop postgres`).
2. Queue 25 batches via ingestor while PostgreSQL is down -> staging & queue grow.
3. Wait for Grafana `QueueBacklog` alert to fire (depth > 20 for 60s), unless --skip-alert.
4. Restart PostgreSQL -> workers automatically register missing batches, drain
   `batches.raw` to 0, and leave `batches.dlq` at 0 (nothing dead-lettered).
"""

import argparse
import time

from demo_helpers import (
    GRAFANA_PORT,
    compose,
    queue_depths,
    run_in_ingestor,
    wait_for_alert_state,
    wait_for_queue_empty,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Demo 4: Decoupling (Postgres outage & recovery)")
    parser.add_argument("--batches", type=int, default=25, help="Batches to queue while Postgres is down")
    parser.add_argument("--skip-alert", action="store_true", help="Skip waiting 60s for QueueBacklog alert")
    args = parser.parse_args()

    print("=== DEMO 4: DECOUPLING (PostgreSQL down -> queue grows -> catch-up) ===")
    print(f"Tip: Watch Queue Depth & QueueBacklog alert at http://localhost:{GRAFANA_PORT}")
    stamp = int(time.time())

    try:
        print("-> Stopping PostgreSQL...")
        compose("stop", "postgres")

        print(f"-> Staging & queueing {args.batches} batches while PostgreSQL is DOWN...")
        run_in_ingestor(
            f"""
from run_once import save_raw_atomically, register_batch_best_effort, publish_batch_message, utc_now_parts
sample = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "PK-DEC-{stamp}-{{i:02d}},25 km S of Quetta,22/12/2026,15:20:00,PKT,30.18,66.97,14,km,4.2,ML,preliminary\\n"
)
# Show best-effort Postgres attempt on the first batch, then stage+queue all batches cleanly
created_at, _ = utc_now_parts()
for i in range({args.batches}):
    raw = sample.format(i=i).encode("utf-8")
    path = save_raw_atomically("csv_bulletin", f"demo4_{stamp}_{{i:02d}}.csv", raw)
    if i == 0:
        register_batch_best_effort("csv_bulletin", path, created_at)
    publish_batch_message(path, "csv_bulletin", created_at)
print("Staged and queued {args.batches} batches while Postgres is stopped.")
"""
        )

        depths_down = queue_depths()
        print(f"-> Queue depths while Postgres is DOWN: {depths_down}")
        assert depths_down["batches.raw"] >= 20, f"Expected backlog >= 20, got {depths_down}"
        assert depths_down["batches.dlq"] == 0, f"Expected 0 in DLQ during outage, got {depths_down}"

        if not args.skip_alert:
            print("-> Waiting for Grafana QueueBacklog alert to fire (>20 for 60s)...")
            state = wait_for_alert_state("QueueBacklog", "firing", timeout_sec=120)
            print(f"-> Grafana QueueBacklog state: {state}")
            assert state == "firing", f"Expected QueueBacklog=firing, got {state}"

        print("-> Starting PostgreSQL back up...")
        compose("start", "postgres")
        # Wait until Postgres is healthy and workers drain the entire backlog
        elapsed = wait_for_queue_empty(timeout_sec=120, poll_sec=1.0)
        depths_up = queue_depths()
        print(f"-> Backlog drained in {elapsed:.1f}s! Queue depths now: {depths_up}")
        assert depths_up["batches.dlq"] == 0, f"Unexpected DLQ messages after recovery: {depths_up}"

        if not args.skip_alert:
            print("-> Waiting for Grafana QueueBacklog alert to clear...")
            cleared = wait_for_alert_state("QueueBacklog", "inactive", timeout_sec=90)
            print(f"-> Grafana QueueBacklog state after recovery: {cleared}")
            assert cleared == "inactive", f"Expected QueueBacklog=inactive, got {cleared}"

        print("\nRESULT: Ingestor kept staging/queueing while Postgres was down; workers caught up with 0 dead-letters!")
    finally:
        # Always guarantee PostgreSQL is running when the script exits
        compose("start", "postgres", check=False)


if __name__ == "__main__":
    main()
