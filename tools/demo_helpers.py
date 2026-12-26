#person2
"""Shared standard-library helpers for the 5 EarthSense viva demo scripts.

Uses ONLY Python's built-in standard library so every demo runs with one
command on Windows, macOS, and Linux without installing host pip packages.
"""

import base64
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]


def load_env() -> dict[str, str]:
    """Read key=value settings from .env (falling back to .env.example defaults)."""
    values: dict[str, str] = {}
    for candidate in (ROOT_DIR / ".env.example", ROOT_DIR / ".env"):
        if not candidate.exists():
            continue
        for line in candidate.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    return values


ENV = load_env()
POSTGRES_USER = ENV.get("POSTGRES_USER", "earthsense")
POSTGRES_DB = ENV.get("POSTGRES_DB", "earthsense")
GRAFANA_PORT = ENV.get("GRAFANA_PORT", "3001")
GRAFANA_USER = ENV.get("GRAFANA_ADMIN_USER", "admin")
GRAFANA_PASS = ENV.get("GRAFANA_ADMIN_PASSWORD", "change_me_grafana")
UI_PORT = ENV.get("UI_PORT", "8088")
PROMETHEUS_PORT = ENV.get("PROMETHEUS_PORT", "9090")


def run_cmd(
    args: list[str],
    *,
    env_overrides: dict[str, str] | None = None,
    stdin_text: str | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a command from the project root directory."""
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        args,
        cwd=ROOT_DIR,
        env=env,
        input=stdin_text,
        text=True,
        capture_output=True,
        check=check,
    )


def compose(
    *args: str,
    env_overrides: dict[str, str] | None = None,
    stdin_text: str | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return run_cmd(
        ["docker", "compose", *args],
        env_overrides=env_overrides,
        stdin_text=stdin_text,
        check=check,
    )


def psql_query(sql: str) -> str:
    """Run a SQL query against the Postgres container and return trimmed rows."""
    res = compose(
        "exec", "-T", "postgres",
        "psql", "-U", POSTGRES_USER, "-d", POSTGRES_DB,
        "-t", "-A", "-F", "|", "-c", sql,
    )
    return res.stdout.strip()


def queue_depths() -> dict[str, int]:
    """Return current RabbitMQ message counts for batches.raw and batches.dlq."""
    res = compose("exec", "-T", "rabbitmq", "rabbitmqctl", "list_queues", "-q", "name", "messages")
    depths = {"batches.raw": 0, "batches.dlq": 0}
    for line in res.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].isdigit():
            depths[parts[0]] = int(parts[1])
    return depths


def wait_for_queue_empty(timeout_sec: int = 180, poll_sec: float = 0.5) -> float:
    """Wait until batches.raw reaches 0 messages (ready + unacked). Returns elapsed seconds."""
    start = time.perf_counter()
    deadline = start + timeout_sec
    while time.perf_counter() < deadline:
        if queue_depths().get("batches.raw", 0) == 0:
            return time.perf_counter() - start
        time.sleep(poll_sec)
    raise TimeoutError(f"Queue batches.raw did not drain within {timeout_sec}s")


def set_workers(replicas: int, delay_seconds: float = 0.0) -> None:
    """Scale worker replicas and set DEMO_DELAY_SECONDS without editing .env."""
    print(f"-> Setting worker replicas={replicas}, DEMO_DELAY_SECONDS={delay_seconds} ...")
    compose(
        "up", "-d", "--wait", "--force-recreate", "worker",
        env_overrides={
            "WORKER_REPLICAS": str(replicas),
            "DEMO_DELAY_SECONDS": str(delay_seconds),
        },
    )


def run_in_ingestor(python_code: str) -> str:
    """Run a short Python snippet inside the ingestor container (has pika + staging volume)."""
    res = compose("exec", "-T", "ingestor", "python", "-", stdin_text=python_code)
    return res.stdout.strip()


def get_grafana_alerts() -> dict[str, str]:
    """Query Grafana's Unified Alerting rules API and return {alert_name: state}."""
    token = base64.b64encode(f"{GRAFANA_USER}:{GRAFANA_PASS}".encode()).decode()
    req = urllib.request.Request(
        f"http://localhost:{GRAFANA_PORT}/api/prometheus/grafana/api/v1/rules",
        headers={"Authorization": f"Basic {token}"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    states: dict[str, str] = {}
    for group in data.get("data", {}).get("groups", []):
        for rule in group.get("rules", []):
            states[rule["name"]] = rule["state"]
    return states


def wait_for_alert_state(alert_name: str, expected: str, timeout_sec: int = 120) -> str:
    """Poll Grafana until `alert_name` reaches `expected` state ('firing' or 'inactive')."""
    deadline = time.time() + timeout_sec
    last_state = "unknown"
    while time.time() < deadline:
        last_state = get_grafana_alerts().get(alert_name, "missing")
        if last_state == expected:
            return last_state
        time.sleep(5)
    return last_state
