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

---

## Milestone 1: Docker Compose Skeleton & PostgreSQL Schema

### Key Concepts in Simple Words
1. **Healthchecks + `depends_on: condition: service_healthy`:**
   - Starting a container does not mean the program inside is ready (PostgreSQL and RabbitMQ take several seconds to finish booting).
   - Healthchecks tell Docker to run a small check (like `pg_isready` or `rabbitmq-diagnostics ping`) until the service is truly ready. Downstream services (`api`, `worker`, `ingestor`) wait for `service_healthy` instead of crashing on startup.
2. **Named volumes (`postgres_data`, `staging_data`, `csv_inbox_data`) vs bind mounts (`./db/schema.sql`):**
   - **Named volumes** are managed by Docker and store runtime data (database rows, staged raw files, incoming CSVs) so data survives container restarts—and `docker compose down -v` wipes them cleanly for a fresh start.
   - **Bind mounts** (`./db/schema.sql`, `./ui/index.html`, `./monitoring/...`) map our Git-tracked source/config files read-only (`:ro`) into containers.
3. **Why `db/schema.sql` runs automatically on first boot:**
   - The official `postgres` Docker image automatically executes every `.sql` file inside `/docker-entrypoint-initdb.d/` when the data volume is empty. That means a fresh `docker compose up` builds all 3 tables with zero manual commands.
4. **Why `worker` has NO host `ports:` mapping:**
   - In Milestone 5 and Demo 1 we run **4 replicas** of `worker`. If `worker` tried to bind host port `8001`, replica #2 would crash because port `8001` would already be taken! Instead, workers only expose port `8001` inside Docker's internal network so Prometheus can scrape all 4 replicas via Docker DNS.
5. **Why `ingestor` does NOT depend on `postgres` being healthy:**
   - By design (Decoupling demo), `ingestor` must keep staging raw files and publishing to RabbitMQ even when PostgreSQL is stopped! So in `docker-compose.yml`, `ingestor` only depends on `rabbitmq`, not `postgres`.
6. **Database `CHECK` constraints as a safety net:**
   - Even though the Python worker cleans and validates data, PostgreSQL also enforces `CHECK` constraints (latitude `-90..90`, longitude `-180..180`, depth `-10..800`, severity `1..9`). If a bug ever slips past the worker, PostgreSQL refuses to store impossible data.

### Milestone 1 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 2: Thin End-to-End USGS Slice

### Key Concepts in Simple Words
1. **Atomic staging (`write .tmp` then `os.replace()`):**
   - If the ingestor wrote directly to the final `.geojson` filename and crashed halfway, a worker could read a half-written broken file. Writing to `.tmp` first and renaming makes the file appear instantaneously as a complete file.
2. **Why `ingestor/entrypoint.sh` exports `/app/cron.env`:**
   - Linux `cron` clears almost all environment variables before running scheduled jobs. Saving container env vars to `/app/cron.env` and sourcing it in `/etc/cron.d/earthsense` ensures every 5-minute run sees `POSTGRES_PASSWORD`, `RABBITMQ_HOST`, and `USGS_HOURLY_URL`.
3. **Real bug caught & fixed (`rabbitmq-diagnostics ping` vs `check_port_connectivity`):**
   - `ping` checks only that RabbitMQ's Erlang VM has started, which happens seconds *before* AMQP port `5672` accepts connections. Switching to `check_port_connectivity` guarantees downstream containers wait until port `5672` is truly open.
4. **Manual acknowledgement LAST (`auto_ack=False`, `basic_ack` after `conn.commit()`):**
   - With `prefetch_count=1`, a worker receives one batch, writes events and marks the batch `done` in one PostgreSQL transaction, and only calls `basic_ack` **after** the commit succeeds. If the worker dies mid-batch before acking, RabbitMQ redelivers the batch to another worker so no data is ever lost.
5. **Read-only FastAPI connection (`conn.set_session(readonly=True)`):**
   - Enforces separation of concerns: only workers write to PostgreSQL, while the API strictly reads from it.
6. **Nginx `/api/` reverse proxy (`ui/nginx.conf`):**
   - The browser loads HTML and calls `/api/events` on the exact same address (`http://localhost:8088`), while nginx forwards `/api/` internally to `http://api:8000/`. That avoids CORS issues and hides internal Docker hostnames from the browser.

### Milestone 2 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 3: Full Cleaning Rules, Polygons, Severity & Unit Tests

### Key Concepts in Simple Words
1. **The "Fix / Flag / Reject" Golden Rule (never guess silently):**
   - **Fix** only when the right answer is 100% certain (e.g., `18000 m` → `18 km`; trimming `"  chitral  "` → `"Chitral"`).
   - **Flag** when a row is still useful to citizens, but something had to be assumed or left blank (e.g., `missing_depth` on a quake, `assumed_timezone` for missing bulletin timezone, `inferred_depth_unit` for `18000` with no unit, `ambiguous_depth_unit` for `18` with no unit).
   - **Reject** when a value is impossible (`latitude = 95.2`, `magnitude = 15.0`, `31/02/2026`). A rejected row goes to `rejected_rows` and **never** blocks the rest of its batch from finishing `done`.
2. **Why unit conversion happens BEFORE range checks:**
   - Depth range is `-10` to `800 km`. A valid depth reported as `18000 m` would fail the `<= 800` check if we validated before converting `m` → `km` (`18 km`).
3. **Why `6371` is the magic number for missing depth units:**
   - Earth's mean radius is `6,371 km`. A depth of `18000 km` is physically impossible (deeper than the entire Earth!), so it must be metres (`18 km`, flagged `inferred_depth_unit`). A value like `18` could plausibly be `18 km` OR `18 m`, so we refuse to guess: `depth_km = NULL`, flagged `ambiguous_depth_unit`.
4. **Why coarse polygons instead of bounding-box rectangles for `region`:**
   - Pakistan, Afghanistan, India, and China meet at diagonal mountain borders. Rectangles overlap massively (Kabul/Jalalabad would look like Pakistan, Lahore would look like India). Simple ray-casting polygons separate all four cleanly in ~15 lines of plain Python with zero GIS dependencies.
5. **Why `NULL` depth is flagged on earthquakes, but NOT on wildfires:**
   - Every earthquake happens at a depth underground, so missing depth is a data-quality gap (`missing_depth`). Wildfires happen on the surface, so having no depth is completely normal.

### Milestone 3 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 4: All Three Sources, Backfill, Retries & Dead-Letter Queue

### Key Concepts in Simple Words
1. **Why we always pass `status`, `days`, `limit`, and `category` to NASA EONET:**
   - Without query parameters, EONET returns tens of thousands of historical events (huge JSON file that slows down or crashes downloads). Limiting to open events in the last 30 days keeps each fetch fast and small.
2. **Why EONET sets `updated_at = max(latest_geometry_date, closed)`:**
   - When an ongoing wildfire ends, NASA sets the `closed` timestamp without necessarily adding a new geometry point. Using the later of the two dates guarantees closing an event has a strictly newer `updated_at` so our safe upsert updates its status from `open` to `closed`.
3. **Why CSV bulletins use the batch's `created_at` as `updated_at` (never `NOW()`):**
   - CSV bulletins have no `updated` column of their own. If a worker used `NOW()`, then replaying the exact same CSV file 5 minutes later would look "newer" and needlessly overwrite rows and publish fake Redis updates. Using the batch's fixed `created_at` keeps replays 100% idempotent.
4. **Why moving CSV files from `/data/csv_inbox` to `/data/staging` copies to `.tmp`, renames, then deletes:**
   - `csv_inbox_data` and `staging_data` are two separate Docker named volumes. A direct `os.rename()` across separate volumes fails with `EXDEV (Invalid cross-device link)`. Copying to `.tmp`, calling `os.replace()` inside staging, and deleting from the inbox is both atomic for workers and ensures each CSV is ingested only once.
5. **Two very different failure paths in the worker:**
   - **Transient outage (PostgreSQL down):** sleep with backoff and requeue (`attempts` is **not** incremented, **nothing** goes to `batches.dlq`). When Postgres returns, workers catch up cleanly.
   - **Poison / corrupt file (bad JSON, missing file, bad CSV header):** increment `attempts`; after 3 failed attempts, publish to `batches.dlq`, mark `batches.status = 'failed'`, and **ack** the original message so it stops blocking healthy batches behind it.

### Milestone 4 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 5: Live Updates (Redis + WebSocket), Full Citizen UI & 4 Replicas

### Key Concepts in Simple Words
1. **Why workers publish to Redis ONLY AFTER `conn.commit()`:**
   - If a worker published to Redis *before* committing and PostgreSQL rolled back (or crashed), browsers would show a "phantom" earthquake that doesn't exist in the database—and clicking it would return HTTP 404! Publishing after commit guarantees every live WebSocket push is already safely stored.
2. **Why we check `previous_severity_level` before upserting and use `RETURNING id`:**
   - Checking the existing row tells us whether the event is `"new"` or `"revised"` and what its previous severity level was (needed by the browser to fire the `Upgraded` alert when a revision crosses into levels 7–9).
   - `RETURNING id` only returns a row when PostgreSQL actually inserted or updated (not when `WHERE EXCLUDED.updated_at > events.updated_at` skipped a replay). That guarantees batch replays publish **0** Redis messages.
3. **Why the browser reloads via REST (`GET /events`) after a WebSocket reconnect:**
   - Redis pub/sub is fire-and-forget—it does not replay messages that arrived while a browser was offline. Reloading from PostgreSQL via REST on reconnect guarantees no citizen misses an earthquake during a brief network drop.
4. **Why Citizen Alerts (`BigQuake`, `Swarm`, `Upgraded`) only trigger for events from the last 24 hours:**
   - At startup we backfill 30 days of M4.5+ USGS history (~500 quakes). Without the 24-hour filter, loading old earthquakes from two weeks ago would flood the screen with dozens of fake "BigQuake" banners.
5. **Accessibility of the 9-lamp severity meter & color discipline:**
   - The **count** of lit lamps (1 to 9) conveys severity even for colorblind users, and red/yellow/green are reserved strictly for severity (never used for connection badges or buttons).
6. **Why nginx needs `Upgrade` and `proxy_read_timeout 3600s` for `/ws`:**
   - WebSockets start as HTTP/1.1 and upgrade to a persistent two-way connection. Without `proxy_http_version 1.1` and `Upgrade`/`Connection` headers, nginx rejects the handshake; without a longer `proxy_read_timeout`, nginx closes idle WebSockets every 60 seconds.

### Milestone 5 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 6: Metrics, Pushgateway, Prometheus, Grafana & Alerts

### Key Concepts in Simple Words
1. **Why workers are scraped by Prometheus while the ingestor pushes to Pushgateway:**
   - Workers stay running 24/7, so Prometheus can pull `http://<worker>:8001/metrics` every 15 seconds.
   - The ingestor's `run_once.py` is **short-lived** (runs via cron for ~2 seconds and exits). Prometheus would almost always miss it during a 15-second scrape! Instead, `run_once.py` pushes its metrics (`ingestor_last_run_timestamp`, `ingestor_batches_published`, `ingestor_fetch_failures`) to **Pushgateway**, which holds them until Prometheus scrapes it.
2. **How Prometheus finds all 4 worker replicas automatically (`dns_sd_configs`):**
   - Docker Compose registers all 4 worker replica IPs under the single DNS name `worker`. Prometheus uses `dns_sd_configs` (`names: ["worker"]`, `port: 8001`) to discover every running replica automatically without hardcoding container names or IPs.
3. **Why `WorkerDown` uses `(count(up{job="worker"} == 1) or vector(0)) < 4` instead of `up == 0`:**
   - When a worker replica stops, Docker removes its IP from DNS discovery. Prometheus simply stops scraping it rather than seeing `up == 0`! Counting healthy workers and comparing `< 4` (with `or vector(0)` in case all 4 stop) catches missing replicas reliably.
4. **Why we scrape RabbitMQ at `/metrics/per-object`:**
   - RabbitMQ's default `/metrics` endpoint aggregates queue metrics across all queues to save cardinality. `/metrics/per-object` exposes exact per-queue series (`rabbitmq_queue_messages{queue="batches.raw"}` and `rabbitmq_queue_messages{queue="batches.dlq"}`), which our `QueueBacklog` and `DeadLetterGrowing` alerts need.
5. **Why Grafana datasource, dashboard, and alerts are provisioned from files:**
   - Everything lives in Git under `monitoring/grafana/`. After `docker compose down -v` or on a fresh laptop clone, Grafana starts with the Prometheus datasource, 12-panel health dashboard, and all 3 alerts ready on the very first boot—zero manual clicking required.

### Milestone 6 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 7: The Five Viva Demos & Runbook

### Key Concepts in Simple Words
1. **Why we added `DEMO_DELAY_SECONDS: ${DEMO_DELAY_SECONDS:-0}` under `environment:` in `docker-compose.yml`:**
   - In Docker Compose, `env_file: .env` loads values from `.env`, while `environment:` takes higher precedence and reads shell overrides. That lets `demo_1_scaling.py` and `demo_2_fault_tolerance.py` temporarily slow workers down (`0.5s` or `6s`) and restore `0s` cleanly without editing `.env` on disk.
2. **Why Demo 2 uses `docker kill` (not `docker stop`) to test fault tolerance:**
   - `docker kill` sends `SIGKILL`, simulating a real sudden crash or power cut where the worker gets zero chance to clean up or acknowledge RabbitMQ. Because our worker calls `basic_ack` **last** (after PostgreSQL commits), RabbitMQ immediately redelivers the unacked message to another worker, and `batches.attempts` increases from `1` to `2`.
3. **Why Demo 1 isn't an exact 4.00× speedup (we measured 3.66×):**
   - Queuing 50 messages and Docker/Postgres/RabbitMQ overhead take a small fixed slice of time that doesn't shrink by 4×, so 4 parallel workers produce ~3.5–3.8× wall-clock speedup—classic Amdahl's Law in action!
4. **Why the demo scripts use only Python's standard library:**
   - Anyone cloning the repo (Hamza, Maham, or the grader) can run `python tools/demo_1_scaling.py` directly on Windows, macOS, or Linux with zero `pip install` steps on the host machine.

### Milestone 7 Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## Milestone 8: Hardening, Fresh Clone & Final Viva Readiness

### Key Hardening Details
1. **Dynamic worker lookup in `demo_5_observability.py`:**
   - Instead of hardcoding `earthsense-worker-4`, Demo 5 discovers a running worker container with `docker compose ps -q worker`, so it works cleanly regardless of what directory name the grader clones the repo into.
2. **Fresh-clone-safe `env_file` (`required: false`) in `docker-compose.yml`:**
   - Even if someone runs `docker compose up` straight after `git clone` without creating `.env` first, every service starts with matching safe defaults—while `.env` still overrides everything cleanly whenever present.
3. **Swap-and-Explain Checklist for Hamza & Maham:**
   - **Hamza should practice explaining:** Redis pub/sub (`events.changed`), FastAPI `WS /ws` + nginx `Upgrade` proxy, browser reconnect + REST reload, Prometheus `dns_sd_configs`, and Grafana file provisioning (`alerts.yml`, `earthsense-health.json`).
   - **Maham should practice explaining:** atomic `.tmp` + rename staging, why `ingestor` skips Postgres dependency, the 5-step cleaning order (`m` → `km` before range checks, `6371` threshold), ray-casting polygons, safe upsert `WHERE EXCLUDED.updated_at > events.updated_at`, `rejected_rows` `md5` unique index, and transient DB requeue vs 3-attempt DLQ.

### Milestone 8 Final Viva Practice Questions
*(Answers will be refined here after you reply in chat!)*

---

## UI Revamp (Neo-Swiss × AccuWeather Edition)

### Key Concepts in Simple Words
1. **Multi-stage Docker build (`ui/Dockerfile`):**
   - Stage 1 (`node:22.12-alpine`) installs our pinned frontend libraries (`vite`, `gsap`, `fuse.js`, `lenis`) and compiles a tiny static bundle (`dist/`).
   - Stage 2 (`nginx:1.27.3-alpine`) copies only `dist/` and `nginx.conf`, keeping the final container super small and running with zero Node runtime overhead on `docker compose up`.
2. **Postel's Law in Fuzzy Search (`ui/src/search.js`):**
   - *"Be liberal in what you accept, conservative in what you emit."* `Fuse.js` tolerates typos (`"alask"`, `"chtral"`, `"quett"`), friendly aliases (`"nasa"` → `eonet`, `"prelim"` → `preliminary`), and magnitude/depth shorthands (`m5`, `>=5.5`, `shallow`, `deep`), while never crashing on missing/null event fields.
3. **Fluid Motion (`ui/src/motion.js` & `ui/src/odometer.js`):**
   - **GSAP `Flip`** handles selection-hop transitions on region tabs and selected event rows.
   - **GSAP `ScrollTrigger` + `Lenis`** handle clean scroll reveals without jank.
   - **GSAP `ScrambleTextPlugin`** adds subtle retro teletype decodes on the welcome headline, live alerts, and selected event IDs.
   - **GSAP digit-reel odometers** roll each digit (`0–9`) vertically in slashed-zero `JetBrains Mono` (`tabular-nums slashed-zero`).
   - All animations automatically simplify when the user has `prefers-reduced-motion: reduce` enabled.
