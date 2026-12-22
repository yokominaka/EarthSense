# EarthSense

Live earthquake and natural-event data pipeline built for our **Programming with AI** course project.

## Team

- **Hamza Naseer (2025-AI-411)** — Pipeline side: ingestor, staging, RabbitMQ, workers, PostgreSQL schema, cleaning rules.
- **Maham Abid (2025-AI-372)** — Delivery side: Redis pub/sub, FastAPI REST + WebSocket, web dashboard, Prometheus, Grafana, Docker Compose.

## What EarthSense Does

EarthSense fetches live earthquake and natural-event data from three sources (USGS, NASA EONET, and a local CSV seismic bulletin inbox), saves raw files untouched into staging, cleans them using 4 identical background workers via RabbitMQ, stores them in PostgreSQL, streams real-time updates over Redis + WebSockets to a single-page dashboard, and monitors pipeline health in Grafana.

## Current Progress

- **Milestone 0 (Done):** Repository layout, working rules (`CLAUDE.md`), `.env.example`, and approved shared contracts (`docs/contracts.md`).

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
