# EarthSense — Viva Demo Runbook

Every demo below runs with **one command** from the project root and finishes in under two minutes. Keep these two browser tabs open side-by-side during the viva:

- **Citizen Dashboard:** `http://localhost:8088`
- **Grafana Health Dashboard:** `http://localhost:3001` (`admin` / password in `.env` → **EarthSense → EarthSense Pipeline Health**)
- *(Optional)* **Prometheus Targets:** `http://localhost:9090/targets`

---

## Before Starting

Make sure all 13 containers (including 4 workers) are running and healthy:

```bash
docker compose ps
```

---

## Demo 1 — Scaling (1 worker vs 4 workers)

**Command:**
```bash
python tools/demo_1_scaling.py
```

**What to show:**
- Watch Grafana's **Throughput per Worker (batches / min)** and **Queue Depth** panels.
- First, 1 worker drains 50 batches with a 0.5 s delay (~25–30 s).
- Next, 4 identical workers drain 50 batches in parallel (~7–9 s — roughly **3–4× faster**).

**What to say in the viva:**
> "Our workers are stateless and identical, pulling from the same durable RabbitMQ queue with `prefetch_count=1`. Scaling from 1 to 4 replicas cuts processing time by nearly 4× with zero code changes, and Prometheus discovers all 4 replicas automatically through Docker DNS."

---

## Demo 2 — Fault Tolerance (kill a worker mid-batch)

**Command:**
```bash
python tools/demo_2_fault_tolerance.py
```

**What to show:**
- The script queues one batch with a 6 s delay, waits until a worker marks it `processing` (`attempts=1`), and runs `docker kill` on that exact worker mid-batch.
- RabbitMQ detects the dropped connection (the batch was never acknowledged) and redelivers it to a surviving worker, which finishes it (`status=done`, `attempts=2`).

**What to say in the viva:**
> "Workers use manual acknowledgement (`auto_ack=False`) and call `basic_ack` **last**, only after PostgreSQL commits. Killing a worker mid-batch never loses data—RabbitMQ redelivers the unacknowledged batch to another worker, and `attempts` goes to 2."

---

## Demo 3 — Idempotency & Safe Revisions

**Command:**
```bash
python tools/demo_3_idempotency.py
```

**What to show:**
- Keep `http://localhost:8088` open on the **Pakistan** tab!
- First batch inserts 1 valid M5.4 Chitral quake + 1 impossible M15.0 row into `rejected_rows`.
- Replaying the exact same batch leaves **both** `events` and `rejected_rows` row counts completely unchanged (and sends 0 WebSocket updates).
- Next, a newer revision upgrades M5.4 → M5.8 (`preliminary` → `reviewed`) and updates the browser **in place without refreshing**, firing the **Upgraded** citizen alert.
- Finally, an older revision (M3.9) is ignored because of `WHERE EXCLUDED.updated_at > events.updated_at`.

**What to say in the viva:**
> "`UNIQUE (source, event_id)` plus `WHERE EXCLUDED.updated_at > events.updated_at` guarantees that newer revisions win while replays and older revisions change nothing. For `rejected_rows`, a unique index on `(batch_id, md5(raw_record), reason)` with `ON CONFLICT DO NOTHING` prevents duplicate rejects on replay."

---

## Demo 4 — Decoupling (PostgreSQL down → queue grows → catch-up)

**Command:**
```bash
python tools/demo_4_decoupling.py
```

**What to show:**
- Stops PostgreSQL, stages and queues 25 batches while PostgreSQL is completely offline.
- Watch Grafana's **Queue Depth** climb above 20 and **QueueBacklog** fire after 60 s, while **Dead-Letter Depth stays 0**.
- Restarts PostgreSQL → workers automatically register any missing `batches` rows (`ON CONFLICT DO NOTHING`), drain `batches.raw` to 0, and **QueueBacklog** clears.

**What to say in the viva:**
> "The ingestor writes raw files to staging and publishes to RabbitMQ even when PostgreSQL is down; the `batches` insert is best-effort. Workers treat database outages as transient—they back off and requeue without counting toward the 3-attempt dead-letter limit—so nothing is lost or dead-lettered."

---

## Demo 5 — Observability & Poison Message (Grafana + Alerts)

**Command:**
```bash
python tools/demo_5_observability.py
```

**What to show:**
- Drops a corrupt JSON poison file + a healthy CSV batch right behind it, and stops `worker-4`.
- The poison file fails 3 attempts (`status=failed`, `attempts=3`) and lands in `batches.dlq`, while the healthy Delhi batch behind it finishes `done`.
- Watch both **DeadLetterGrowing** and **WorkerDown** turn red (`firing`) in Grafana's **Pipeline Alerts** panel.
- The script then restarts `worker-4` and purges `batches.dlq`, and both alerts clear back to normal (`inactive`).

**What to say in the viva:**
> "Corrupt files are isolated from transient outages: after 3 parse failures, a worker moves the poison message to `batches.dlq` and acks the original so healthy batches keep flowing. `WorkerDown` counts healthy DNS-discovered workers (`< 4` for 30 s) rather than relying on `up == 0`, because stopped containers disappear from Docker DNS."
