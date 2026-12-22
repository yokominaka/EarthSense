# EarthSense — Shared Contracts

This document defines the exact interfaces where **Hamza's pipeline side** (ingestor, RabbitMQ, workers, PostgreSQL) meets **Maham's delivery side** (Redis, FastAPI, web page, Prometheus, Grafana).

**Rule:** Never change a table column, JSON field, API URL, or metric name in code without updating this file first and telling your partner.

---

## 1. Database Schema (`db/schema.sql`)

**Owner:** Hamza  
**Database:** PostgreSQL (runs automatically on first container start via `/docker-entrypoint-initdb.d/schema.sql`).

### Table 1: `batches` (one row per raw staged file)

Tracks every raw file saved by the ingestor so we can see what is pending, running, done, or failed.

| Column | Type | Constraints / Notes |
|---|---|---|
| `batch_id` | `BIGSERIAL` | `PRIMARY KEY` |
| `source` | `TEXT` | `NOT NULL`, `CHECK (source IN ('usgs', 'eonet', 'csv_bulletin'))` |
| `file_path` | `TEXT` | `NOT NULL UNIQUE` (prevents registering the same file twice) |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending'`, `CHECK (status IN ('pending', 'processing', 'done', 'failed'))` |
| `attempts` | `INTEGER` | `NOT NULL DEFAULT 0` (counts real file/parse attempts, not DB-down retries) |
| `rows_written` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `rows_rejected` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `error_message` | `TEXT` | `NULL` unless failed |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

**Decoupling rule:** If PostgreSQL is down when the ingestor runs, the ingestor still stages the file and publishes the RabbitMQ message. Later, when the worker processes the message, it ensures the batch row exists using:
```sql
INSERT INTO batches (source, file_path, created_at)
VALUES (%s, %s, %s)
ON CONFLICT (file_path) DO NOTHING;
```

### Table 2: `events` (one row per cleaned natural event)

| Column | Type | Constraints / Notes |
|---|---|---|
| `id` | `BIGSERIAL` | `PRIMARY KEY` |
| `source` | `TEXT` | `NOT NULL`, `CHECK (source IN ('usgs', 'eonet', 'csv_bulletin'))` |
| `event_id` | `TEXT` | `NOT NULL` (source's own ID, e.g. `nc75462867`, `EONET_26057`, `PK-0412`) |
| `category` | `TEXT` | `NOT NULL` (e.g. `earthquake`, `wildfires`, `volcanoes`, `severeStorms`) |
| `region` | `TEXT` | `NOT NULL`, `CHECK (region IN ('Pakistan', 'Afghanistan', 'India', 'China', 'World'))` |
| `title` | `TEXT` | `NOT NULL` (cleaned place or event title) |
| `event_time` | `TIMESTAMPTZ` | `NOT NULL` (always UTC) |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL` (always UTC; for CSV bulletins, equals the batch's `created_at`) |
| `longitude` | `DOUBLE PRECISION` | `NOT NULL`, `CHECK (longitude BETWEEN -180 AND 180)` |
| `latitude` | `DOUBLE PRECISION` | `NOT NULL`, `CHECK (latitude BETWEEN -90 AND 90)` |
| `depth_km` | `DOUBLE PRECISION` | `NULL` allowed, `CHECK (depth_km IS NULL OR depth_km BETWEEN -10 AND 800)` |
| `size_value` | `DOUBLE PRECISION` | `NULL` allowed (e.g. magnitude or acres) |
| `size_unit` | `TEXT` | `NULL` allowed (e.g. `ml`, `mw`, `acres`, `kts`) |
| `severity_level` | `SMALLINT` | `NULL` allowed, `CHECK (severity_level IS NULL OR severity_level BETWEEN 1 AND 9)` |
| `status` | `TEXT` | `NOT NULL` (`automatic`, `reviewed`, `preliminary`, `open`, `closed`, etc.) |
| `quality_flag` | `TEXT` | `NULL` means clean; comma-separated flags when issues were fixed/flagged |
| `batch_id` | `BIGINT` | `NOT NULL REFERENCES batches(batch_id)` |
| `ingested_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

**Constraints & Indexes on `events`:**
- `UNIQUE (source, event_id)` — prevents duplicate events from the same source.
- `INDEX idx_events_region_time ON events (region, event_time DESC)` — fast region tab queries.
- `INDEX idx_events_time ON events (event_time DESC)` — fast "World" (all regions) tab queries.

**Safe Upsert Rule (Idempotency + Revisions):**
```sql
INSERT INTO events (...)
VALUES (...)
ON CONFLICT (source, event_id) DO UPDATE SET
    category       = EXCLUDED.category,
    region         = EXCLUDED.region,
    title          = EXCLUDED.title,
    event_time     = EXCLUDED.event_time,
    updated_at     = EXCLUDED.updated_at,
    longitude      = EXCLUDED.longitude,
    latitude       = EXCLUDED.latitude,
    depth_km       = EXCLUDED.depth_km,
    size_value     = EXCLUDED.size_value,
    size_unit      = EXCLUDED.size_unit,
    severity_level = EXCLUDED.severity_level,
    status         = EXCLUDED.status,
    quality_flag   = EXCLUDED.quality_flag,
    batch_id       = EXCLUDED.batch_id,
    ingested_at    = NOW()
WHERE EXCLUDED.updated_at > events.updated_at;
```
- A **newer revision** replaces the older row.
- An **older or replayed batch** has `EXCLUDED.updated_at <= events.updated_at`, so PostgreSQL leaves the row untouched.

### Table 3: `rejected_rows` (audit log of impossible rows)

Bad rows never crash their batch; they are recorded here so engineers can inspect them.

| Column | Type | Constraints / Notes |
|---|---|---|
| `id` | `BIGSERIAL` | `PRIMARY KEY` |
| `batch_id` | `BIGINT` | `NOT NULL REFERENCES batches(batch_id)` |
| `source` | `TEXT` | `NOT NULL` |
| `raw_record` | `TEXT` | `NOT NULL` (the original bad row as text/JSON) |
| `reason` | `TEXT` | `NOT NULL` (e.g. `out_of_range_latitude`, `invalid_date`) |
| `rejected_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT NOW()` |

**Replay-safety rule on `rejected_rows`:**
- Unique expression index: `CREATE UNIQUE INDEX idx_rejected_rows_unique ON rejected_rows (batch_id, md5(raw_record), reason);`
- Workers insert with `ON CONFLICT DO NOTHING`. Using `md5(raw_record)` keeps the index small even if a raw JSON record is large, and guarantees that replaying a batch leaves the `rejected_rows` row count unchanged.

---

## 2. RabbitMQ Queue Message

**Owner:** Hamza (ingestor publishes, worker consumes)

- **Main queue:** `batches.raw` (`durable=True`)
- **Dead-letter queue:** `batches.dlq` (`durable=True`)
- **Delivery mode:** Persistent (`delivery_mode=2`), content type `application/json`
- **Worker QoS:** `prefetch_count=1` (manual ack **last**, only after PostgreSQL commit and Redis publish)
- **Failure policy:**
  - Transient DB/broker error → sleep with backoff and requeue (`attempts` NOT incremented, never dead-lettered).
  - Unreadable/unparseable file → increment `attempts`; after 3 failed attempts, publish to `batches.dlq`, mark `batches.status = 'failed'`, and ack.

**Message JSON format (one message per staged raw file):**
```json
{
  "file_path": "/data/staging/usgs/2026-11-06T12-00-00Z_all_hour.geojson",
  "source": "usgs",
  "created_at": "2026-11-06T12:00:00Z"
}
```

| Field | Type | Description |
|---|---|---|
| `file_path` | string | Absolute path to the raw file inside the shared staging volume |
| `source` | string | One of `"usgs"`, `"eonet"`, `"csv_bulletin"` |
| `created_at` | string | ISO-8601 UTC timestamp when staged (used as `updated_at` for CSV bulletins) |

---

## 3. Redis Pub/Sub Message

**Owner:** Hamza writes (worker), Maham reads (FastAPI)

- **Channel:** `events.changed`
- **When sent:** Only **after** the PostgreSQL transaction commits, and only for rows that were actually inserted (`"new"`) or updated (`"revised"`). Replays that modify 0 rows publish 0 messages.

**Message JSON format (one message per changed event):**
```json
{
  "event_id": "PK-0412",
  "id": 105,
  "source": "csv_bulletin",
  "region": "Pakistan",
  "category": "earthquake",
  "title": "41 km NW of Chitral",
  "severity_level": 7,
  "previous_severity_level": 6,
  "size_value": 5.8,
  "size_unit": "ML",
  "event_time": "2026-11-06T21:03:00Z",
  "status": "preliminary",
  "change": "revised"
}
```

| Field | Type | Description |
|---|---|---|
| `event_id` | string | Source event ID |
| `id` | integer | PostgreSQL `events.id` primary key (used by UI to fetch `GET /events/{id}`) |
| `source` | string | `"usgs"`, `"eonet"`, or `"csv_bulletin"` |
| `region` | string | `"Pakistan"`, `"Afghanistan"`, `"India"`, `"China"`, or `"World"` |
| `category` | string | `"earthquake"`, `"wildfires"`, `"volcanoes"`, `"severeStorms"`, etc. |
| `title` | string | Cleaned display title |
| `severity_level` | integer or null | `1`–`9`, or `null` ("not rated") |
| `previous_severity_level` | integer or null | `null` for `"new"`; previous level for `"revised"` (powers the `Upgraded` alert) |
| `size_value` | number or null | Magnitude or event size |
| `size_unit` | string or null | Unit (e.g. `ml`, `mw`, `acres`) |
| `event_time` | string | ISO-8601 UTC timestamp |
| `status` | string | `automatic`, `reviewed`, `preliminary`, `open`, `closed` |
| `change` | string | `"new"` or `"revised"` |

---

## 4. FastAPI REST & WebSocket API

**Owner:** Maham (FastAPI container, read-only access to PostgreSQL)

### `GET /health`
Checks database and Redis connectivity.
- **200 OK:**
  ```json
  {
    "status": "ok",
    "postgres": "ok",
    "redis": "ok"
  }
  ```
- **503 Service Unavailable** if PostgreSQL or Redis cannot be reached.

### `GET /events?region=&days=30`
Lists events in the selected time window, newest first (`ORDER BY event_time DESC`).
- `region` (optional): `Pakistan`, `Afghanistan`, `India`, `China`, `World` (empty or `World` returns all regions).
- `days` (optional, default `30`, range `1`–`365`): lookback window from `NOW()`.
- **200 OK:**
  ```json
  {
    "region": "Pakistan",
    "days": 30,
    "count": 12,
    "region_counts": {
      "Pakistan": 12,
      "Afghanistan": 9,
      "India": 21,
      "China": 17,
      "World": 164
    },
    "events": [
      {
        "id": 105,
        "event_id": "PK-0412",
        "source": "csv_bulletin",
        "category": "earthquake",
        "region": "Pakistan",
        "title": "41 km NW of Chitral",
        "event_time": "2026-11-06T21:03:00Z",
        "updated_at": "2026-11-06T21:10:00Z",
        "longitude": 71.8,
        "latitude": 36.1,
        "depth_km": 18.0,
        "size_value": 5.8,
        "size_unit": "ML",
        "severity_level": 7,
        "status": "preliminary",
        "quality_flag": null
      }
    ]
  }
  ```

### `GET /events/{id}`
Returns full details for one event (used when the user taps an event to open the detail panel).
- **200 OK:** Same fields as above plus `batch_id`, `ingested_at`, and `nearby_24h_count` (count of other events in the same region within ±24 hours of `event_time`).
- **404 Not Found:** `{"detail": "Event not found"}`

### `WS /ws`
- Live WebSocket stream pushed to all connected browsers.
- Every message is the **exact same JSON** as the Redis `events.changed` message in Section 3.
- If the WebSocket disconnects, the browser automatically reconnects and reloads fresh data via `GET /events`.

---

## 5. Prometheus Metrics & Grafana Alerts

**Owner:** Both (Hamza exposes worker & ingestor metrics; Maham configures Prometheus, Grafana dashboards, and alerts)

### Worker Metrics (scraped every 15 s at `http://<worker-replica>:8001/metrics` via Docker DNS)

| Metric Name | Type | Labels | Purpose |
|---|---|---|---|
| `batches_processed_total` | Counter | `source` | Total batches completed (`done`) |
| `batches_failed_total` | Counter | `source` | Total batches permanently failed (`failed` / sent to DLQ) |
| `batch_processing_seconds` | Histogram | `source` | Processing time per batch (used for p95 panel) |
| `rows_written_total` | Counter | `source` | Total event rows inserted or revised |
| `rows_rejected_total` | Counter | `source`, `reason` | Total invalid rows sent to `rejected_rows` |
| `worker_busy` | Gauge | *(none)* | `1` while processing a batch, `0` when idle |

### Ingestor Metrics (pushed to Pushgateway `http://pushgateway:9091`, job `ingestor`)

| Metric Name | Type | Labels | Purpose |
|---|---|---|---|
| `ingestor_last_run_timestamp` | Gauge | *(none)* | Unix epoch timestamp of last completed ingestor run |
| `ingestor_batches_published` | Gauge | `source` | Number of batches published by the ingestor |
| `ingestor_fetch_failures` | Gauge | `source` | Number of failed source fetches |

### RabbitMQ Queue Metrics
- Scraped from RabbitMQ's built-in Prometheus plugin (`rabbitmq:15692`, per-queue endpoint).
- **Verification note (Rule 6):** We will inspect the live RabbitMQ `/metrics/per-object` output in Milestone 1/6 to confirm the exact metric names (typically `rabbitmq_queue_messages` filtered by `queue="batches.raw"` and `queue="batches.dlq"`) before finalizing Prometheus/Grafana queries.

### Grafana Alerts (provisioned from files in `monitoring/`)

| Alert Name | Condition | Duration | Why |
|---|---|---|---|
| `WorkerDown` | Healthy worker count `< EXPECTED_WORKERS` (`4`) | `30s` | A stopped Docker replica disappears from DNS discovery, so counting healthy workers (`count(up{job="worker"} == 1) < 4` or `absent`) catches missing workers reliably. |
| `QueueBacklog` | Messages in `batches.raw` `> 20` | `60s` | Shows workers are falling behind or Postgres is down. |
| `DeadLetterGrowing` | Messages in `batches.dlq` `> 0` | `30s` | Shows poison/corrupt files failed 3 times and need engineer attention. |
