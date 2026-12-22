# EarthSense — Viva Study Notes

Plain-English notes for both team members so either Hamza or Maham can explain any part of the system clearly during the viva.

---

## Milestone 0: Architecture Setup & Shared Contracts

### Why do we write "contracts" before writing code?
In EarthSense, two people build two halves of the system:
- **Pipeline side (Hamza):** fetches raw data, queues it in RabbitMQ, cleans it in workers, saves it to PostgreSQL, and announces changes on Redis.
- **Delivery side (Maham):** reads PostgreSQL + Redis, serves the REST API and WebSocket, renders the web page, and builds the Prometheus/Grafana monitoring dashboard.

A **contract** is a written agreement on the exact column names, JSON message shapes, URLs, and metric names where both halves connect. Without it, if Hamza renamed `severity_level` to `severity`, Maham's API and dashboard would immediately break.

### Key Design Decisions Locked in Milestone 0
1. **Why `.env.example` is committed, while `.env` is in `.gitignore`:**
   - `.env` holds real passwords and machine-specific settings and must never be pushed to GitHub.
   - `.env.example` shows teammates (and the grader) which settings exist, using safe placeholder values.
2. **Why `batches.file_path` is `UNIQUE` and `events` has `UNIQUE (source, event_id)`:**
   - Guarantees **idempotency** (running the same batch twice does not create duplicate events).
   - Combined with `WHERE EXCLUDED.updated_at > events.updated_at`, newer revisions update an existing event while older/replayed batches are safely ignored.
3. **Why `rejected_rows` has a unique index on `(batch_id, md5(raw_record), reason)`:**
   - Replaying a batch with bad rows must not double-count those rejects. Hashing `raw_record` with `md5()` prevents PostgreSQL index size errors on long JSON strings while keeping the exact table columns from the spec.
4. **Why `WorkerDown` does NOT use `up == 0`:**
   - Prometheus discovers our 4 worker containers through Docker DNS. When a worker container stops, Docker removes it from DNS completely—so Prometheus stops seeing it rather than seeing `up == 0`. Counting healthy workers (`< 4` for 30 s) catches a dead worker reliably.

### Milestone 0 Viva Practice Questions & Reference Answers

1. **Q: Suppose we accidentally replay the same raw batch file twice. How do our database contracts stop both `events` and `rejected_rows` from getting duplicate rows?**
   - **A:** For `events`, we have `UNIQUE (source, event_id)` plus an upsert rule `WHERE EXCLUDED.updated_at > events.updated_at`. On replay, `updated_at` is not newer (and for CSV bulletins it comes from the batch's `created_at`, never `NOW()`), so PostgreSQL changes 0 rows. For `rejected_rows`, we have a unique index on `(batch_id, md5(raw_record), reason)` and insert with `ON CONFLICT DO NOTHING`, so replaying the same batch adds 0 duplicate reject rows.

2. **Q: Why does our contract let the worker create a missing row in `batches` (`INSERT ... ON CONFLICT (file_path) DO NOTHING`) instead of requiring the ingestor to always succeed in writing to PostgreSQL?**
   - **A:** For **decoupling**. If PostgreSQL goes down temporarily, the ingestor must still save raw files to staging and push messages to RabbitMQ so no live data is lost. When PostgreSQL comes back up, the worker creates the missing `batches` row safely using `ON CONFLICT (file_path) DO NOTHING` and catches up.

3. **Q: Why can't our `WorkerDown` alert simply check `up == 0` when one of the 4 worker containers crashes?**
   - **A:** Prometheus discovers worker replicas using Docker DNS service discovery. When a replica stops or crashes, Docker removes its IP from DNS, so Prometheus no longer scrapes that target at all instead of recording `up == 0`. Checking whether the total count of healthy workers is below `EXPECTED_WORKERS` (`4`) for 30 seconds catches missing replicas reliably.
