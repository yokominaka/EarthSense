#!/usr/bin/env python3
"""Viva Demo 3 — Idempotency & Safe Revisions.

Steps:
1. Stage & queue a CSV batch containing 1 valid M5.4 quake + 1 impossible row.
2. Replay the exact same staged batch message -> confirm BOTH `events` and
   `rejected_rows` row counts stay completely unchanged.
3. Queue a newer revision (M5.4 -> M5.8, level 6 -> 7) -> confirm row updates
   in place (and watch the live Citizen UI update + fire Upgraded!).
4. Queue an older revision (M3.9, older timestamp) -> confirm it does NOT
   overwrite the newer M5.8 row.
"""

from datetime import datetime, timedelta, timezone
import time

from demo_helpers import UI_PORT, psql_query, run_in_ingestor, wait_for_queue_empty


def table_counts() -> tuple[int, int]:
    ev = int(psql_query("SELECT COUNT(*) FROM events;"))
    rej = int(psql_query("SELECT COUNT(*) FROM rejected_rows;"))
    return ev, rej


def main() -> None:
    print("=== DEMO 3: IDEMPOTENCY & SAFE REVISIONS ===")
    print(f"Tip: Keep http://localhost:{UI_PORT} open on the Pakistan tab to watch the live upgrade!")
    stamp = int(time.time())
    event_id = f"PK-IDEM-{stamp}"
    now_pkt = datetime.now(timezone.utc) + timedelta(hours=5)
    today_date = now_pkt.strftime("%d/%m/%Y")
    now_time = now_pkt.strftime("%H:%M:%S")

    before = table_counts()
    print(f"Before demo        -> events={before[0]}, rejected_rows={before[1]}")

    # Step 1: First batch (1 valid M5.4 + 1 impossible M15.0)
    f1 = run_in_ingestor(
        f"""
from run_once import stage_and_queue
raw = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "{event_id},41 km NW of Chitral,{today_date},{now_time},PKT,35.85,71.78,18,km,5.4,ML,preliminary\\n"
    "{event_id}-BAD,Bad Quake,{today_date},{now_time},PKT,35.85,71.78,18,km,15.0,ML,preliminary\\n"
).encode("utf-8")
print(stage_and_queue("csv_bulletin", "demo3_v1_{stamp}.csv", raw))
"""
    ).splitlines()[-1]
    wait_for_queue_empty(timeout_sec=30)
    time.sleep(1)

    after_first = table_counts()
    row_v1 = psql_query(
        f"SELECT event_id, size_value, severity_level, status FROM events WHERE event_id = '{event_id}';"
    )
    print(f"After 1st batch    -> events={after_first[0]}, rejected_rows={after_first[1]} | row={row_v1}")

    # Step 2: Replay the EXACT same staged file with the same/older created_at
    run_in_ingestor(
        f"""
from run_once import publish_batch_message
publish_batch_message("{f1}", "csv_bulletin", "2020-01-01T00:00:00Z")
"""
    )
    wait_for_queue_empty(timeout_sec=30)
    time.sleep(1)

    after_replay = table_counts()
    print(f"After replay       -> events={after_replay[0]}, rejected_rows={after_replay[1]}")
    assert after_replay == after_first, f"Replay changed counts: {after_first} -> {after_replay}"

    # Step 3: Newer revision (M5.4 -> M5.8, preliminary -> reviewed)
    time.sleep(2)
    run_in_ingestor(
        f"""
from run_once import stage_and_queue
raw = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "{event_id},41 km NW of Chitral,{today_date},{now_time},PKT,35.85,71.78,18,km,5.8,ML,reviewed\\n"
).encode("utf-8")
stage_and_queue("csv_bulletin", "demo3_v2_newer_{stamp}.csv", raw)
"""
    )
    wait_for_queue_empty(timeout_sec=30)
    time.sleep(1)
    row_v2 = psql_query(
        f"SELECT event_id, size_value, severity_level, status FROM events WHERE event_id = '{event_id}';"
    )
    print(f"After newer rev    -> {row_v2}  (upgraded M5.4 -> M5.8, level 6 -> 7)")
    assert row_v2 == f"{event_id}|5.8|7|reviewed", f"Unexpected newer revision row: {row_v2}"

    # Step 4: Older revision attempt (M3.9 with an older created_at timestamp)
    run_in_ingestor(
        f"""
from run_once import save_raw_atomically, publish_batch_message
raw = (
    "bulletin_id,place,date,time,time_zone,latitude,longitude,depth,depth_unit,magnitude,magnitude_scale,status\\n"
    "{event_id},Old Overwrite Attempt,{today_date},{now_time},PKT,35.85,71.78,18,km,3.9,ML,preliminary\\n"
).encode("utf-8")
path = save_raw_atomically("csv_bulletin", "demo3_v3_older_{stamp}.csv", raw)
publish_batch_message(path, "csv_bulletin", "2020-01-01T00:00:00Z")
"""
    )
    wait_for_queue_empty(timeout_sec=30)
    time.sleep(1)
    row_v3 = psql_query(
        f"SELECT event_id, size_value, severity_level, status FROM events WHERE event_id = '{event_id}';"
    )
    print(f"After older rev    -> {row_v3}  (unchanged!)")
    assert row_v3 == row_v2, f"Older revision overwrote newer row: {row_v3}"

    print("\nRESULT: Replay left both events & rejected_rows counts unchanged; newer revision won; older revision ignored!")


if __name__ == "__main__":
    main()
