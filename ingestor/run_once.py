"""Short-lived ingestor run (Milestone 2: USGS hourly feed).

Rule from spec:
- Fetch raw bytes untouched (never clean or transform here).
- Write atomically via a .tmp file then rename into staging.
- Best-effort INSERT into PostgreSQL `batches` (still stage & queue if Postgres is down).
- Publish one persistent JSON message per batch to durable RabbitMQ queue `batches.raw`.
"""

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pika
import psycopg2
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ingestor] %(levelname)s %(message)s",
)
logging.getLogger("pika").setLevel(logging.WARNING)

STAGING_DIR = Path(os.getenv("STAGING_DIR", "/data/staging"))
USGS_HOURLY_URL = os.getenv(
    "USGS_HOURLY_URL",
    "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
)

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

    # Retry briefly in case RabbitMQ is finishing startup or restarting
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
                        delivery_mode=2,  # persistent across broker restarts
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


def ingest_usgs_hourly() -> None:
    """Fetch the live USGS hourly GeoJSON feed, stage raw bytes, and queue a batch."""
    now = datetime.now(timezone.utc)
    created_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp = now.strftime("%Y-%m-%dT%H-%M-%SZ")

    logging.info("Fetching USGS hourly feed: %s", USGS_HOURLY_URL)
    response = requests.get(USGS_HOURLY_URL, timeout=20)
    response.raise_for_status()

    filename = f"{stamp}_all_hour.geojson"
    file_path = save_raw_atomically("usgs", filename, response.content)
    logging.info("Staged %d raw bytes to %s", len(response.content), file_path)

    register_batch_best_effort("usgs", file_path, created_at)
    publish_batch_message(file_path, "usgs", created_at)
    logging.info("Published batch message for %s to %s", file_path, RABBITMQ_QUEUE)


def main() -> None:
    try:
        ingest_usgs_hourly()
    except Exception as exc:
        logging.error("USGS hourly fetch failed: %s", exc)


if __name__ == "__main__":
    main()
