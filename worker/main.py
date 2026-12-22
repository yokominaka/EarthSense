"""Milestone 1 placeholder worker.

Starts a tiny HTTP server on port 8001 answering /health so Docker's
healthcheck passes. Real RabbitMQ consumption, cleaning, and Prometheus
metrics are added in Milestones 2, 3, 4, 5, and 6.
"""

import logging
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [worker] %(levelname)s %(message)s",
)

PORT = int(os.getenv("WORKER_METRICS_PORT", "8001"))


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

    # Keep container logs clean by skipping per-healthcheck access lines
    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    logging.info("Worker skeleton started on port %d", PORT)
    server = HTTPServer(("0.0.0.0", PORT), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
