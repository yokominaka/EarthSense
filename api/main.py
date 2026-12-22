"""Milestone 1 placeholder FastAPI service.

Serves GET /health so Docker's healthcheck passes.
PostgreSQL queries and WebSocket streaming are added in Milestones 2 and 5.
"""

from fastapi import FastAPI

app = FastAPI(title="EarthSense API", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
