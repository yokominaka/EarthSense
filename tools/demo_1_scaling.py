#!/usr/bin/env python3
"""Viva Demo 1 — Scaling: 1 worker vs 4 workers processing 50 batches.

Steps:
1. Scale to 1 worker with DEMO_DELAY_SECONDS=0.5, queue 50 batches, time until drained.
2. Scale to 4 workers with DEMO_DELAY_SECONDS=0.5, queue 50 batches, time until drained.
3. Print speedup and restore 4 workers with DEMO_DELAY_SECONDS=0.
"""

import argparse
import time

from demo_helpers import GRAFANA_PORT, run_in_ingestor, set_workers, wait_for_queue_empty


def queue_batches(tag: str, count: int) -> None:
    code = f"""
from run_once import stage_and_queue
sample = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "PK-SCALE-{{i:03d}},41 km NW of Chitral,22/12/2026,15:00:00,PKT,35.85,71.78,18,km,3.5,ML,reviewed\\n"
)
for i in range({count}):
    raw = sample.format(i=i).encode("utf-8")
    stage_and_queue("csv_bulletin", f"demo1_{tag}_{{i:03d}}.csv", raw)
print("Queued {count} batches ({tag})")
"""
    print(run_in_ingestor(code))


def main() -> None:
    parser = argparse.ArgumentParser(description="Demo 1: Scaling (1 worker vs 4 workers)")
    parser.add_argument("--batches", type=int, default=50, help="Number of batches per run (default: 50)")
    parser.add_argument("--delay", type=float, default=0.5, help="Per-batch delay in seconds (default: 0.5)")
    args = parser.parse_args()

    print("=== DEMO 1: SCALING (1 worker vs 4 workers) ===")
    print(f"Tip: Watch Grafana throughput panel at http://43.204.216.89:{GRAFANA_PORT}/d/earthsense-health/earthsense-pipeline-health")
    stamp = int(time.time())

    try:
        # Run A: 1 worker
        set_workers(replicas=1, delay_seconds=args.delay)
        wait_for_queue_empty(timeout_sec=60)
        t0 = time.perf_counter()
        queue_batches(f"1w_{stamp}", args.batches)
        wait_for_queue_empty(timeout_sec=240)
        elapsed_1 = time.perf_counter() - t0
        print(f"[1 worker ] {args.batches} batches finished in {elapsed_1:.1f}s")

        # Run B: 4 workers
        set_workers(replicas=4, delay_seconds=args.delay)
        wait_for_queue_empty(timeout_sec=60)
        t1 = time.perf_counter()
        queue_batches(f"4w_{stamp}", args.batches)
        wait_for_queue_empty(timeout_sec=240)
        elapsed_4 = time.perf_counter() - t1
        print(f"[4 workers] {args.batches} batches finished in {elapsed_4:.1f}s")

        speedup = elapsed_1 / elapsed_4 if elapsed_4 > 0 else 0.0
        print(f"\nRESULT: 4 workers were {speedup:.2f}x faster ({elapsed_1:.1f}s -> {elapsed_4:.1f}s)!")
    finally:
        print("\nRestoring default 4 workers (DEMO_DELAY_SECONDS=0)...")
        set_workers(replicas=4, delay_seconds=0)


if __name__ == "__main__":
    main()
