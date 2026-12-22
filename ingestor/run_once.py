"""Short-lived ingestor run (Milestone 6: USGS + backfill, EONET, CSV inbox + Pushgateway).

Rules from EarthSense_SPEC.md Section 5 & Section 9:
- Fetch raw bytes untouched (never clean or transform here).
- Write atomically via a .tmp file then rename into staging.
- Move CSV files from CSV_INBOX_DIR into staging so each is taken once.
- Best-effort INSERT into PostgreSQL `batches` (still stage & queue if Postgres is down).
- Publish one persistent JSON message per batch to durable RabbitMQ queue `batches.raw`.
- Push short-lived run metrics to Prometheus Pushgateway and exit.
"""

import argparse
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pika
import psycopg2
import requests
from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ingestor] %(levelname)s %(message)s",
)
logging.getLogger("pika").setLevel(logging.WARNING)

STAGING_DIR = Path(os.getenv("STAGING_DIR", "/data/staging"))
CSV_INBOX_DIR = Path(os.getenv("CSV_INBOX_DIR", "/data/csv_inbox"))
BACKFILL_MARKER = STAGING_DIR / ".usgs_backfill_done"

USGS_HOURLY_URL = os.getenv(
    "USGS_HOURLY_URL",
    "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
)
USGS_BACKFILL_URL = os.getenv(
    "USGS_BACKFILL_URL",
    "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_month.geojson",
)
EONET_API_URL = os.getenv(
    "EONET_API_URL",
    "https://eonet.gsfc.nasa.gov/api/v3/events",
)
EONET_DAYS = os.getenv("EONET_DAYS", "30")
EONET_LIMIT = os.getenv("EONET_LIMIT", "100")
EONET_CATEGORIES = os.getenv("EONET_CATEGORIES", "wildfires,volcanoes,severeStorms")
PUSHGATEWAY_URL = os.getenv("PUSHGATEWAY_URL", "http://pushgateway:9091")

POSTGRES_HOST = os.getenv("POSTGRES_HOST", "postgres")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB = os.getenv("POSTGRES_DB", "earthsense")
POSTGRES_USER = os.getenv("POSTGRES_USER", "earthsense")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", "5672"))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "earthsense")
RABBITMQ_PASSWORD = os.getenv("RABBITMQ_PASSWORD", "")
RABBITMQ_QUEUE = os.getenv("RABBITMQ_QUEUE", "batches.raw")
RABBITMQ_DLQ = os.getenv("RABBITMQ_DLQ", "batches.dlq")


def utc_now_parts() -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.strftime("%Y-%m-%dT%H-%M-%SZ")


def save_raw_atomically(source: str, filename: str, raw_bytes: bytes) -> str:
    """Write bytes to a .tmp file first, then rename so workers never read partial files."""
    source_dir = STAGING_DIR / source
    source_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = source_dir / f"{filename}.tmp"
    final_path = source_dir / filename

    tmp_path.write_bytes(raw_bytes)
    os.replace(tmp_path, final_path)
    return str(final_path)


def register_batch_best_effort(source: str, file_path: str, created_at: str) -> None:
    """Try to insert a pending batch row; if PostgreSQL is down, log and continue."""
    try:
        conn = psycopg2.connect(
            host=POSTGRES_HOST,
            port=POSTGRES_PORT,
            dbname=POSTGRES_DB,
            user=POSTGRES_USER,
            password=POSTGRES_PASSWORD,
            connect_timeout=3,
        )
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO batches (source, file_path, status, created_at)
                        VALUES (%s, %s, 'pending', %s)
                        ON CONFLICT (file_path) DO NOTHING
                        """,
                        (source, file_path, created_at),
                    )
        finally:
            conn.close()
    except Exception as exc:
        logging.warning(
            "PostgreSQL unavailable while registering batch %s (worker will register it later): %s",
            file_path,
            exc,
        )


def publish_batch_message(file_path: str, source: str, created_at: str) -> None:
    """Publish one persistent JSON message matching Contract 2 in docs/contracts.md."""
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
    params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials,
        heartbeat=30,
        blocked_connection_timeout=10,
    )
    payload = {
        "file_path": file_path,
        "source": source,
        "created_at": created_at,
    }
    body = json.dumps(payload).encode("utf-8")

    for attempt in range(1, 6):
        try:
            connection = pika.BlockingConnection(params)
            try:
                channel = connection.channel()
                channel.queue_declare(queue=RABBITMQ_QUEUE, durable=True)
                channel.queue_declare(queue=RABBITMQ_DLQ, durable=True)
                channel.basic_publish(
                    exchange="",
                    routing_key=RABBITMQ_QUEUE,
                    body=body,
                    properties=pika.BasicProperties(
                        delivery_mode=2,
                        content_type="application/json",
                    ),
                )
                return
            finally:
                connection.close()
        except Exception as exc:
            if attempt == 5:
                raise
            logging.warning(
                "RabbitMQ publish attempt %d/5 failed (%s); retrying in 2s...",
                attempt,
                exc,
            )
            time.sleep(2)


def stage_and_queue(source: str, filename: str, raw_bytes: bytes) -> str:
    """Save untouched raw bytes to staging, register best-effort, and publish queue message."""
    created_at, _ = utc_now_parts()
    file_path = save_raw_atomically(source, filename, raw_bytes)
    logging.info("Staged %d raw bytes to %s", len(raw_bytes), file_path)
    register_batch_best_effort(source, file_path, created_at)
    publish_batch_message(file_path, source, created_at)
    logging.info("Published batch message for %s to %s", file_path, RABBITMQ_QUEUE)
    return file_path


def ingest_usgs_feed(url: str, suffix: str) -> None:
    """Fetch a USGS GeoJSON feed untouched and queue it."""
    _, stamp = utc_now_parts()
    logging.info("Fetching USGS feed: %s", url)
    response = requests.get(url, timeout=25)
    response.raise_for_status()
    stage_and_queue("usgs", f"{stamp}_{suffix}.geojson", response.content)


def ingest_eonet() -> None:
    """Fetch NASA EONET open events with strict limit/days/category parameters."""
    _, stamp = utc_now_parts()
    params = {
        "status": "open",
        "days": EONET_DAYS,
        "limit": EONET_LIMIT,
        "category": EONET_CATEGORIES,
    }
    logging.info("Fetching NASA EONET feed: %s params=%s", EONET_API_URL, params)
    response = requests.get(EONET_API_URL, params=params, timeout=30)
    response.raise_for_status()
    stage_and_queue("eonet", f"{stamp}_eonet.json", response.content)


def ingest_csv_inbox() -> int:
    """Move each CSV file from CSV_INBOX_DIR into staging once and queue a batch."""
    CSV_INBOX_DIR.mkdir(parents=True, exist_ok=True)
    csv_files = sorted(CSV_INBOX_DIR.glob("*.csv"))
    if not csv_files:
        logging.info("CSV inbox empty (%s)", CSV_INBOX_DIR)
        return 0

    count = 0
    for csv_path in csv_files:
        _, stamp = utc_now_parts()
        raw_bytes = csv_path.read_bytes()
        stage_and_queue("csv_bulletin", f"{stamp}_{csv_path.name}", raw_bytes)
        csv_path.unlink()
        logging.info("Moved inbox CSV %s into staging", csv_path.name)
        count += 1

    return count


def push_metrics(published: dict[str, int], failures: dict[str, int]) -> None:
    """Push short-lived ingestor metrics (Contract 5) to Prometheus Pushgateway."""
    registry = CollectorRegistry()
    last_run = Gauge(
        "ingestor_last_run_timestamp",
        "Unix timestamp of the last completed ingestor run",
        registry=registry,
    )
    batches_pub = Gauge(
        "ingestor_batches_published",
        "Number of batches published during the last ingestor run",
        ["source"],
        registry=registry,
    )
    fetch_fail = Gauge(
        "ingestor_fetch_failures",
        "Number of failed source fetches during the last ingestor run",
        ["source"],
        registry=registry,
    )

    last_run.set(time.time())
    for src in ("usgs", "eonet", "csv_bulletin"):
        batches_pub.labels(source=src).set(published.get(src, 0))
        fetch_fail.labels(source=src).set(failures.get(src, 0))

    try:
        push_to_gateway(PUSHGATEWAY_URL, job="ingestor", registry=registry, timeout=5)
        logging.info(
            "Pushed ingestor metrics to %s (published=%s, failures=%s)",
            PUSHGATEWAY_URL,
            published,
            failures,
        )
    except Exception as exc:
        logging.warning("Could not push metrics to Pushgateway (%s): %s", PUSHGATEWAY_URL, exc)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one EarthSense ingestor cycle.")
    parser.add_argument("--backfill", action="store_true", help="Also run one-off 30-day USGS backfill if not yet done")
    parser.add_argument("--csv-only", action="store_true", help="Only scan CSV inbox (skip external APIs)")
    args = parser.parse_args()

    published = {"usgs": 0, "eonet": 0, "csv_bulletin": 0}
    failures = {"usgs": 0, "eonet": 0, "csv_bulletin": 0}

    if not args.csv_only:
        if args.backfill and not BACKFILL_MARKER.exists():
            try:
                ingest_usgs_feed(USGS_BACKFILL_URL, "4.5_month_backfill")
                BACKFILL_MARKER.touch()
                published["usgs"] += 1
                logging.info("Marked 30-day USGS backfill complete (%s)", BACKFILL_MARKER)
            except Exception as exc:
                failures["usgs"] += 1
                logging.error("USGS 30-day backfill failed: %s", exc)

        try:
            ingest_usgs_feed(USGS_HOURLY_URL, "all_hour")
            published["usgs"] += 1
        except Exception as exc:
            failures["usgs"] += 1
            logging.error("USGS hourly fetch failed: %s", exc)

        try:
            ingest_eonet()
            published["eonet"] += 1
        except Exception as exc:
            failures["eonet"] += 1
            logging.error("NASA EONET fetch failed: %s", exc)

    try:
        published["csv_bulletin"] += ingest_csv_inbox()
    except Exception as exc:
        failures["csv_bulletin"] += 1
        logging.error("CSV inbox scan failed: %s", exc)

    push_metrics(published, failures)


if __name__ == "__main__":
    main()
