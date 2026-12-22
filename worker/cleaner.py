"""Data cleaning and derived-field rules for EarthSense (Milestone 3).

Follows the exact fixed cleaning order in EarthSense_SPEC.md Section 6:
1. Parse and normalize (clean place names, parse dd/mm/yyyy + time to UTC,
   assume PKT + flag if bulletin timezone is missing).
2. Convert units (m -> km; missing unit > 6371 -> infer m + flag;
   missing unit ambiguous -> NULL + flag) BEFORE range checks.
3. Validate ranges (lat -90..90, lon -180..180, depth -10..800 km,
   quake magnitude -2..10); reject impossible rows.
4. Flag missing values (missing_depth on quakes only; NULL depth on
   wildfires/other events is normal with no flag).
5. Derive fields: region (country polygons) and severity_level (1-9).

Rule: Fix only when certain, Flag when partly useful, Reject when impossible.
Never guess silently. Multiple flags on one row are comma-separated.
"""

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from regions import classify_region

# Earth's mean radius in km: any depth number larger than this cannot be km
EARTH_RADIUS_KM = 6371.0

COMPASS_WORDS = {
    "N", "S", "E", "W",
    "NE", "NW", "SE", "SW",
    "NNE", "NNW", "SSE", "SSW",
    "ENE", "ESE", "WNW", "WSW",
}
LOWER_CONNECTORS = {"of", "in", "near", "the", "and", "to", "km"}

TIMEZONE_OFFSETS: dict[str, timedelta] = {
    "UTC": timedelta(hours=0),
    "GMT": timedelta(hours=0),
    "Z": timedelta(hours=0),
    "PKT": timedelta(hours=5),
    "IST": timedelta(hours=5, minutes=30),
    "AFT": timedelta(hours=4, minutes=30),
    "CST": timedelta(hours=8),
}


def clean_place_name(raw_name: str | None) -> str:
    """Trim whitespace, collapse extra spaces, and neatly title-case place names."""
    if raw_name is None:
        return "Unknown Location"

    cleaned = " ".join(str(raw_name).strip().split())
    if not cleaned:
        return "Unknown Location"

    words = cleaned.split(" ")
    formatted: list[str] = []
    for idx, word in enumerate(words):
        # Separate trailing punctuation (like comma in "Chitral," or "CA")
        match = re.match(r"^([^.,;:]+)([.,;:]*)$", word)
        if not match:
            formatted.append(word)
            continue
        core, punct = match.group(1), match.group(2)
        upper_core = core.upper()
        lower_core = core.lower()

        if upper_core in COMPASS_WORDS:
            out = upper_core
        elif lower_core in LOWER_CONNECTORS and idx > 0:
            out = lower_core
        elif lower_core == "km":
            out = "km"
        elif len(core) == 2 and core.isupper():
            # Preserve 2-letter uppercase codes such as CA, AK, NV
            out = core
        else:
            out = core[0].upper() + core[1:].lower() if core else core

        formatted.append(out + punct)

    return " ".join(formatted)


def _parse_tz_offset(tz_str: str) -> timezone | None:
    """Parse timezone names (PKT, UTC, IST...) or numeric offsets (+05:00, -0400)."""
    token = tz_str.strip().upper()
    if token in TIMEZONE_OFFSETS:
        return timezone(TIMEZONE_OFFSETS[token])

    match = re.match(r"^([+-])(\d{2}):?(\d{2})$", token)
    if match:
        sign = 1 if match.group(1) == "+" else -1
        hours = int(match.group(2))
        minutes = int(match.group(3))
        if hours <= 14 and minutes < 60:
            return timezone(timedelta(hours=sign * hours, minutes=sign * minutes))

    return None


def parse_bulletin_datetime(
    date_str: str | None,
    time_str: str | None,
    tz_str: str | None,
) -> tuple[datetime | None, str | None, str | None]:
    """Parse bulletin dd/mm/yyyy + time + timezone into UTC.

    Returns (utc_datetime, quality_flag, reject_reason).
    Missing timezone assumes PKT (UTC+5) and sets flag 'assumed_timezone'.
    """
    date_text = (date_str or "").strip()
    if not date_text:
        return None, None, "missing_date"

    try:
        parsed_date = datetime.strptime(date_text, "%d/%m/%Y").date()
    except ValueError:
        return None, None, "invalid_date"

    time_text = (time_str or "").strip()
    if not time_text:
        return None, None, "missing_time"

    parsed_time = None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed_time = datetime.strptime(time_text, fmt).time()
            break
        except ValueError:
            continue
    if parsed_time is None:
        return None, None, "invalid_time"

    tz_text = (tz_str or "").strip()
    flag = None
    if not tz_text:
        tzinfo = timezone(TIMEZONE_OFFSETS["PKT"])
        flag = "assumed_timezone"
    else:
        tzinfo = _parse_tz_offset(tz_text)
        if tzinfo is None:
            return None, None, f"invalid_timezone:{tz_text}"

    local_dt = datetime.combine(parsed_date, parsed_time, tzinfo=tzinfo)
    return local_dt.astimezone(timezone.utc), flag, None


def _to_finite_float(value: Any) -> float | None:
    """Convert value to a finite float, returning None if invalid or NaN/Inf."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def clean_depth(
    raw_depth: Any,
    raw_unit: str | None,
    category: str,
) -> tuple[float | None, list[str], str | None]:
    """Convert depth units and validate depth range (-10..800 km).

    Returns (depth_km, flags, reject_reason).
    """
    is_missing = raw_depth is None or (isinstance(raw_depth, str) and not raw_depth.strip())
    if is_missing:
        if category == "earthquake":
            return None, ["missing_depth"], None
        # Wildfires, volcanoes, and storms naturally have no depth (no flag)
        return None, [], None

    val = _to_finite_float(raw_depth)
    if val is None:
        return None, [], "invalid_depth"

    unit = (raw_unit or "").strip().lower()
    flags: list[str] = []

    if unit in ("km", "kilometer", "kilometers", "kilometre", "kilometres"):
        depth_km: float | None = val
    elif unit in ("m", "meter", "meters", "metre", "metres"):
        # Unit is explicitly declared -> certain conversion, no flag
        depth_km = val / 1000.0
    elif unit == "":
        if val > EARTH_RADIUS_KM:
            # Greater than Earth's radius in km -> must be metres
            depth_km = val / 1000.0
            flags.append("inferred_depth_unit")
        else:
            # Ambiguous (e.g. 18 could be 18 km or 18 m) -> keep row, NULL depth + flag
            return None, ["ambiguous_depth_unit"], None
    else:
        return None, [], f"unknown_depth_unit:{unit}"

    if not (-10.0 <= depth_km <= 800.0):
        return None, [], "out_of_range_depth"

    return depth_km, flags, None


def compute_severity(
    category: str,
    size_value: float | None,
    size_unit: str | None,
) -> int | None:
    """Compute the 1-9 traffic-light severity level (or None = 'not rated')."""
    if size_value is None:
        return None

    if category == "earthquake":
        if size_value < 2.0:
            return 1
        if size_value < 3.0:
            return 2
        if size_value < 4.0:
            return 3
        if size_value < 4.5:
            return 4
        if size_value < 5.0:
            return 5
        if size_value < 5.5:
            return 6
        if size_value < 6.0:
            return 7
        if size_value < 7.0:
            return 8
        return 9

    unit = (size_unit or "").strip().lower()
    if category == "wildfires" and unit in ("acre", "acres"):
        if size_value < 1000.0:
            return 2
        if size_value < 5000.0:
            return 4
        if size_value < 50000.0:
            return 6
        return 8

    return None


def clean_record(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Run the full 5-step cleaning pipeline on one normalized event record.

    Returns:
      - (cleaned_event_dict, None) if valid (even if flagged)
      - (None, rejection_dict) if impossible and must go to `rejected_rows`
    """
    source = str(raw.get("source") or "").strip()
    raw_record = str(raw.get("raw_record") or "")
    flags: list[str] = list(raw.get("extra_flags") or [])

    def reject(reason: str) -> tuple[None, dict[str, Any]]:
        return None, {
            "source": source,
            "raw_record": raw_record,
            "reason": reason,
        }

    # --- Step 1: Parse and normalize ---
    event_id = str(raw.get("event_id") or "").strip()
    if not event_id:
        return reject("missing_event_id")

    category = (str(raw.get("category") or "earthquake")).strip().lower()
    title = clean_place_name(raw.get("title"))
    status = (str(raw.get("status") or "automatic")).strip().lower()

    event_time = raw.get("event_time")
    if event_time is None and ("date_str" in raw or "time_str" in raw):
        event_time, tz_flag, dt_error = parse_bulletin_datetime(
            raw.get("date_str"),
            raw.get("time_str"),
            raw.get("time_zone"),
        )
        if dt_error:
            return reject(dt_error)
        if tz_flag:
            flags.append(tz_flag)

    if not isinstance(event_time, datetime):
        return reject("missing_or_invalid_event_time")

    if event_time.tzinfo is None:
        event_time = event_time.replace(tzinfo=timezone.utc)
    else:
        event_time = event_time.astimezone(timezone.utc)

    updated_at = raw.get("updated_at")
    if isinstance(updated_at, datetime):
        updated_at = (
            updated_at.replace(tzinfo=timezone.utc)
            if updated_at.tzinfo is None
            else updated_at.astimezone(timezone.utc)
        )
    else:
        updated_at = event_time

    # --- Step 2: Convert units (depth) BEFORE range checks ---
    depth_km, depth_flags, depth_error = clean_depth(
        raw.get("depth"),
        raw.get("depth_unit"),
        category,
    )
    if depth_error:
        return reject(depth_error)
    flags.extend(depth_flags)

    # --- Step 3: Validate ranges (latitude, longitude, magnitude) ---
    raw_lat = raw.get("latitude")
    if raw_lat is None or (isinstance(raw_lat, str) and not raw_lat.strip()):
        return reject("missing_latitude")
    lat = _to_finite_float(raw_lat)
    if lat is None:
        return reject("invalid_latitude")
    if not (-90.0 <= lat <= 90.0):
        return reject("out_of_range_latitude")

    raw_lon = raw.get("longitude")
    if raw_lon is None or (isinstance(raw_lon, str) and not raw_lon.strip()):
        return reject("missing_longitude")
    lon = _to_finite_float(raw_lon)
    if lon is None:
        return reject("invalid_longitude")
    if not (-180.0 <= lon <= 180.0):
        return reject("out_of_range_longitude")

    raw_size = raw.get("size_value")
    size_value: float | None = None
    if raw_size is not None and not (isinstance(raw_size, str) and not raw_size.strip()):
        size_value = _to_finite_float(raw_size)
        if size_value is None:
            return reject("invalid_size_value")
        if category == "earthquake" and not (-2.0 <= size_value <= 10.0):
            return reject("out_of_range_magnitude")

    raw_size_unit = raw.get("size_unit")
    size_unit = str(raw_size_unit).strip() if raw_size_unit is not None and str(raw_size_unit).strip() else None

    # --- Step 4: Combine quality flags (deduplicated, comma-separated) ---
    unique_flags = list(dict.fromkeys(flags))
    quality_flag = ",".join(unique_flags) if unique_flags else None

    # --- Step 5: Derive region and severity_level ---
    region = classify_region(lat, lon)
    severity_level = compute_severity(category, size_value, size_unit)

    return (
        {
            "source": source,
            "event_id": event_id,
            "category": category,
            "region": region,
            "title": title,
            "event_time": event_time,
            "updated_at": updated_at,
            "longitude": lon,
            "latitude": lat,
            "depth_km": depth_km,
            "size_value": size_value,
            "size_unit": size_unit,
            "severity_level": severity_level,
            "status": status,
            "quality_flag": quality_flag,
        },
        None,
    )
