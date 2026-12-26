#person2
"""EarthSense FastAPI service (Milestone 5: REST + Redis subscriber + WebSocket).

Implements Contract 4 from docs/contracts.md:
- GET /health
- GET /events?region=&days=30
- GET /events/{id}
- WS  /ws (forwards every JSON message from Redis channel `events.changed`)
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor
import redis
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [api] %(levelname)s %(message)s",
)

POSTGRES_HOST = os.getenv("POSTGRES_HOST", "postgres")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB = os.getenv("POSTGRES_DB", "earthsense")
POSTGRES_USER = os.getenv("POSTGRES_USER", "earthsense")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_CHANNEL = os.getenv("REDIS_CHANNEL", "events.changed")

VALID_REGIONS = ("Pakistan", "Afghanistan", "India", "China", "World")

# Active WebSocket clients connected to /ws
active_clients: set[WebSocket] = set()


async def broadcast_text(message_text: str) -> None:
    """Push a JSON text message to every connected WebSocket client."""
    if not active_clients:
        return
    dead: list[WebSocket] = []
    for ws in list(active_clients):
        try:
            await ws.send_text(message_text)
        except Exception:
            dead.append(ws)
    for ws in dead:
        active_clients.discard(ws)


async def redis_subscriber_loop() -> None:
    """Listen to Redis channel `events.changed` forever, reconnecting on errors."""
    while True:
        client = aioredis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)
        pubsub = client.pubsub()
        try:
            await pubsub.subscribe(REDIS_CHANNEL)
            logging.info("Subscribed to Redis channel '%s'", REDIS_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    await broadcast_text(str(message["data"]))
        except asyncio.CancelledError:
            await pubsub.unsubscribe(REDIS_CHANNEL)
            await client.aclose()
            raise
        except Exception as exc:
            logging.warning("Redis subscriber error (%s); reconnecting in 2s...", exc)
            try:
                await client.aclose()
            except Exception:
                pass
            await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(redis_subscriber_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="EarthSense API", version="0.5.0", lifespan=lifespan)


def get_db_connection():
    conn = psycopg2.connect(
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASSWORD,
        connect_timeout=3,
    )
    # Enforce read-only access at the database session level
    conn.set_session(readonly=True, autocommit=True)
    return conn


def format_timestamp(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def serialize_event(row: dict[str, Any], include_meta: bool = False) -> dict[str, Any]:
    item = {
        "id": row["id"],
        "event_id": row["event_id"],
        "source": row["source"],
        "category": row["category"],
        "region": row["region"],
        "title": row["title"],
        "event_time": format_timestamp(row["event_time"]),
        "updated_at": format_timestamp(row["updated_at"]),
        "longitude": row["longitude"],
        "latitude": row["latitude"],
        "depth_km": row["depth_km"],
        "size_value": row["size_value"],
        "size_unit": row["size_unit"],
        "severity_level": row["severity_level"],
        "status": row["status"],
        "quality_flag": row["quality_flag"],
    }
    if include_meta:
        item["batch_id"] = row["batch_id"]
        item["ingested_at"] = format_timestamp(row["ingested_at"])
    return item


@app.get("/health")
def health():
    pg_ok = False
    redis_ok = False

    try:
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            pg_ok = True
        finally:
            conn.close()
    except Exception:
        pg_ok = False

    try:
        r = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, socket_connect_timeout=2)
        redis_ok = bool(r.ping())
    except Exception:
        redis_ok = False

    payload = {
        "status": "ok" if (pg_ok and redis_ok) else "degraded",
        "postgres": "ok" if pg_ok else "error",
        "redis": "ok" if redis_ok else "error",
    }
    return JSONResponse(status_code=200 if (pg_ok and redis_ok) else 503, content=payload)


@app.get("/events")
def list_events(
    region: str = Query(default="", description="Pakistan, Afghanistan, India, China, or World"),
    days: int = Query(default=30, ge=1, le=365, description="Lookback window in days"),
) -> dict[str, Any]:
    selected_region = region.strip() or "World"
    if selected_region not in VALID_REGIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid region '{selected_region}'. Choose one of: {', '.join(VALID_REGIONS)}",
        )

    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT region, COUNT(*) AS cnt
                FROM events
                WHERE event_time >= NOW() - (%s * INTERVAL '1 day')
                GROUP BY region
                """,
                (days,),
            )
            counts_by_region = {r: 0 for r in VALID_REGIONS}
            total_world = 0
            for row in cur.fetchall():
                cnt = int(row["cnt"])
                if row["region"] in counts_by_region:
                    counts_by_region[row["region"]] = cnt
                total_world += cnt
            counts_by_region["World"] = total_world

            if selected_region == "World":
                cur.execute(
                    """
                    SELECT id, event_id, source, category, region, title,
                           event_time, updated_at, longitude, latitude, depth_km,
                           size_value, size_unit, severity_level, status, quality_flag
                    FROM events
                    WHERE event_time >= NOW() - (%s * INTERVAL '1 day')
                    ORDER BY event_time DESC
                    LIMIT 500
                    """,
                    (days,),
                )
            else:
                cur.execute(
                    """
                    SELECT id, event_id, source, category, region, title,
                           event_time, updated_at, longitude, latitude, depth_km,
                           size_value, size_unit, severity_level, status, quality_flag
                    FROM events
                    WHERE region = %s
                      AND event_time >= NOW() - (%s * INTERVAL '1 day')
                    ORDER BY event_time DESC
                    LIMIT 500
                    """,
                    (selected_region, days),
                )

            events = [serialize_event(row) for row in cur.fetchall()]
    finally:
        conn.close()

    return {
        "region": selected_region,
        "days": days,
        "count": len(events),
        "region_counts": counts_by_region,
        "events": events,
    }


@app.get("/events/{event_pk}")
def get_event(event_pk: int) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, event_id, source, category, region, title,
                       event_time, updated_at, longitude, latitude, depth_km,
                       size_value, size_unit, severity_level, status, quality_flag,
                       batch_id, ingested_at
                FROM events
                WHERE id = %s
                """,
                (event_pk,),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Event not found")

            cur.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM events
                WHERE region = %s
                  AND id <> %s
                  AND event_time BETWEEN %s - INTERVAL '24 hours' AND %s + INTERVAL '24 hours'
                """,
                (row["region"], row["id"], row["event_time"], row["event_time"]),
            )
            nearby_count = int(cur.fetchone()["cnt"])
    finally:
        conn.close()

    result = serialize_event(row, include_meta=True)
    result["nearby_24h_count"] = nearby_count
    return result


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    active_clients.add(websocket)
    logging.info("WebSocket client connected (total=%d)", len(active_clients))
    try:
        while True:
            # Wait for any client message or disconnect signal
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        active_clients.discard(websocket)
        logging.info("WebSocket client disconnected (total=%d)", len(active_clients))
