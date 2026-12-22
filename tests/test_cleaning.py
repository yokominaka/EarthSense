"""Unit tests covering every cleaning rule and severity scale in Section 6."""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from cleaner import clean_place_name, clean_record, compute_severity
from usgs_parser import parse_usgs_geojson


def base_bulletin(**overrides) -> dict:
    """Return a clean sample CSV bulletin record with optional overrides."""
    rec = {
        "source": "csv_bulletin",
        "event_id": "PK-0412",
        "category": "earthquake",
        "title": "Chitral",
        "date_str": "05/11/2026",
        "time_str": "14:32:10",
        "time_zone": "PKT",
        "updated_at": datetime(2026, 11, 5, 10, 0, 0, tzinfo=timezone.utc),
        "latitude": 36.1,
        "longitude": 71.8,
        "depth": 18,
        "depth_unit": "km",
        "size_value": 4.5,
        "size_unit": "ML",
        "status": "preliminary",
        "raw_record": "PK-0412,Chitral,...",
    }
    rec.update(overrides)
    return rec


class TestCleaningRules(unittest.TestCase):
    def test_clean_row_has_no_flag(self) -> None:
        cleaned, rejected = clean_record(base_bulletin())
        self.assertIsNone(rejected)
        self.assertIsNotNone(cleaned)
        self.assertEqual(cleaned["region"], "Pakistan")
        self.assertEqual(cleaned["depth_km"], 18.0)
        self.assertEqual(cleaned["severity_level"], 5)  # M4.5 -> level 5
        self.assertEqual(cleaned["event_time"], datetime(2026, 11, 5, 9, 32, 10, tzinfo=timezone.utc))
        self.assertIsNone(cleaned["quality_flag"])

    def test_missing_depth_on_quake_is_flagged(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(depth="", depth_unit="km"))
        self.assertIsNone(rejected)
        self.assertIsNone(cleaned["depth_km"])
        self.assertEqual(cleaned["quality_flag"], "missing_depth")

    def test_missing_depth_on_wildfire_has_no_flag(self) -> None:
        cleaned, rejected = clean_record(
            base_bulletin(
                source="eonet",
                event_id="EONET_26057",
                category="wildfires",
                title="Wildfire Wild River",
                depth=None,
                depth_unit=None,
                size_value=982.0,
                size_unit="acres",
                status="open",
            )
        )
        self.assertIsNone(rejected)
        self.assertIsNone(cleaned["depth_km"])
        self.assertIsNone(cleaned["quality_flag"])
        self.assertEqual(cleaned["severity_level"], 2)  # <1000 acres -> level 2

    def test_depth_in_meters_is_fixed_without_flag(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(depth=18000, depth_unit="m"))
        self.assertIsNone(rejected)
        self.assertEqual(cleaned["depth_km"], 18.0)
        self.assertIsNone(cleaned["quality_flag"])

    def test_depth_unit_missing_over_6371_is_inferred_and_flagged(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(depth=18000, depth_unit=""))
        self.assertIsNone(rejected)
        self.assertEqual(cleaned["depth_km"], 18.0)
        self.assertEqual(cleaned["quality_flag"], "inferred_depth_unit")

    def test_depth_unit_missing_ambiguous_becomes_null_and_flagged(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(depth=18, depth_unit=""))
        self.assertIsNone(rejected)
        self.assertIsNone(cleaned["depth_km"])
        self.assertEqual(cleaned["quality_flag"], "ambiguous_depth_unit")

    def test_missing_timezone_assumes_pkt_and_flags(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(time_zone=""))
        self.assertIsNone(rejected)
        self.assertEqual(cleaned["event_time"], datetime(2026, 11, 5, 9, 32, 10, tzinfo=timezone.utc))
        self.assertEqual(cleaned["quality_flag"], "assumed_timezone")

    def test_multiple_flags_are_comma_separated(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(time_zone="", depth="", depth_unit="km"))
        self.assertIsNone(rejected)
        self.assertEqual(cleaned["quality_flag"], "assumed_timezone,missing_depth")

    def test_messy_place_name_is_fixed(self) -> None:
        self.assertEqual(clean_place_name("  chitral  "), "Chitral")
        self.assertEqual(clean_place_name("  41   km  nw of  chitral "), "41 km NW of Chitral")
        self.assertEqual(clean_place_name("10 km NNE of Julian, CA"), "10 km NNE of Julian, CA")

    def test_out_of_range_values_are_rejected(self) -> None:
        _, rej_lat = clean_record(base_bulletin(latitude=95.2))
        self.assertEqual(rej_lat["reason"], "out_of_range_latitude")

        _, rej_lon = clean_record(base_bulletin(longitude=-181.0))
        self.assertEqual(rej_lon["reason"], "out_of_range_longitude")

        _, rej_depth = clean_record(base_bulletin(depth=900, depth_unit="km"))
        self.assertEqual(rej_depth["reason"], "out_of_range_depth")

        _, rej_mag = clean_record(base_bulletin(size_value=15.0))
        self.assertEqual(rej_mag["reason"], "out_of_range_magnitude")

    def test_negative_shallow_depth_up_to_minus_10_is_allowed(self) -> None:
        cleaned, rejected = clean_record(base_bulletin(depth=-2.5, depth_unit="km"))
        self.assertIsNone(rejected)
        self.assertEqual(cleaned["depth_km"], -2.5)

    def test_impossible_or_empty_date_is_rejected(self) -> None:
        _, rej_bad = clean_record(base_bulletin(date_str="31/02/2026"))
        self.assertEqual(rej_bad["reason"], "invalid_date")

        _, rej_empty = clean_record(base_bulletin(date_str=""))
        self.assertEqual(rej_empty["reason"], "missing_date")

    def test_severity_levels_quakes_and_wildfires(self) -> None:
        quake_cases = [
            (1.2, 1),
            (2.5, 2),
            (3.9, 3),
            (4.0, 4),
            (4.7, 5),
            (5.1, 6),
            (5.8, 7),
            (6.5, 8),
            (7.4, 9),
            (None, None),
        ]
        for mag, expected in quake_cases:
            self.assertEqual(compute_severity("earthquake", mag, "ml"), expected)

        self.assertEqual(compute_severity("wildfires", 500, "acres"), 2)
        self.assertEqual(compute_severity("wildfires", 2500, "acres"), 4)
        self.assertEqual(compute_severity("wildfires", 15000, "acres"), 6)
        self.assertEqual(compute_severity("wildfires", 75000, "acres"), 8)
        self.assertIsNone(compute_severity("wildfires", 500, "hectares"))
        self.assertIsNone(compute_severity("volcanoes", 10, "km"))

    def test_usgs_parser_splits_valid_and_rejected_rows(self) -> None:
        sample = {
            "type": "FeatureCollection",
            "features": [
                {
                    "id": "good1",
                    "properties": {
                        "mag": 5.8,
                        "magType": "ml",
                        "place": " 41 km nw of chitral ",
                        "time": 1793906961870,
                        "updated": 1793907059918,
                        "status": "automatic",
                        "type": "earthquake",
                    },
                    "geometry": {"type": "Point", "coordinates": [71.78, 35.85, 18.0]},
                },
                {
                    "id": "bad1",
                    "properties": {
                        "mag": 15.0,
                        "magType": "ml",
                        "place": "Impossible Quake",
                        "time": 1793906961870,
                        "updated": 1793907059918,
                        "status": "automatic",
                        "type": "earthquake",
                    },
                    "geometry": {"type": "Point", "coordinates": [71.78, 35.85, 18.0]},
                },
            ],
        }
        valid, rejected = parse_usgs_geojson(sample)
        self.assertEqual(len(valid), 1)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(valid[0]["region"], "Pakistan")
        self.assertEqual(valid[0]["severity_level"], 7)
        self.assertEqual(valid[0]["title"], "41 km NW of Chitral")
        self.assertEqual(rejected[0]["reason"], "out_of_range_magnitude")


if __name__ == "__main__":
    unittest.main()
