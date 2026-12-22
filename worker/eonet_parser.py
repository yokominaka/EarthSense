"""NASA EONET v3 JSON normalizer (Milestone 4).

Rules from EarthSense_SPEC.md Section 4:
- `geometry` is a list of dated positions -> pick the latest by `date`.
- `closed: null` -> status 'open'; otherwise status 'closed'.
- `updated_at` = the later of the latest geometry date and `closed`,
  so closing an event counts as a revision.
- Non-Point geometry (e.g. Polygon) -> compute the centre (average lon/lat)
  and flag `non_point_geometry`.
- Size (`magnitudeValue` + `magnitudeUnit`) may be absent.
- Depth is naturally NULL on wildfires/volcanoes/storms (no flag).
"""

import json
from datetime import datetime, timezone
from typing import Any

from cleaner import clean_record


def _parse_iso_utc(text: str | None) -> datetime | None:
    """Parse an ISO-8601 UTC timestamp such as '2026-12-19T11:11:00Z'."""
    if not text or not isinstance(text, str):
        return None
    cleaned = text.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _collect_lon_lat_pairs(coords: Any) -> list[tuple[float, float]]:
    """Recursively collect all [lon, lat] numeric pairs from GeoJSON coordinates."""
    if not isinstance(coords, list) or not coords:
        return []
    if len(coords) >= 2 and isinstance(coords[0], (int, float)) and isinstance(coords[1], (int, float)):
        return [(float(coords[0]), float(coords[1]))]
    pairs: list[tuple[float, float]] = []
    for item in coords:
        pairs.extend(_collect_lon_lat_pairs(item))
    return pairs


def _extract_lon_lat(geom: dict[str, Any]) -> tuple[float | None, float | None, bool]:
    """Return (longitude, latitude, is_non_point) for one EONET geometry entry."""
    geom_type = str(geom.get("type") or "").strip()
    coords = geom.get("coordinates")

    if geom_type == "Point":
        if isinstance(coords, list) and len(coords) >= 2:
            return coords[0], coords[1], False
        return None, None, False

    # Non-Point (Polygon, MultiPolygon, LineString, MultiPoint): average all points
    pairs = _collect_lon_lat_pairs(coords)
    if not pairs:
        return None, None, True
    avg_lon = sum(p[0] for p in pairs) / len(pairs)
    avg_lat = sum(p[1] for p in pairs) / len(pairs)
    return avg_lon, avg_lat, True


def parse_eonet_json(data: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize and clean a NASA EONET v3 payload into (valid_events, rejected_rows)."""
    events = data.get("events")
    if not isinstance(events, list):
        raise ValueError("Invalid EONET JSON: 'events' must be a list")

    valid_events: list[dict[str, Any]] = []
    rejected_rows: list[dict[str, Any]] = []

    for ev in events:
        raw_str = json.dumps(ev, sort_keys=True)
        geometries = ev.get("geometry") or []

        if not isinstance(geometries, list) or not geometries:
            rejected_rows.append(
                {"source": "eonet", "raw_record": raw_str, "reason": "missing_geometry"}
            )
            continue

        # Pick the geometry entry with the latest valid timestamp
        dated_geoms: list[tuple[datetime, dict[str, Any]]] = []
        for g in geometries:
            dt = _parse_iso_utc(g.get("date"))
            if dt is not None:
                dated_geoms.append((dt, g))

        if not dated_geoms:
            rejected_rows.append(
                {"source": "eonet", "raw_record": raw_str, "reason": "invalid_geometry_date"}
            )
            continue

        dated_geoms.sort(key=lambda pair: pair[0])
        latest_date, latest_geom = dated_geoms[-1]

        lon, lat, is_non_point = _extract_lon_lat(latest_geom)
        extra_flags = ["non_point_geometry"] if is_non_point else []

        closed_dt = _parse_iso_utc(ev.get("closed"))
        status = "closed" if closed_dt is not None else "open"
        updated_at = max(latest_date, closed_dt) if closed_dt is not None else latest_date

        categories = ev.get("categories") or []
        category = (
            categories[0].get("id")
            if isinstance(categories, list) and categories and isinstance(categories[0], dict)
            else "natural_event"
        )

        raw_input = {
            "source": "eonet",
            "event_id": ev.get("id"),
            "category": category or "natural_event",
            "title": ev.get("title"),
            "event_time": latest_date,
            "updated_at": updated_at,
            "longitude": lon,
            "latitude": lat,
            "depth": None,
            "depth_unit": None,
            "size_value": latest_geom.get("magnitudeValue"),
            "size_unit": latest_geom.get("magnitudeUnit"),
            "status": status,
            "extra_flags": extra_flags,
            "raw_record": raw_str,
        }

        cleaned, rejected = clean_record(raw_input)
        if cleaned is not None:
            valid_events.append(cleaned)
        elif rejected is not None:
            rejected_rows.append(rejected)

    return valid_events, rejected_rows
