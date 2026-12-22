#!/usr/bin/env python3
"""Viva Demo 2 — Fault Tolerance: kill a worker mid-batch; another finishes it.

Steps:
1. Set DEMO_DELAY_SECONDS=6 on the 4 workers so a batch stays in 'processing'.
2. Queue 1 unique batch and wait until a worker starts processing it (attempts=1).
3. Find which worker container holds that batch and `docker kill` it mid-batch.
4. Confirm RabbitMQ redelivers the unacked message to another worker, which
   completes the batch with status='done' and attempts=2.
5. Restore all 4 workers with DEMO_DELAY_SECONDS=0.
"""

import time

from demo_helpers import compose, psql_query, run_cmd, run_in_ingestor, set_workers


def find_busy_worker(marker: str) -> str | None:
    """Find which worker container logged the given unique batch filename."""
    ps = compose("ps", "-q", "worker")
    container_ids = [c.strip() for c in ps.stdout.splitlines() if c.strip()]
    for cid in container_ids:
        logs = run_cmd(["docker", "logs", "--since", "30s", cid], check=False)
        combined = logs.stdout + logs.stderr
        if marker in combined:
            name = run_cmd(["docker", "inspect", "-f", "{{.Name}}", cid]).stdout.strip().lstrip("/")
            return name
    return None


def main() -> None:
    print("=== DEMO 2: FAULT TOLERANCE (kill worker mid-batch) ===")
    stamp = int(time.time())
    filename = f"demo2_crash_{stamp}.csv"
    event_id = f"PK-CRASH-{stamp}"

    try:
        set_workers(replicas=4, delay_seconds=6.0)

        print(f"-> Queueing single batch {filename} ({event_id})...")
        run_in_ingestor(
            f"""
from run_once import stage_and_queue
raw = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "{event_id},30 km N of Gilgit,22/12/2026,15:10:00,PKT,35.92,74.31,15,km,4.6,ML,preliminary\\n"
).encode("utf-8")
stage_and_queue("csv_bulletin", "{filename}", raw)
"""
        )

        # Wait until a worker picks up the batch and sets status='processing'
        victim = None
        for _ in range(30):
            row = psql_query(
                f"SELECT status, attempts FROM batches WHERE file_path LIKE '%{filename}';"
            )
            victim = find_busy_worker(filename)
            if row.startswith("processing|1") and victim:
                print(f"-> Batch is IN-PROGRESS on {victim} ({row}) — killing {victim} NOW!")
                run_cmd(["docker", "kill", victim])
                break
            time.sleep(0.3)

        if not victim:
            raise RuntimeError("Could not catch the batch mid-processing before it finished.")

        # Wait for a surviving worker to receive the redelivered message and finish it
        print("-> Waiting for RabbitMQ redelivery to a surviving worker...")
        final_row = ""
        for _ in range(60):
            final_row = psql_query(
                f"SELECT status, attempts, rows_written FROM batches WHERE file_path LIKE '%{filename}';"
            )
            if final_row.startswith("done|"):
                break
            time.sleep(0.5)

        ev_row = psql_query(
            f"SELECT event_id, region, title, size_value, severity_level FROM events WHERE event_id = '{event_id}';"
        )
        print(f"-> Final batch row (status|attempts|rows_written): {final_row}")
        print(f"-> Stored event row: {ev_row}")

        assert final_row == "done|2|1", f"Expected done|2|1, got {final_row}"
        assert ev_row, "Event was not stored!"
        print("\nRESULT: Killed worker mid-batch -> RabbitMQ redelivered -> surviving worker finished it (attempts=2)!")
    finally:
        print("\nRestoring all 4 workers (DEMO_DELAY_SECONDS=0)...")
        set_workers(replicas=4, delay_seconds=0)


if __name__ == "__main__":
    main()
