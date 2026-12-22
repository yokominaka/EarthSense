"""USGS GeoJSON normalizer (Milestone 3: wired into full cleaning engine).

Extracts raw USGS fields and passes every feature through cleaner.clean_record(),
returning both valid events and rejected rows (never dropping bad rows silently).
"""

import json
from datetime import datetime, timezone
from typing import Any

from cleaner import clean_record


def ms_to_utc(epoch_ms: int | float | None) -> datetime | None:
    """Convert USGS epoch milliseconds to a timezone-aware UTC datetime."""
    if epoch_ms is None:
        return None
    try:
        return datetime.fromtimestamp(float(epoch_ms) / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def parse_usgs_geojson(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize and clean a USGS FeatureCollection into (valid_events, rejected_rows)."""
    features = data.get("features")
    if not isinstance(features, list):
        raise ValueError("Invalid USGS GeoJSON: 'features' must be a list")

    valid_events: list[dict[str, Any]] = []
    rejected_rows: list[dict[str, Any]] = []

    for feat in features:
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []

        lon = coords[0] if len(coords) >= 1 else None
        lat = coords[1] if len(coords) >= 2 else None
        depth = coords[2] if len(coords) >= 3 else None

        event_time = ms_to_utc(props.get("time"))
        updated_at = ms_to_utc(props.get("updated")) or event_time

        raw_input = {
            "source": "usgs",
            "event_id": feat.get("id"),
            "category": props.get("type") or "earthquake",
            "title": props.get("place") or props.get("title"),
            "event_time": event_time,
            "updated_at": updated_at,
            "longitude": lon,
            "latitude": lat,
            "depth": depth,
            "depth_unit": "km",  # USGS GeoJSON depths are always declared in km
            "size_value": props.get("mag"),
            "size_unit": props.get("magType"),
            "status": props.get("status") or "automatic",
            "raw_record": json.dumps(feat, sort_keys=True),
        }

        cleaned, rejected = clean_record(raw_input)
        if cleaned is not None:
            valid_events.append(cleaned)
        elif rejected is not None:
            rejected_rows.append(rejected)

    return valid_events, rejected_rows
