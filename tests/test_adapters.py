"""Unit tests for NASA EONET adapter, CSV bulletin adapter, and bulletin generator."""

import csv
import io
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "tools"))

from csv_parser import parse_csv_bulletin
from eonet_parser import parse_eonet_json
from make_bulletin import COLUMNS, generate_rows


class TestEonetAdapter(unittest.TestCase):
    def test_point_wildfire_picks_latest_geometry_and_open_status(self) -> None:
        payload = {
            "events": [
                {
                    "id": "EONET_27375",
                    "title": "Wildfire Wild River",
                    "closed": None,
                    "categories": [{"id": "wildfires", "title": "Wildfires"}],
                    "geometry": [
                        {
                            "magnitudeValue": 400.0,
                            "magnitudeUnit": "acres",
                            "date": "2026-12-18T10:00:00Z",
                            "type": "Point",
                            "coordinates": [-93.7, 31.1],
                        },
                        {
                            "magnitudeValue": 2500.0,
                            "magnitudeUnit": "acres",
                            "date": "2026-12-19T11:11:00Z",
                            "type": "Point",
                            "coordinates": [-93.8, 31.2],
                        },
                    ],
                }
            ]
        }
        valid, rejected = parse_eonet_json(payload)
        self.assertEqual(len(rejected), 0)
        self.assertEqual(len(valid), 1)
        ev = valid[0]
        self.assertEqual(ev["source"], "eonet")
        self.assertEqual(ev["category"], "wildfires")
        self.assertEqual(ev["status"], "open")
        self.assertEqual(ev["size_value"], 2500.0)
        self.assertEqual(ev["severity_level"], 4)  # 1000-4999 acres -> level 4
        self.assertIsNone(ev["depth_km"])
        self.assertIsNone(ev["quality_flag"])
        self.assertEqual(ev["updated_at"], datetime(2026, 12, 19, 11, 11, tzinfo=timezone.utc))

    def test_non_point_polygon_uses_centre_and_flags_and_closed_revision(self) -> None:
        payload = {
            "events": [
                {
                    "id": "EONET_POLY_1",
                    "title": "Large Forest Fire",
                    "closed": "2026-12-21T08:00:00Z",
                    "categories": [{"id": "wildfires"}],
                    "geometry": [
                        {
                            "magnitudeValue": 60000.0,
                            "magnitudeUnit": "acres",
                            "date": "2026-12-19T12:00:00Z",
                            "type": "Polygon",
                            "coordinates": [
                                [[70.0, 34.0], [72.0, 34.0], [72.0, 36.0], [70.0, 36.0]]
                            ],
                        }
                    ],
                }
            ]
        }
        valid, rejected = parse_eonet_json(payload)
        self.assertEqual(len(rejected), 0)
        ev = valid[0]
        self.assertAlmostEqual(ev["longitude"], 71.0)
        self.assertAlmostEqual(ev["latitude"], 35.0)
        self.assertEqual(ev["status"], "closed")
        self.assertEqual(ev["quality_flag"], "non_point_geometry")
        self.assertEqual(ev["severity_level"], 8)  # >= 50000 acres -> level 8
        # updated_at must use closed timestamp since it is later than geometry date
        self.assertEqual(ev["updated_at"], datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc))


class TestCsvBulletinAdapter(unittest.TestCase):
    def test_seeded_generator_and_parser_cover_clean_flagged_and_rejected(self) -> None:
        fixed_time = datetime(2026, 11, 6, 12, 0, 0, tzinfo=timezone.utc)
        rows_a = generate_rows(seed=42, total_rows=10, base_time_utc=fixed_time)
        rows_b = generate_rows(seed=42, total_rows=10, base_time_utc=fixed_time)
        self.assertEqual(rows_a, rows_b)  # --seed must be deterministic

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows_a)

        batch_created = "2026-11-06T12:30:00Z"
        valid, rejected = parse_csv_bulletin(buf.getvalue(), batch_created)

        # First 10 rows have 7 valid (clean + fixed + flagged) and 3 rejected
        self.assertEqual(len(valid), 7)
        self.assertEqual(len(rejected), 3)

        by_id = {ev["event_id"]: ev for ev in valid}
        self.assertEqual(by_id["PK-42-01"]["updated_at"], datetime(2026, 11, 6, 12, 30, tzinfo=timezone.utc))
        self.assertEqual(by_id["PK-42-02"]["title"], "25 km S of Quetta")
        self.assertEqual(by_id["PK-42-03"]["quality_flag"], "missing_depth")
        self.assertEqual(by_id["PK-42-04"]["depth_km"], 18.0)
        self.assertIsNone(by_id["PK-42-04"]["quality_flag"])
        self.assertEqual(by_id["PK-42-05"]["depth_km"], 18.0)
        self.assertEqual(by_id["PK-42-05"]["quality_flag"], "inferred_depth_unit")
        self.assertIsNone(by_id["PK-42-06"]["depth_km"])
        self.assertEqual(by_id["PK-42-06"]["quality_flag"], "ambiguous_depth_unit")
        self.assertEqual(by_id["PK-42-07"]["quality_flag"], "assumed_timezone")

        reasons = {r["reason"] for r in rejected}
        self.assertEqual(reasons, {"out_of_range_magnitude", "out_of_range_latitude", "invalid_date"})

    def test_missing_header_column_raises_for_dlq(self) -> None:
        with self.assertRaises(ValueError):
            parse_csv_bulletin("wrong_col_a,wrong_col_b\n1,2\n", "2026-11-06T12:00:00Z")


if __name__ == "__main__":
    unittest.main()
