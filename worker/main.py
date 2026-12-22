"""EarthSense Worker (Milestone 6: full pipeline + Prometheus /metrics).

Cycle:
1. Receive one batch message from RabbitMQ (prefetch_count = 1).
2. Mark worker_busy = 1 and start timer.
3. Register/find the batch in PostgreSQL, mark status='processing', attempts + 1.
4. Read raw staged file, normalize (usgs / eonet / csv_bulletin), and clean.
5. In ONE transaction: check previous severity, upsert valid events, insert
   rejected_rows (replay-safe), and mark batch 'done' with counts.
6. ONLY AFTER commit: publish changed rows to Redis `events.changed`.
7. Update Prometheus metrics and acknowledge RabbitMQ message LAST.
"""

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pika
import psycopg2
import redis
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from csv_parser import parse_csv_bulletin
from eonet_parser import parse_eonet_json
from usgs_parser import parse_usgs_geojson

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [worker] %(levelname)s %(message)s",
)
logging.getLogger("pika").setLevel(logging.WARNING)

METRICS_PORT = int(os.getenv("WORKER_METRICS_PORT", "8001"))
MAX_BATCH_ATTEMPTS = int(os.getenv("MAX_BATCH_ATTEMPTS", "3"))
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

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_CHANNEL = os.getenv("REDIS_CHANNEL", "events.changed")

# --- Prometheus Metrics (Contract 5 in docs/contracts.md) ---
BATCHES_PROCESSED = Counter(
    "batches_processed_total",
    "Total batches successfully processed by this worker",
    ["source"],
)
BATCHES_FAILED = Counter(
    "batches_failed_total",
    "Total batches permanently failed and sent to dead-letter queue",
    ["source"],
)
BATCH_PROCESSING_SECONDS = Histogram(
    "batch_processing_seconds",
    "Time spent processing a single batch in seconds",
    ["source"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)
ROWS_WRITTEN = Counter(
    "rows_written_total",
    "Total event rows inserted or revised in PostgreSQL",
    ["source"],
)
ROWS_REJECTED = Counter(
    "rows_rejected_total",
    "Total invalid rows recorded in rejected_rows",
    ["source", "reason"],
)
WORKER_BUSY = Gauge(
    "worker_busy",
    "1 while the worker is actively processing a batch, 0 when idle",
)

# Pre-initialize zero baselines so Prometheus rate() works on the very first batch
WORKER_BUSY.set(0)
for _src in ("usgs", "eonet", "csv_bulletin"):
    BATCHES_PROCESSED.labels(source=_src)
    BATCHES_FAILED.labels(source=_src)
    ROWS_WRITTEN.labels(source=_src)


class WorkerHTTPHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        elif self.path == "/metrics":
            payload = generate_latest()
            self.send_response(200)
            self.send_header("Content-Type", CONTENT_TYPE_LATEST)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


def start_metrics_server() -> None:
    server = HTTPServer(("0.0.0.0", METRICS_PORT), WorkerHTTPHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logging.info("Worker health & Prometheus /metrics server listening on port %d", METRICS_PORT)


def get_db_connection():
    return psycopg2.connect(
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        connect_timeout=5,
    )


def format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
WHERE EXCLUDED.updated_at > events.updated_at
RETURNING id;
"""

INSERT_REJECT_SQL = """
INSERT INTO rejected_rows (batch_id, source, raw_record, reason)
VALUES (%(batch_id)s, %(source)s, %(raw_record)s, %(reason)s)
ON CONFLICT DO NOTHING;
"""


def parse_staged_file(source: str, file_path: str, created_at: str) -> tuple[list[dict], list[dict]]:
    """Read raw staged file and dispatch to the matching source adapter."""
    text = Path(file_path).read_text(encoding="utf-8")

    if source == "usgs":
        return parse_usgs_geojson(json.loads(text))
    if source == "eonet":
        return parse_eonet_json(json.loads(text))
    if source == "csv_bulletin":
        return parse_csv_bulletin(text, created_at)

    raise ValueError(f"Unsupported source: {source}")


def start_batch_attempt(conn, source: str, file_path: str, created_at: str) -> tuple[int, int]:
    """Ensure batch exists, mark processing, and increment attempts. Returns (batch_id, attempts)."""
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
                RETURNING batch_id, attempts
                """,
                (file_path,),
            )
            batch_id, attempts = cur.fetchone()
    return int(batch_id), int(attempts)


def mark_batch_error(conn, batch_id: int, status: str, error_message: str) -> None:
    """Update batch status to 'pending' (retry) or 'failed' (dead-lettered)."""
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE batches
                SET status = %s,
                    error_message = %s,
                    updated_at = NOW()
                WHERE batch_id = %s
                """,
                (status, error_message[:1000], batch_id),
            )


def publish_redis_changes(changes: list[dict]) -> None:
    """Publish committed event changes to Redis channel `events.changed` (Contract 3)."""
    if not changes:
        return
    try:
        r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, socket_connect_timeout=3)
        pipe = r.pipeline()
        for msg in changes:
            pipe.publish(REDIS_CHANNEL, json.dumps(msg))
        pipe.execute()
        logging.info("Published %d event change(s) to Redis channel '%s'", len(changes), REDIS_CHANNEL)
    except Exception as exc:
        logging.warning("Could not publish %d change(s) to Redis: %s", len(changes), exc)


def process_batch(msg: dict) -> dict[str, int]:
    """Process one batch end-to-end, publish committed changes to Redis, and update metrics."""
    file_path = msg["file_path"]
    source = msg["source"]
    created_at = msg["created_at"]

    start_ts = time.perf_counter()
    WORKER_BUSY.set(1)
    conn = get_db_connection()
    changes: list[dict] = []
    try:
        batch_id, attempts = start_batch_attempt(conn, source, file_path, created_at)

        if DEMO_DELAY_SECONDS > 0:
            time.sleep(DEMO_DELAY_SECONDS)

        try:
            valid_events, rejected_rows = parse_staged_file(source, file_path, created_at)
        except Exception as parse_exc:
            parse_exc.batch_id = batch_id  # type: ignore[attr-defined]
            parse_exc.attempts = attempts  # type: ignore[attr-defined]
            raise

        rows_written = 0
        new_rejects: list[dict] = []
        with conn:
            with conn.cursor() as cur:
                for rec in valid_events:
                    cur.execute(
                        "SELECT severity_level FROM events WHERE source = %s AND event_id = %s",
                        (rec["source"], rec["event_id"]),
                    )
                    existing = cur.fetchone()
                    change_type = "new" if existing is None else "revised"
                    prev_severity = existing[0] if existing is not None else None

                    rec["batch_id"] = batch_id
                    cur.execute(UPSERT_EVENT_SQL, rec)
                    returned = cur.fetchone()

                    if returned is not None:
                        rows_written += 1
                        event_pk = int(returned[0])
                        changes.append(
                            {
                                "event_id": rec["event_id"],
                                "id": event_pk,
                                "source": rec["source"],
                                "region": rec["region"],
                                "category": rec["category"],
                                "title": rec["title"],
                                "severity_level": rec["severity_level"],
                                "previous_severity_level": prev_severity,
                                "size_value": rec["size_value"],
                                "size_unit": rec["size_unit"],
                                "event_time": format_utc(rec["event_time"]),
                                "status": rec["status"],
                                "change": change_type,
                            }
                        )

                for rej in rejected_rows:
                    rej["batch_id"] = batch_id
                    cur.execute(INSERT_REJECT_SQL, rej)
                    if cur.rowcount > 0:
                        new_rejects.append(rej)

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

        # Publish to Redis ONLY after the PostgreSQL transaction has committed
        publish_redis_changes(changes)

        # Record Prometheus metrics after commit
        elapsed = time.perf_counter() - start_ts
        BATCH_PROCESSING_SECONDS.labels(source=source).observe(elapsed)
        BATCHES_PROCESSED.labels(source=source).inc()
        if rows_written > 0:
            ROWS_WRITTEN.labels(source=source).inc(rows_written)
        for rej in new_rejects:
            ROWS_REJECTED.labels(source=source, reason=rej["reason"]).inc()

        logging.info(
            "Batch %s [%s] (%s) done in %.2fs: valid=%d, written_or_updated=%d, rejected=%d",
            batch_id,
            source,
            file_path,
            elapsed,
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
        WORKER_BUSY.set(0)
        conn.close()


def publish_to_dlq(channel, payload: dict) -> None:
    """Publish a permanently failed batch message to the durable dead-letter queue."""
    channel.basic_publish(
        exchange="",
        routing_key=RABBITMQ_DLQ,
        body=json.dumps(payload).encode("utf-8"),
        properties=pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json",
        ),
    )


def handle_message(channel, method, properties, body: bytes) -> None:
    try:
        msg = json.loads(body.decode("utf-8"))
        if not all(k in msg for k in ("file_path", "source", "created_at")):
            raise ValueError("Queue message missing required keys (file_path, source, created_at)")
    except Exception as exc:
        logging.error("Malformed queue message sent straight to DLQ: %s", exc)
        BATCHES_FAILED.labels(source="unknown").inc()
        publish_to_dlq(channel, {"raw_body": body.decode("utf-8", errors="replace"), "error": str(exc)})
        channel.basic_ack(delivery_tag=method.delivery_tag)
        return

    try:
        logging.info("Received batch message: %s", msg)
        process_batch(msg)
        # Ack LAST, only after database commit and Redis publish
        channel.basic_ack(delivery_tag=method.delivery_tag)
    except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
        logging.warning("Transient PostgreSQL error; backing off 5s and requeuing: %s", exc)
        time.sleep(5)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
    except Exception as exc:
        batch_id = getattr(exc, "batch_id", None)
        attempts = getattr(exc, "attempts", MAX_BATCH_ATTEMPTS)
        source = str(msg.get("source") or "unknown")
        err_text = f"{type(exc).__name__}: {exc}"

        if attempts < MAX_BATCH_ATTEMPTS:
            logging.warning(
                "Batch %s failed attempt %d/%d (%s); requeuing...",
                batch_id,
                attempts,
                MAX_BATCH_ATTEMPTS,
                err_text,
            )
            if batch_id is not None:
                try:
                    conn = get_db_connection()
                    try:
                        mark_batch_error(conn, batch_id, "pending", err_text)
                    finally:
                        conn.close()
                except Exception:
                    pass
            time.sleep(1)
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
        else:
            logging.error(
                "Batch %s failed %d/%d attempts (%s); sending to %s and marking failed.",
                batch_id,
                attempts,
                MAX_BATCH_ATTEMPTS,
                err_text,
                RABBITMQ_DLQ,
            )
            BATCHES_FAILED.labels(source=source).inc()
            dlq_payload = {**msg, "batch_id": batch_id, "attempts": attempts, "error": err_text}
            publish_to_dlq(channel, dlq_payload)
            if batch_id is not None:
                try:
                    conn = get_db_connection()
                    try:
                        mark_batch_error(conn, batch_id, "failed", err_text)
                    finally:
                        conn.close()
                except Exception:
                    pass
            channel.basic_ack(delivery_tag=method.delivery_tag)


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
    start_metrics_server()
    consume_forever()


if __name__ == "__main__":
    main()
