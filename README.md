# EarthSense

**EarthSense** is a containerized, live earthquake and natural-event data pipeline built for our **Programming with AI** course project. It collects raw data from **USGS**, **NASA EONET**, and a local **CSV seismic bulletin inbox**, cleans it with a pool of **4 identical workers** connected via **RabbitMQ**, stores it safely in **PostgreSQL**, streams real-time updates over **Redis + FastAPI WebSockets** to a citizen web dashboard, and monitors pipeline health with **Prometheus, Pushgateway, and Grafana**.

---

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    USGS["USGS GeoJSON Feeds"]
    EONET["NASA EONET v3 API"]
    CSV["CSV Bulletin Inbox Volume"]
  end

  subgraph Pipeline ["Pipeline Side (Hamza)"]
    ING["ingestor (cron every 5m)"]
    STG[("staging volume")]
    RMQ["RabbitMQ (batches.raw + batches.dlq)"]
    WRK["worker x4 (prefetch=1, ack last)"]
    PG[("PostgreSQL (batches, events, rejected_rows)")]
  end

  subgraph Delivery ["Delivery Side (Maham)"]
    RED["Redis pub/sub (events.changed)"]
    API["FastAPI (REST + WS /ws)"]
    UI["earthsense-ui (Vite + GSAP + Fuse.js + nginx)"]
  end

  subgraph Monitoring ["Observability (Maham + Hamza)"]
    PGW["Pushgateway"]
    PROM["Prometheus (15s scrape + DNS SD)"]
    GRAF["Grafana (provisioned dashboard + 3 alerts)"]
  end

  USGS --> ING
  EONET --> ING
  CSV --> ING
  ING -->|raw untouched bytes| STG
  ING -->|best-effort pending row| PG
  ING -->|persistent JSON msg| RMQ
  RMQ --> WRK
  STG --> WRK
  WRK -->|atomic txn: upsert + rejects + done| PG
  WRK -->|post-commit event change| RED
  RED --> API
  PG -->|read-only queries| API
  API --> UI

  ING -->|push metrics| PGW
  PGW --> PROM
  WRK -->|/metrics via Docker DNS| PROM
  RMQ -->|/metrics/per-object| PROM
  PROM --> GRAF
```

---

## How to Run

### Prerequisites
- Docker & Docker Compose v2
- Python 3 (standard library only, used to run the 5 viva demo scripts)

### Fresh Clone Quick Start

```bash
# 1. Copy the environment template (customize passwords/ports if desired)
cp .env.example .env

# 2. Build and start all 10 services (13 containers, including 4 workers)
docker compose up -d --build --wait

# 3. Verify every container is healthy
docker compose ps
```

On first start, PostgreSQL automatically runs `db/schema.sql`, the ingestor runs an initial fetch (including the one-off 30-day USGS M4.5+ backfill and NASA EONET), the 4 workers clean and store the events, and Grafana loads the **EarthSense Pipeline Health** dashboard and all 3 alerts from files—with **zero manual steps**.

### Ports & URLs (all configurable in `.env`)

| Service | Default Port | URL / Credentials |
|---|---|---|
| **EarthSense Citizen UI** (nginx) | `8088` | `http://localhost:8088` |
| **Grafana Health Dashboard** | `3001` | `http://localhost:3001` (`admin` / `GRAFANA_ADMIN_PASSWORD` in `.env`) |
| **FastAPI REST + WebSocket** | `8000` | `http://localhost:8000/health`, `/events`, `/ws` |
| **Prometheus** | `9090` | `http://localhost:9090` (`/targets` shows all 4 DNS-discovered workers) |
| **Pushgateway** | `9091` | `http://localhost:9091` |
| **RabbitMQ Management UI** | `15672` | `http://localhost:15672` (`RABBITMQ_USER` / `RABBITMQ_PASSWORD`) |
| **RabbitMQ Prometheus Plugin** | `15692` | `http://localhost:15692/metrics/per-object` |
| **PostgreSQL** | `5432` | DB `earthsense` (`POSTGRES_USER` / `POSTGRES_PASSWORD`) |
| **Redis** | `6379` | Pub/Sub channel `events.changed` |

*(Default host ports for UI and Grafana are `8088` and `3001` to avoid common conflicts on `8080`/`3000`; change `UI_PORT` or `GRAFANA_PORT` in `.env` anytime.)*

### Running Unit Tests (20 tests)

```bash
docker run --rm \
  -v "${PWD}/worker:/workspace/worker:ro" \
  -v "${PWD}/tools:/workspace/tools:ro" \
  -v "${PWD}/tests:/workspace/tests:ro" \
  earthsense-worker python -m unittest discover -s /workspace/tests -v
```

---

## Data Sources & Sample Responses

1. **USGS Earthquake Feed** *(no API key)*
   - Hourly live feed: `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson`
   - One-off 30-day M4.5+ backfill at first startup: `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_month.geojson`
   - Sample feature:
     ```json
     {"id": "aka2026zgkjxj", "properties": {"mag": 2.3, "magType": "ml", "place": "26 km WNW of Cohoe, Alaska", "time": 1797931112277, "updated": 1797931217655, "status": "automatic", "type": "earthquake"}, "geometry": {"type": "Point", "coordinates": [-151.771, 60.424, 71.6]}}
     ```

2. **NASA EONET v3** *(no API key; always bounded by `status=open`, `days=30`, `limit=100`, `category=wildfires,volcanoes,severeStorms`)*
   - Endpoint: `https://eonet.gsfc.nasa.gov/api/v3/events`
   - Sample event:
     ```json
     {"id": "EONET_27375", "title": "Prescribed Fire Rx Newton 0510, Newton, Texas", "closed": null, "categories": [{"id": "wildfires"}], "geometry": [{"magnitudeValue": 939.0, "magnitudeUnit": "acres", "date": "2026-12-19T11:11:00Z", "type": "Point", "coordinates": [-93.79, 31.12]}]}
     ```
   - Uses the latest geometry entry by `date`, computes the centre + flags `non_point_geometry` for non-Point shapes, and sets `updated_at = max(latest_geometry_date, closed)` so closing an event counts as a revision.

3. **Local CSV Seismic Bulletin Inbox** (`tools/make_bulletin.py` with `--seed`)
   - Columns: `bulletin_id, place, date, time, time_zone, latitude, longitude, depth, depth_unit, magnitude, magnitude_scale, status`
   - Sample row:
     ```csv
     PK-42-01,41 km NW of Chitral,22/12/2026,14:32:10,PKT,35.85,71.78,18,km,4.5,ML,preliminary
     ```
   - The ingestor moves each `.csv` file from `/data/csv_inbox` into `/data/staging/csv_bulletin` atomically so every file is taken once.

---

## Cleaning Rules (`worker/cleaner.py` & `worker/regions.py`)

Workers clean every record in a fixed 5-step order: **Parse & normalize → Convert units → Validate ranges → Flag missing values → Derive `region` and `severity_level`**.  
Rule: **Fix** only when certain, **Flag** when partly useful, **Reject** when impossible—never guess silently. Bad rows go to `rejected_rows` and never block their batch.

| Case | Example | Action | Quality Flag / Reject Reason |
|---|---|---|---|
| Missing depth on a quake | `depth = ""` | Keep (`depth_km = NULL`) + Flag | `missing_depth` *(NULL depth on wildfires/other events is normal, no flag)* |
| Depth declared in metres | `18000, m` | Fix (`18.0 km`) | *(none — unit was declared)* |
| Missing depth unit, value `> 6371` | `18000, ""` | Fix (`18.0 km`) + Flag | `inferred_depth_unit` |
| Missing depth unit, ambiguous (`<= 6371`) | `18, ""` | `depth_km = NULL` + Flag | `ambiguous_depth_unit` |
| Missing bulletin timezone | `time_zone = ""` | Assume PKT (UTC+5) + Flag | `assumed_timezone` |
| Messy place name | `" 41  km nw of chitral "` | Fix (`"41 km NW of Chitral"`) | *(none)* |
| Non-Point EONET geometry | Polygon coordinates | Use averaged centre + Flag | `non_point_geometry` |
| Out-of-range coordinate, depth, or mag | `lat = 95.2`, `mag = 15.0`, `depth = 900` | Reject → `rejected_rows` | `out_of_range_*` |
| Impossible or missing date | `31/02/2026`, `""` | Reject → `rejected_rows` | `invalid_date` / `missing_date` |

- **Region classification (`worker/regions.py`):** Coarse country polygons (ray-casting) separate **Pakistan, Afghanistan, India, China**, and **World** cleanly (unit-tested on Lahore, Peshawar, Chitral, Kabul, Jalalabad, Delhi, Beijing, Tokyo, Quetta, Gwadar, Karachi, Gilgit, Mumbai, Shanghai, Alaska).
- **9-level severity meter:**
  - Earthquakes by magnitude: `<2 = 1`, `2–2.9 = 2`, `3–3.9 = 3`, `4–4.4 = 4`, `4.5–4.9 = 5`, `5–5.4 = 6`, `5.5–5.9 = 7`, `6–6.9 = 8`, `≥7 = 9` (1–3 green, 4–6 yellow, 7–9 red).
  - Wildfires by acres: `<1000 = 2`, `1000–4999 = 4`, `5000–49999 = 6`, `≥50000 = 8`. Unknown size or other categories: `NULL` ("not rated").

---

## Database Tables (`db/schema.sql`)

- **`batches`** — One row per staged raw file (`batch_id` PK, `source`, `file_path` UNIQUE, `status`, `attempts`, `rows_written`, `rows_rejected`, `error_message`, `created_at`, `updated_at`). If PostgreSQL is down during ingestion, the worker creates the missing row later with `INSERT ... ON CONFLICT (file_path) DO NOTHING`.
- **`events`** — One row per natural event (`id` PK, `UNIQUE (source, event_id)`, `CHECK` safety nets on `latitude`, `longitude`, `depth_km`, `severity_level`, `region`, `source`, plus indexes `(region, event_time DESC)` and `(event_time DESC)`). Safe upsert uses `WHERE EXCLUDED.updated_at > events.updated_at` so newer revisions replace older ones while replays and older revisions change 0 rows. For CSV bulletins, `updated_at` is the batch's `created_at` from the queue message (never `NOW()`).
- **`rejected_rows`** — Audit log of impossible rows (`id` PK, `batch_id` FK, `source`, `raw_record`, `reason`, `rejected_at`). Uses a unique index on `(batch_id, md5(raw_record), reason)` with `ON CONFLICT DO NOTHING` so replaying a batch leaves `rejected_rows` counts unchanged.

Full contract definitions live in [docs/contracts.md](docs/contracts.md).

---

## Alerts & How to Trigger Them

### Citizen Page Alerts (`http://localhost:8088`, last 24 hours only so backfill is silent)
- **BigQuake:** New earthquake with magnitude `≥ 5.5`.
- **Swarm:** `5+` events in the same region within 1 hour.
- **Upgraded:** A live revision moves an event from `< 7` (or `null`) into the red zone (`7–9`). *(Demonstrated live by `python tools/demo_3_idempotency.py`.)*

### Grafana Engineering Alerts (`http://localhost:3001`, provisioned from `monitoring/grafana/provisioning/alerting/alerts.yml`)
- **WorkerDown:** `(count(up{job="worker"} == 1) or vector(0)) < 4` for `30s`. Trigger by stopping any worker container (`docker stop <worker>`).
- **QueueBacklog:** `(rabbitmq_queue_messages{queue="batches.raw"} or vector(0)) > 20` for `60s`. Trigger with `python tools/demo_4_decoupling.py`.
- **DeadLetterGrowing:** `(rabbitmq_queue_messages{queue="batches.dlq"} or vector(0)) > 0` for `30s`. Trigger with `python tools/demo_5_observability.py`.

---

## The Five Viva Demos

Full runbook with viva talking points: [docs/demo.md](docs/demo.md).

| # | Demo | Command | What It Proves |
|---|---|---|---|
| 1 | **Scaling** | `python tools/demo_1_scaling.py` | 50 batches with 1 worker vs 4 workers (~3.5–4× faster); Grafana throughput lights up |
| 2 | **Fault tolerance** | `python tools/demo_2_fault_tolerance.py` | `docker kill` a worker mid-batch → RabbitMQ redelivers → another worker finishes (`attempts = 2`) |
| 3 | **Idempotency** | `python tools/demo_3_idempotency.py` | Replay leaves `events` & `rejected_rows` counts unchanged; newer revision upgrades live; older revision ignored |
| 4 | **Decoupling** | `python tools/demo_4_decoupling.py` | Stop Postgres → staging & queue grow + `QueueBacklog` fires → restart Postgres → workers drain queue with 0 dead-letters |
| 5 | **Observability** | `python tools/demo_5_observability.py` | Corrupt file fails 3 tries → `batches.dlq` while healthy batch succeeds; `DeadLetterGrowing` & `WorkerDown` fire and clear |

---

## Known Limits

1. **Region borders are approximate:** Our country polygons are coarse hand-defined borders designed for fast, zero-dependency classification; points sitting right on a border may fall into a neighboring region.
2. **The severity scale is our own:** Both the 1–9 earthquake traffic-light mapping and the wildfire acreage thresholds are custom placeholder scales created for EarthSense, not official seismological or fire-agency scales.
3. **Cross-source duplicates:** The same earthquake reported by both USGS and a local CSV bulletin has different `(source, event_id)` keys and will appear twice.
4. **Redis pub/sub does not replay missed messages:** If a browser disconnects temporarily, missed live events are recovered automatically when the page reconnects and reloads from REST (`GET /api/events`).
5. **Replays do not re-apply changed cleaning code to unchanged `updated_at`:** Because safe upsert requires `EXCLUDED.updated_at > events.updated_at`, replaying an old raw file after changing cleaning logic will not overwrite existing rows unless their timestamp is newer or the rows are cleared first.

---

## Team — Who Built What

| Member | Roll No. | Ownership |
|---|---|---|
| **Hamza Naseer** | 2025-AI-411 | Ingestor (cron + backfill + CSV inbox), staging volume, RabbitMQ & dead-letter queue, worker pool & adapters (`usgs`, `eonet`, `csv_bulletin`), PostgreSQL schema (`db/schema.sql`), cleaning engine & region polygons, unit tests |
| **Maham Abid** | 2025-AI-372 | Redis pub/sub integration, FastAPI REST + WebSocket service, EarthSense citizen web dashboard (Vite + GSAP + Fuse.js + Lenis + nginx, Neo-Swiss × AccuWeather theme), Prometheus DNS discovery, Grafana provisioned dashboard & alerts, Docker Compose stack |

Both team members can run and explain every component of the system (see [docs/viva-notes.md](docs/viva-notes.md) and [docs/demo.md](docs/demo.md)).
