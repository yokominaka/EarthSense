#!/usr/bin/env python3
"""Generate a realistic local seismic CSV bulletin with deliberate data errors.

Matches EarthSense_SPEC.md Section 4 & Section 6:
Columns:
  bulletin_id, place, date, time, time_zone, latitude, longitude,
  depth, depth_unit, magnitude, magnitude_scale, status

Usage examples:
  python tools/make_bulletin.py --seed 42 --output bulletin.csv
  python tools/make_bulletin.py --seed 7 --rows 15 --output -
"""

import argparse
import csv
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

COLUMNS = [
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
]

# Real cities in our 4 focus regions for realistic clean bulletin rows
REGIONAL_SITES = [
    ("41 km NW of Chitral", 35.85, 71.78),
    ("25 km S of Quetta", 30.18, 66.97),
    ("60 km E of Gwadar", 25.12, 62.32),
    ("30 km N of Gilgit", 35.92, 74.31),
    ("18 km W of Swat", 34.77, 72.36),
    ("15 km NE of Peshawar", 34.01, 71.58),
    ("22 km E of Kabul", 34.53, 69.17),
    ("14 km S of Jalalabad", 34.43, 70.45),
    ("35 km NW of Delhi", 28.61, 77.21),
    ("45 km W of Beijing", 39.90, 116.40),
]


def _fmt_pkt(dt_utc: datetime) -> tuple[str, str]:
    """Format a UTC datetime into dd/mm/yyyy and HH:MM:SS in PKT (UTC+5)."""
    pkt = dt_utc + timedelta(hours=5)
    return pkt.strftime("%d/%m/%Y"), pkt.strftime("%H:%M:%S")


def generate_rows(seed: int, total_rows: int, base_time_utc: datetime | None = None) -> list[dict[str, str]]:
    """Build deterministic bulletin rows covering clean quakes + all Section 6 error types."""
    rng = random.Random(seed)
    now = base_time_utc or datetime.now(timezone.utc)
    prefix = f"PK-{seed:02d}"

    def recent_pkt(minutes_ago: int) -> tuple[str, str]:
        return _fmt_pkt(now - timedelta(minutes=minutes_ago))

    d1, t1 = recent_pkt(15)
    d2, t2 = recent_pkt(30)
    d3, t3 = recent_pkt(45)
    d4, t4 = recent_pkt(60)
    d5, t5 = recent_pkt(75)
    d6, t6 = recent_pkt(90)
    d7, t7 = recent_pkt(105)
    d8, t8 = recent_pkt(120)
    d9, t9 = recent_pkt(135)

    # First 10 rows guarantee every single cleaning rule from Section 6 is exercised
    rows: list[dict[str, str]] = [
        # 1. Clean quake in Pakistan (Chitral)
        {
            "bulletin_id": f"{prefix}-01",
            "place": "41 km NW of Chitral",
            "date": d1,
            "time": t1,
            "time_zone": "PKT",
            "latitude": "35.85",
            "longitude": "71.78",
            "depth": "18",
            "depth_unit": "km",
            "magnitude": "4.5",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 2. Messy place name (extra spaces & lowercase) -> Fix
        {
            "bulletin_id": f"{prefix}-02",
            "place": "  25  km  s of  quetta  ",
            "date": d2,
            "time": t2,
            "time_zone": "PKT",
            "latitude": "30.18",
            "longitude": "66.97",
            "depth": "14",
            "depth_unit": "km",
            "magnitude": "4.7",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 3. Missing depth on a quake -> Flag: missing_depth
        {
            "bulletin_id": f"{prefix}-03",
            "place": "30 km N of Gilgit",
            "date": d3,
            "time": t3,
            "time_zone": "PKT",
            "latitude": "35.92",
            "longitude": "74.31",
            "depth": "",
            "depth_unit": "km",
            "magnitude": "5.1",
            "magnitude_scale": "ML",
            "status": "reviewed",
        },
        # 4. Depth declared in meters -> Fix: 18000 m -> 18 km (no flag)
        {
            "bulletin_id": f"{prefix}-04",
            "place": "18 km W of Swat",
            "date": d4,
            "time": t4,
            "time_zone": "PKT",
            "latitude": "34.77",
            "longitude": "72.36",
            "depth": "18000",
            "depth_unit": "m",
            "magnitude": "4.6",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 5. Missing depth unit, > 6371 -> Fix + Flag: inferred_depth_unit
        {
            "bulletin_id": f"{prefix}-05",
            "place": "22 km E of Kabul",
            "date": d5,
            "time": t5,
            "time_zone": "AFT",
            "latitude": "34.53",
            "longitude": "69.17",
            "depth": "18000",
            "depth_unit": "",
            "magnitude": "4.8",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 6. Missing depth unit, ambiguous (18) -> NULL + Flag: ambiguous_depth_unit
        {
            "bulletin_id": f"{prefix}-06",
            "place": "14 km S of Jalalabad",
            "date": d6,
            "time": t6,
            "time_zone": "AFT",
            "latitude": "34.43",
            "longitude": "70.45",
            "depth": "18",
            "depth_unit": "",
            "magnitude": "4.2",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 7. Missing timezone -> Assume PKT + Flag: assumed_timezone
        {
            "bulletin_id": f"{prefix}-07",
            "place": "15 km NE of Peshawar",
            "date": d7,
            "time": t7,
            "time_zone": "",
            "latitude": "34.01",
            "longitude": "71.58",
            "depth": "22",
            "depth_unit": "km",
            "magnitude": "3.8",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 8. Out-of-range magnitude (15.0) -> Reject
        {
            "bulletin_id": f"{prefix}-08",
            "place": "Invalid Mag Near Lahore",
            "date": d8,
            "time": t8,
            "time_zone": "PKT",
            "latitude": "31.55",
            "longitude": "74.35",
            "depth": "15",
            "depth_unit": "km",
            "magnitude": "15.0",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 9. Out-of-range latitude (95.2) -> Reject
        {
            "bulletin_id": f"{prefix}-09",
            "place": "Invalid Lat Near Delhi",
            "date": d9,
            "time": t9,
            "time_zone": "IST",
            "latitude": "95.2",
            "longitude": "77.21",
            "depth": "12",
            "depth_unit": "km",
            "magnitude": "4.3",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
        # 10. Impossible date (31/02/2026) -> Reject
        {
            "bulletin_id": f"{prefix}-10",
            "place": "Invalid Date Near Quetta",
            "date": "31/02/2026",
            "time": "11:00:00",
            "time_zone": "PKT",
            "latitude": "30.18",
            "longitude": "66.97",
            "depth": "20",
            "depth_unit": "km",
            "magnitude": "4.1",
            "magnitude_scale": "ML",
            "status": "preliminary",
        },
    ]

    # Fill any extra requested rows with clean seeded regional quakes
    for idx in range(len(rows) + 1, total_rows + 1):
        place, base_lat, base_lon = rng.choice(REGIONAL_SITES)
        d_str, t_str = recent_pkt(rng.randint(150, 2880))
        lat = round(base_lat + rng.uniform(-0.15, 0.15), 3)
        lon = round(base_lon + rng.uniform(-0.15, 0.15), 3)
        depth = round(rng.uniform(5.0, 65.0), 1)
        mag = round(rng.uniform(2.5, 5.4), 1)
        rows.append(
            {
                "bulletin_id": f"{prefix}-{idx:02d}",
                "place": place,
                "date": d_str,
                "time": t_str,
                "time_zone": "PKT",
                "latitude": str(lat),
                "longitude": str(lon),
                "depth": str(depth),
                "depth_unit": "km",
                "magnitude": str(mag),
                "magnitude_scale": "ML",
                "status": rng.choice(["preliminary", "reviewed"]),
            }
        )

    return rows[:total_rows]


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a seeded seismic CSV bulletin.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible output")
    parser.add_argument("--rows", type=int, default=12, help="Number of CSV rows to generate")
    parser.add_argument("--output", default="-", help="Output CSV file path, or '-' for stdout")
    args = parser.parse_args()

    rows = generate_rows(seed=args.seed, total_rows=args.rows)

    if args.output == "-":
        writer = csv.DictWriter(sys.stdout, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    else:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"Wrote {len(rows)} rows (seed={args.seed}) to {out_path}")


if __name__ == "__main__":
    main()
