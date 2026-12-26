#!/usr/bin/env python3
#person2
"""Viva Demo 5 — Observability & Poison Message (Grafana + Alerts).

Steps:
1. Print Grafana / Prometheus / Citizen UI URLs and current healthy alert states.
2. Drop a corrupt JSON poison file + a healthy CSV batch right behind it:
   - Poison file fails 3 attempts -> status='failed' -> lands in `batches.dlq`.
   - Healthy batch still finishes `done`.
   - `DeadLetterGrowing` alert fires in Grafana.
3. Stop 1 worker (`earthsense-worker-4`) -> `WorkerDown` alert fires in Grafana.
4. Recover both (restart `worker-4` + purge `batches.dlq`) -> both alerts clear!
"""

import time

from demo_helpers import (
    GRAFANA_PORT,
    PROMETHEUS_PORT,
    UI_PORT,
    compose,
    get_grafana_alerts,
    psql_query,
    queue_depths,
    run_cmd,
    run_in_ingestor,
    wait_for_alert_state,
)


def main() -> None:
    print("=== DEMO 5: OBSERVABILITY, POISON MESSAGE & ALERTS ===")
    print(f"  Citizen UI : http://localhost:{UI_PORT}")
    print(f"  Grafana    : http://localhost:{GRAFANA_PORT}")
    print(f"  Prometheus : http://localhost:{PROMETHEUS_PORT}")
    print(f"Initial Grafana alert states: {get_grafana_alerts()}")

    stamp = int(time.time())
    poison_name = f"demo5_poison_{stamp}.json"
    healthy_name = f"demo5_healthy_{stamp}.csv"
    healthy_id = f"PK-HEALTHY-{stamp}"

    # Discover a running worker container dynamically so this works from any clone folder name
    worker_ids = [c.strip() for c in compose("ps", "-q", "worker").stdout.splitlines() if c.strip()]
    if not worker_ids:
        raise RuntimeError("No running worker containers found!")
    worker_to_stop = run_cmd(["docker", "inspect", "-f", "{{.Name}}", worker_ids[-1]]).stdout.strip().lstrip("/")

    try:
        # Step 1: Drop corrupt poison file + healthy batch + stop 1 worker
        print(f"\n-> Dropping corrupt JSON poison file + healthy batch behind it, and stopping {worker_to_stop}...")
        run_in_ingestor(
            f"""
from run_once import stage_and_queue
stage_and_queue("eonet", "{poison_name}", b"{{corrupt json payload!!!")
healthy = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "{healthy_id},35 km NW of Delhi,22/12/2026,15:25:00,IST,28.61,77.21,12,km,4.3,ML,reviewed\\n"
).encode("utf-8")
stage_and_queue("csv_bulletin", "{healthy_name}", healthy)
"""
        )
        run_cmd(["docker", "stop", worker_to_stop])

        time.sleep(6)
        poison_row = psql_query(
            f"SELECT status, attempts, left(error_message, 50) FROM batches WHERE file_path LIKE '%{poison_name}';"
        )
        healthy_row = psql_query(
            f"SELECT status, attempts, rows_written FROM batches WHERE file_path LIKE '%{healthy_name}';"
        )
        print(f"-> Poison batch  (status|attempts|error): {poison_row}")
        print(f"-> Healthy batch (status|attempts|written): {healthy_row}")
        print(f"-> RabbitMQ queue depths: {queue_depths()}")

        assert poison_row.startswith("failed|3|"), f"Expected failed|3|..., got {poison_row}"
        assert healthy_row == "done|1|1", f"Expected healthy batch done|1|1, got {healthy_row}"

        # Step 2: Wait for DeadLetterGrowing and WorkerDown to fire in Grafana
        print("\n-> Waiting ~40s for DeadLetterGrowing & WorkerDown to fire in Grafana...")
        dl_state = wait_for_alert_state("DeadLetterGrowing", "firing", timeout_sec=90)
        wd_state = wait_for_alert_state("WorkerDown", "firing", timeout_sec=90)
        print(f"-> Grafana fired states: DeadLetterGrowing={dl_state}, WorkerDown={wd_state}")
        assert dl_state == "firing" and wd_state == "firing"

        # Step 3: Recover both and confirm alerts clear
        print("\n-> Recovering: restarting worker-4 and purging batches.dlq...")
        run_cmd(["docker", "start", worker_to_stop])
        compose("exec", "-T", "rabbitmq", "rabbitmqctl", "purge_queue", "batches.dlq")

        dl_clear = wait_for_alert_state("DeadLetterGrowing", "inactive", timeout_sec=60)
        wd_clear = wait_for_alert_state("WorkerDown", "inactive", timeout_sec=60)
        print(f"-> Grafana cleared states: DeadLetterGrowing={dl_clear}, WorkerDown={wd_clear}")
        assert dl_clear == "inactive" and wd_clear == "inactive"

        print("\nRESULT: Poison file went to DLQ after 3 tries while healthy batch succeeded; both alerts fired and cleared!")
    finally:
        run_cmd(["docker", "start", worker_to_stop], check=False)
        compose("exec", "-T", "rabbitmq", "rabbitmqctl", "purge_queue", "batches.dlq", check=False)


if __name__ == "__main__":
    main()
