"""EarthSense Worker (Milestone 3: full cleaning, rejects, safe upsert).

Cycle:
1. Receive one batch message from RabbitMQ (prefetch_count = 1).
2. Ensure batch row exists in PostgreSQL, mark status='processing', attempts + 1.
3. Read raw staged file, normalize, and run full cleaning rules.
4. In ONE transaction: upsert valid events, insert rejected_rows (replay-safe),
   and mark batch 'done' with rows_written and rows_rejected counts.
5. Acknowledge RabbitMQ message LAST (after commit).

If PostgreSQL is temporarily unavailable, wait with backoff and requeue
without failing the batch.
"""

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pika
import psycopg2

from usgs_parser import parse_usgs_geojson

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [worker] %(levelname)s %(message)s",
)
logging.getLogger("pika").setLevel(logging.WARNING)

HEALTH_PORT = int(os.getenv("WORKER_METRICS_PORT", "8001"))
DEMO_DELAY_SECONDS = float(os.getenv("DEMO_DELAY_SECONDS", "0"))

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


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


def start_health_server() -> None:
    server = HTTPServer(("0.0.0.0", HEALTH_PORT), HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logging.info("Worker health server listening on port %d", HEALTH_PORT)


def get_db_connection():
    return psycopg2.connect(
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        connect_timeout=5,
    )


UPSERT_EVENT_SQL = """
INSERT INTO events (
    source, event_id, category, region, title,
    event_time, updated_at, longitude, latitude, depth_km,
    size_value, size_unit, severity_level, status, quality_flag,
    batch_id
) VALUES (
    %(source)s, %(event_id)s, %(category)s, %(region)s, %(title)s,
    %(event_time)s, %(updated_at)s, %(longitude)s, %(latitude)s, %(depth_km)s,
    %(size_value)s, %(size_unit)s, %(severity_level)s, %(status)s, %(quality_flag)s,
    %(batch_id)s
)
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
"""

# Matches unique expression index idx_rejected_rows_unique (batch_id, md5(raw_record), reason)
INSERT_REJECT_SQL = """
INSERT INTO rejected_rows (batch_id, source, raw_record, reason)
VALUES (%(batch_id)s, %(source)s, %(raw_record)s, %(reason)s)
ON CONFLICT DO NOTHING;
"""


def process_batch(msg: dict) -> dict[str, int]:
    file_path = msg["file_path"]
    source = msg["source"]
    created_at = msg["created_at"]

    conn = get_db_connection()
    try:
        # Step 1: register batch if ingestor couldn't reach Postgres, then mark processing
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
                cur.execute(
                    """
                    UPDATE batches
                    SET status = 'processing',
                        attempts = attempts + 1,
                        updated_at = NOW()
                    WHERE file_path = %s
                    RETURNING batch_id
                    """,
                    (file_path,),
                )
                batch_id = cur.fetchone()[0]

        if DEMO_DELAY_SECONDS > 0:
            time.sleep(DEMO_DELAY_SECONDS)

        # Step 2: read raw staged file, normalize, and run cleaning rules
        if source != "usgs":
            raise ValueError(f"Source '{source}' is not implemented yet in Milestone 3")

        raw_data = json.loads(Path(file_path).read_text(encoding="utf-8"))
        valid_events, rejected_rows = parse_usgs_geojson(raw_data)

        # Step 3: upsert events, insert rejects, and mark batch done in ONE transaction
        rows_written = 0
        with conn:
            with conn.cursor() as cur:
                for rec in valid_events:
                    rec["batch_id"] = batch_id
                    cur.execute(UPSERT_EVENT_SQL, rec)
                    if cur.rowcount > 0:
                        rows_written += 1

                for rej in rejected_rows:
                    rej["batch_id"] = batch_id
                    cur.execute(INSERT_REJECT_SQL, rej)

                cur.execute(
                    """
                    UPDATE batches
                    SET status = 'done',
                        rows_written = %s,
                        rows_rejected = %s,
                        error_message = NULL,
                        updated_at = NOW()
                    WHERE batch_id = %s
                    """,
                    (rows_written, len(rejected_rows), batch_id),
                )

        logging.info(
            "Batch %s (%s) done: valid=%d, written_or_updated=%d, rejected=%d",
            batch_id,
            file_path,
            len(valid_events),
            rows_written,
            len(rejected_rows),
        )
        return {
            "batch_id": batch_id,
            "rows_written": rows_written,
            "rows_rejected": len(rejected_rows),
        }
    finally:
        conn.close()


def handle_message(channel, method, properties, body: bytes) -> None:
    try:
        msg = json.loads(body.decode("utf-8"))
        logging.info("Received batch message: %s", msg)
        process_batch(msg)
        # Ack LAST, only after database commit succeeds
        channel.basic_ack(delivery_tag=method.delivery_tag)
    except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
        logging.warning("Transient PostgreSQL error; backing off and requeuing: %s", exc)
        time.sleep(5)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
    except Exception as exc:
        # Full 3-retry + DLQ handling is added in Milestone 4
        logging.error("Failed to process batch message: %s", exc)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def consume_forever() -> None:
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
    params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials,
        heartbeat=60,
    )

    while True:
        try:
            connection = pika.BlockingConnection(params)
            channel = connection.channel()
            channel.queue_declare(queue=RABBITMQ_QUEUE, durable=True)
            channel.queue_declare(queue=RABBITMQ_DLQ, durable=True)
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(
                queue=RABBITMQ_QUEUE,
                on_message_callback=handle_message,
                auto_ack=False,
            )
            logging.info("Worker waiting for messages on queue '%s'...", RABBITMQ_QUEUE)
            channel.start_consuming()
        except Exception as exc:
            logging.warning("RabbitMQ connection error (%s); reconnecting in 3s...", exc)
            time.sleep(3)


def main() -> None:
    start_health_server()
    consume_forever()


if __name__ == "__main__":
    main()
