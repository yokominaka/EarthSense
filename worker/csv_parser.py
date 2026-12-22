"""CSV seismic bulletin parser (Milestone 4).

Rules from EarthSense_SPEC.md Section 4 & Section 7:
- Validates required header columns (missing/corrupt header raises ValueError
  so the whole batch retries and goes to the dead-letter queue after 3 attempts).
- Sets `updated_at` to the batch's `created_at` from the queue message (never now()),
  so replaying the same CSV batch leaves row counts unchanged.
- Routes every row through cleaner.clean_record() so bad rows go to `rejected_rows`
  while the rest of the batch finishes `done`.
"""

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any

from cleaner import clean_record

REQUIRED_COLUMNS = {
    "bulletin_id",
    "place",
    "date",
    "time",
    "time_zone",
    "latitude",
    "longitude",
    "depth",
    "depth_unit",
    "magnitude",
    "magnitude_scale",
    "status",
}


def _parse_created_at(created_at_str: str) -> datetime:
    text = created_at_str.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def parse_csv_bulletin(
    csv_text: str,
    batch_created_at: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse and clean a CSV seismic bulletin into (valid_events, rejected_rows)."""
    if not csv_text.strip():
        raise ValueError("Empty CSV bulletin file")

    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("Invalid CSV bulletin: missing header row")

    header_set = {col.strip() for col in reader.fieldnames if col}
    missing = REQUIRED_COLUMNS - header_set
    if missing:
        raise ValueError(f"Invalid CSV bulletin: missing columns {sorted(missing)}")

    updated_at = _parse_created_at(batch_created_at)
    valid_events: list[dict[str, Any]] = []
    rejected_rows: list[dict[str, Any]] = []

    for row in reader:
        # Normalize keys in case header had extra spaces
        clean_row = {(k.strip() if k else ""): (v.strip() if isinstance(v, str) else v) for k, v in row.items()}
        # Skip completely blank trailing lines
        if not any(clean_row.values()):
            continue

        raw_input = {
            "source": "csv_bulletin",
            "event_id": clean_row.get("bulletin_id"),
            "category": "earthquake",
            "title": clean_row.get("place"),
            "date_str": clean_row.get("date"),
            "time_str": clean_row.get("time"),
            "time_zone": clean_row.get("time_zone"),
            "updated_at": updated_at,
            "latitude": clean_row.get("latitude"),
            "longitude": clean_row.get("longitude"),
            "depth": clean_row.get("depth"),
            "depth_unit": clean_row.get("depth_unit"),
            "size_value": clean_row.get("magnitude"),
            "size_unit": clean_row.get("magnitude_scale"),
            "status": clean_row.get("status") or "preliminary",
            "raw_record": json.dumps(clean_row, sort_keys=True),
        }

        cleaned, rejected = clean_record(raw_input)
        if cleaned is not None:
            valid_events.append(cleaned)
        elif rejected is not None:
            rejected_rows.append(rejected)

    return valid_events, rejected_rows
