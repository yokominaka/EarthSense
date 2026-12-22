-- EarthSense PostgreSQL Schema (runs automatically on first container start)
-- Owner: Hamza Naseer (2025-AI-411)
-- Matches Contract 1 in docs/contracts.md.

-- 1. batches: one row per raw staged file (created before events/rejected_rows for FKs)
CREATE TABLE IF NOT EXISTS batches (
    batch_id       BIGSERIAL PRIMARY KEY,
    source         TEXT NOT NULL CHECK (source IN ('usgs', 'eonet', 'csv_bulletin')),
    file_path      TEXT NOT NULL UNIQUE,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    attempts       INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    rows_written   INTEGER NOT NULL DEFAULT 0 CHECK (rows_written >= 0),
    rows_rejected  INTEGER NOT NULL DEFAULT 0 CHECK (rows_rejected >= 0),
    error_message  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. events: one row per cleaned earthquake or natural event
CREATE TABLE IF NOT EXISTS events (
    id              BIGSERIAL PRIMARY KEY,
    source          TEXT NOT NULL CHECK (source IN ('usgs', 'eonet', 'csv_bulletin')),
    event_id        TEXT NOT NULL,
    category        TEXT NOT NULL,
    region          TEXT NOT NULL
                    CHECK (region IN ('Pakistan', 'Afghanistan', 'India', 'China', 'World')),
    title           TEXT NOT NULL,
    event_time      TIMESTAMPTZ NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL,
    longitude       DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    latitude        DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    depth_km        DOUBLE PRECISION CHECK (depth_km IS NULL OR depth_km BETWEEN -10 AND 800),
    size_value      DOUBLE PRECISION,
    size_unit       TEXT,
    severity_level  SMALLINT CHECK (severity_level IS NULL OR severity_level BETWEEN 1 AND 9),
    status          TEXT NOT NULL,
    quality_flag    TEXT,
    batch_id        BIGINT NOT NULL REFERENCES batches(batch_id),
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source, event_id)
);

-- Fast lookups for region tabs (30-day window, newest first) and World tab (all regions)
CREATE INDEX IF NOT EXISTS idx_events_region_time ON events (region, event_time DESC);
CREATE INDEX IF NOT EXISTS idx_events_time ON events (event_time DESC);

-- 3. rejected_rows: audit log of rows that failed validation (never blocks a batch)
CREATE TABLE IF NOT EXISTS rejected_rows (
    id           BIGSERIAL PRIMARY KEY,
    batch_id     BIGINT NOT NULL REFERENCES batches(batch_id),
    source       TEXT NOT NULL CHECK (source IN ('usgs', 'eonet', 'csv_bulletin')),
    raw_record   TEXT NOT NULL,
    reason       TEXT NOT NULL,
    rejected_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Prevents duplicate reject rows when the same batch is replayed.
-- Using md5(raw_record) keeps the index small even for large raw JSON records.
CREATE UNIQUE INDEX IF NOT EXISTS idx_rejected_rows_unique
    ON rejected_rows (batch_id, md5(raw_record), reason);
