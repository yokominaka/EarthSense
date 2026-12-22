# EarthSense

Live earthquake and natural-event data pipeline built for our **Programming with AI** course project.

## Team

- **Hamza Naseer (2025-AI-411)** — Pipeline side: ingestor, staging, RabbitMQ, workers, PostgreSQL schema, cleaning rules.
- **Maham Abid (2025-AI-372)** — Delivery side: Redis pub/sub, FastAPI REST + WebSocket, web dashboard, Prometheus, Grafana, Docker Compose.

## What EarthSense Does

EarthSense fetches live earthquake and natural-event data from three sources (USGS, NASA EONET, and a local CSV seismic bulletin inbox), saves raw files untouched into staging, cleans them using 4 identical background workers via RabbitMQ, stores them in PostgreSQL, streams real-time updates over Redis + WebSockets to a single-page dashboard, and monitors pipeline health in Grafana.

## Current Progress

- **Milestone 0 (Done):** Repository layout, working rules (`CLAUDE.md`), `.env.example`, and approved shared contracts (`docs/contracts.md`).
- **Milestone 1 (Done):** Full 10-service `docker-compose.yml` skeleton (pinned versions, healthchecks, named volumes, restart policies) and `db/schema.sql` creating `batches`, `events`, and `rejected_rows` automatically on first boot.
- **Milestone 2 (Done):** Thin end-to-end USGS pipeline — cron ingestor stages raw hourly GeoJSON files and queues `batches.raw`, worker upserts into PostgreSQL and acks last, FastAPI serves `/health` and `/events`, and nginx serves the live earthquake table at `http://localhost:8088`.
- **Milestone 3 (Done):** Full data cleaning engine (`worker/cleaner.py`), coarse country polygons (`worker/regions.py`), 9-level severity scale, replay-safe `rejected_rows` logging, and 16 passing unit tests (`tests/`).
- **Milestone 4 (Done):** All three sources live — USGS hourly + one-off 30-day M4.5+ backfill, NASA EONET adapter (latest geometry, non-Point centre flagging, close-as-revision), seeded CSV bulletin generator (`tools/make_bulletin.py`) + inbox scanner, 3-retry dead-letter queue (`batches.dlq`), and 20 passing unit tests.
- **Milestone 5 (Done):** Live delivery & scaling — workers publish committed changes to Redis `events.changed`, FastAPI streams `WS /ws`, full citizen dashboard (`http://localhost:8088`) with region tabs, 9-lamp severity meter, "may change" badges, detail panel, citizen alerts (`BigQuake`, `Swarm`, `Upgraded`), automatic reconnect + REST reload, and **4 worker replicas** sharing `batches.raw`.
- **Milestone 6 (Done):** Full observability — worker `/metrics` (scraped via Prometheus Docker DNS discovery), ingestor Pushgateway metrics, RabbitMQ `/metrics/per-object` queue depth scraping, and Grafana (`http://localhost:3001`) auto-provisioned from files with the 12-panel **EarthSense Pipeline Health** dashboard and 3 verified alerts (`WorkerDown`, `QueueBacklog`, `DeadLetterGrowing`).
- **Milestone 7 (Done):** One-command viva demo scripts in `tools/demo_1_scaling.py` through `tools/demo_5_observability.py` plus the viva runbook in [docs/demo.md](docs/demo.md) — all five demos tested and passing live.

## Quick Start (Current Milestone)

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Start all 10 containers from a clean state:
   ```bash
   docker compose up -d --build
   ```
3. Check that every container is healthy:
   ```bash
   docker compose ps
   ```

### Default Local Ports (configurable in `.env`)

| Service | Default Port | URL / Notes |
|---|---|---|
| EarthSense Web UI (nginx) | `8088` | `http://localhost:8088` |
| FastAPI REST + WS | `8000` | `http://localhost:8000/health` |
| Grafana | `3001` | `http://localhost:3001` (login in `.env`) |
| Prometheus | `9090` | `http://localhost:9090` |
| Pushgateway | `9091` | `http://localhost:9091` |
| RabbitMQ Management | `15672` | `http://localhost:15672` |
| RabbitMQ Prometheus metrics | `15692` | `http://localhost:15692/metrics/per-object` |
| PostgreSQL | `5432` | `earthsense` database |
| Redis | `6379` | pub/sub broker |

## Project Layout

```text
EarthSense/
├── ingestor/      # Scheduled raw data fetcher (USGS, EONET, CSV inbox)
├── worker/        # Pool of 4 identical cleaning & upsert workers
├── api/           # FastAPI read-only REST + WebSocket service
├── ui/            # Plain HTML/CSS/JS live citizen dashboard (served via nginx)
├── monitoring/    # Prometheus, Pushgateway, and Grafana provisioned configs
├── db/            # PostgreSQL schema (schema.sql, added in Milestone 1)
├── tools/         # CSV bulletin generator & viva demo scripts
├── tests/         # Unit tests for cleaning, region polygons, severity scale
├── docs/          # Shared contracts, viva study notes, and demo guide
├── CLAUDE.md      # Working rules and milestone tracker
└── .env.example   # Environment variables template (copy to .env)
```

## Key Documents

- [Shared Contracts](docs/contracts.md) — agreed database schema, queue/Redis messages, API, and metrics.
- [Viva Study Notes](docs/viva-notes.md) — plain-English explanations and practice Q&A.
- [Working Rules](CLAUDE.md) — milestone checklist and workflow rules.

*(Run instructions, architecture diagram, cleaning rules, alerts, demos, and known limits will be filled in as each milestone is built and tested.)*
