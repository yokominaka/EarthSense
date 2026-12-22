"""Milestone 1 placeholder ingestor.

Starts up, confirms the staging and CSV inbox folders are mounted,
and refreshes a heartbeat file so Docker's healthcheck passes.
Real USGS/EONET/CSV ingestion is added in Milestones 2 and 4.
"""

import logging
import os
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ingestor] %(levelname)s %(message)s",
)

STAGING_DIR = os.getenv("STAGING_DIR", "/data/staging")
CSV_INBOX_DIR = os.getenv("CSV_INBOX_DIR", "/data/csv_inbox")
HEARTBEAT_FILE = Path("/tmp/ingestor_alive")


def main() -> None:
    os.makedirs(STAGING_DIR, exist_ok=True)
    os.makedirs(CSV_INBOX_DIR, exist_ok=True)
    logging.info(
        "Ingestor skeleton started (staging=%s, csv_inbox=%s)",
        STAGING_DIR,
        CSV_INBOX_DIR,
    )

    while True:
        HEARTBEAT_FILE.touch()
        time.sleep(10)


if __name__ == "__main__":
    main()
