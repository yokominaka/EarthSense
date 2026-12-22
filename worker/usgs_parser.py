"""USGS GeoJSON normalizer (Milestone 2).

Converts raw USGS GeoJSON features into our common event dictionary shape.
Full cleaning rules, region polygons, severity levels, and rejected_rows
logging are added in Milestone 3.
"""

from datetime import datetime, timezone
from typing import Any


def ms_to_utc(epoch_ms: int | float | None) -> datetime | None:
    """Convert USGS epoch milliseconds to a timezone-aware UTC datetime."""
    if epoch_ms is None:
        return None
    return datetime.fromtimestamp(epoch_ms / 1000.0, tz=timezone.utc)


def parse_usgs_geojson(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized event records from a USGS FeatureCollection."""
    features = data.get("features")
    if not isinstance(features, list):
        raise ValueError("Invalid USGS GeoJSON: 'features' must be a list")

    records: list[dict[str, Any]] = []
    for feat in features:
        event_id = feat.get("id")
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []

        # Skip incomplete rows in Milestone 2 (full rejection logging comes in Milestone 3)
        if not event_id or len(coords) < 2:
            continue

        lon = float(coords[0])
        lat = float(coords[1])
        depth_km = float(coords[2]) if len(coords) >= 3 and coords[2] is not None else None

        # Respect PostgreSQL CHECK bounds in Milestone 2
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            continue
        if depth_km is not None and not (-10.0 <= depth_km <= 800.0):
            continue

        event_time = ms_to_utc(props.get("time"))
        if event_time is None:
            continue
        updated_at = ms_to_utc(props.get("updated")) or event_time

        mag = props.get("mag")
        size_value = float(mag) if mag is not None else None
        size_unit = props.get("magType") or None

        title = (props.get("place") or props.get("title") or "Unknown location").strip()
        status = (props.get("status") or "automatic").strip().lower()
        category = (props.get("type") or "earthquake").strip().lower()

        records.append(
            {
                "source": "usgs",
                "event_id": str(event_id),
                "category": category,
                "region": "World",  # Country polygons added in Milestone 3
                "title": title,
                "event_time": event_time,
                "updated_at": updated_at,
                "longitude": lon,
                "latitude": lat,
                "depth_km": depth_km,
                "size_value": size_value,
                "size_unit": size_unit,
                "severity_level": None,  # 9-level severity scale added in Milestone 3
                "status": status,
                "quality_flag": None,
            }
        )

    return records
