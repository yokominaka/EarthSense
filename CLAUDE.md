# EarthSense — Working Rules & Session Continuity Guide

This file records the rules for building EarthSense and tracks which milestone we are currently on so any new session can continue cleanly.

## Project Summary

EarthSense is a live earthquake and natural-event data pipeline built for our "Programming with AI" course project. It collects raw data from USGS, NASA EONET, and local CSV bulletins, cleans it with 4 identical workers via RabbitMQ, stores it in PostgreSQL, streams live updates via Redis + FastAPI WebSockets to a single-page citizen dashboard, and monitors pipeline health with Prometheus, Pushgateway, and Grafana.

## Team Ownership

| Member | Roll No. | Owns |
|---|---|---|
| Hamza Naseer | 2025-AI-411 | Ingestor, staging volume, RabbitMQ, workers, PostgreSQL schema, cleaning rules |
| Maham Abid | 2025-AI-372 | Redis events, FastAPI REST + WebSocket, web UI, Prometheus, Grafana, Docker Compose |

Both team members must be able to explain every part of the system during the viva.

## Working Rules (from `EarthSense_SPEC.md`)

1. **One milestone at a time**, strictly in order (0 → 8). Never start the next milestone until the user says `"next"`.
2. **Plan first**: At the start of every milestone, show a short plan listing the files to create or change and wait for the user's `"OK"`.
3. **End-of-milestone checklist**:
   - Run the milestone's acceptance checks and show real command output. If a check fails or cannot be run, say so honestly. Never claim something works without testing it.
   - Explain new code in simple words: what each file does, why it exists, and what breaks without it.
   - Ask 3 viva-style questions and correct the user's answers.
   - Update `README.md` and `docs/viva-notes.md`, then commit with a clear message.
4. **Keep code simple and readable**: Prefer short, plain, well-commented code over clever code. Do not add frameworks or extra services beyond `EarthSense_SPEC.md` without asking.
5. **No silent design changes**: If anything in the spec is wrong, contradictory, or impossible, stop and tell the user.
6. **Verify before coding**: Fetch each external URL once and inspect the real response before writing a parser. Check library and Docker image behavior instead of assuming it. Pin all image and package versions.
7. **Secrets**: All secrets and settings go in `.env` (git-ignored), with `.env.example` committed.

## Current Milestone Tracker

**Current Milestone:** Milestone 6 — **Completed & Committed** (worker `/metrics`, ingestor Pushgateway, Prometheus Docker DNS discovery + RabbitMQ per-queue scraping, Grafana file-provisioned slate health dashboard + all 3 alerts `WorkerDown`, `QueueBacklog`, `DeadLetterGrowing` verified firing and clearing live). Waiting for `"next"` to begin Milestone 7.

- [x] **Milestone 0:** Repo layout, `CLAUDE.md`, `.env.example`, `docs/contracts.md` [both]
- [x] **Milestone 1:** Docker Compose skeleton with all services, healthchecks, volumes, restart policies [Maham] & `db/schema.sql` [Hamza]
- [x] **Milestone 2:** Thin end-to-end slice (USGS only → staging → queue → 1 worker → Postgres → `GET /events` → plain page) [both]
- [x] **Milestone 3:** Full cleaning rules, `rejected_rows`, safe upsert, region polygons, severity levels + unit tests [Hamza]
- [x] **Milestone 4:** EONET adapter, CSV generator & inbox, 30-day backfill, 3 retries + dead-letter queue [Hamza]
- [x] **Milestone 5:** Redis publish, WebSocket, full UI with region tabs & citizen alerts, 4 worker replicas [Maham, Redis publish with Hamza]
- [x] **Milestone 6:** Worker metrics, Pushgateway, Prometheus, Grafana dashboards & alerts [Maham, worker metrics with Hamza]
- [ ] **Milestone 7:** Demo scripts in `tools/` for all 5 viva demos + `docs/demo.md` [both]
- [ ] **Milestone 8:** Hardening, clean-clone test (`docker compose down -v && docker compose up`), final `README.md` [both]

## Key Project Documents

- `EarthSense_SPEC.md` — full build specification (source of truth)
- `docs/contracts.md` — agreed interfaces between pipeline and delivery sides
- `docs/viva-notes.md` — plain-English explanations and viva Q&A notes
- `README.md` — project overview and run instructions
