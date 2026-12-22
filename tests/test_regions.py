"""Unit tests for coarse country polygon region classification."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))

from regions import classify_region


class TestRegions(unittest.TestCase):
    def test_required_spec_cities(self) -> None:
        # Exact cities required by EarthSense_SPEC.md Section 6
        self.assertEqual(classify_region(31.55, 74.35), "Pakistan")      # Lahore
        self.assertEqual(classify_region(34.01, 71.58), "Pakistan")      # Peshawar
        self.assertEqual(classify_region(35.85, 71.78), "Pakistan")      # Chitral
        self.assertEqual(classify_region(34.53, 69.17), "Afghanistan")   # Kabul
        self.assertEqual(classify_region(34.43, 70.45), "Afghanistan")   # Jalalabad
        self.assertEqual(classify_region(28.61, 77.21), "India")         # Delhi
        self.assertEqual(classify_region(39.90, 116.40), "China")        # Beijing
        self.assertEqual(classify_region(35.68, 139.69), "World")        # Tokyo

    def test_additional_cities(self) -> None:
        self.assertEqual(classify_region(30.18, 66.97), "Pakistan")      # Quetta
        self.assertEqual(classify_region(25.12, 62.32), "Pakistan")      # Gwadar
        self.assertEqual(classify_region(24.86, 67.01), "Pakistan")      # Karachi
        self.assertEqual(classify_region(35.92, 74.31), "Pakistan")      # Gilgit
        self.assertEqual(classify_region(19.08, 72.88), "India")         # Mumbai
        self.assertEqual(classify_region(31.23, 121.47), "China")        # Shanghai
        self.assertEqual(classify_region(60.42, -151.77), "World")       # Alaska


if __name__ == "__main__":
    unittest.main()
