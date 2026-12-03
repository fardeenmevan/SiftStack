"""siftmap_rematch: the pure parts (repair, review flags, apply). No network."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings import siftmap_rematch as rm  # noqa: E402


def row(street, city="", zip_="", notes="Cook County, IL Foreclosure Sale 12-15-2026, Auction URL x", apn=""):
    return {"Notes": notes, "Property Street": street, "Property City": city, "Property State": "IL",
            "Property Zip Code": zip_, "Foreclosure Case Number": "c", "APN": apn}


class RepairTests(unittest.TestCase):
    def test_glued_city_and_zip(self):
        self.assertEqual(rm.repair("2454 N Luna Ave., Chicago", "IL 60639.", ""),
                         ("2454 N Luna Ave", "Chicago", "60639"))

    def test_split_city_is_rejoined_only_after_a_suffix(self):
        self.assertEqual(rm._fix_split_city("5N875 MILLSTONE DR St", "Charles"),
                         ("5N875 MILLSTONE DR", "St Charles"))
        self.assertEqual(rm._fix_split_city("100 Main St", "Chicago"), ("100 Main St", "Chicago"))
        self.assertEqual(rm._fix_split_city("111 Comstock St", "Joliet"), ("111 Comstock St", "Joliet"))

    def test_abbreviated_city_word_moves_the_tail_to_the_city(self):
        self.assertEqual(rm._fix_split_city("1125 N HICKORY TERRACE ROUND Lk", "BEACH"),
                         ("1125 N HICKORY TERRACE", "ROUND Lake BEACH"))
        self.assertEqual(rm._fix_split_city("38260 N RUSSELL AVENUE Bch", "PARK")[1], "Beach PARK")


class ApplyTests(unittest.TestCase):
    def test_review_prefix_round_trip(self):
        reason, notes = rm.split_review("REVIEW ADDRESS (no ZIP code). Will County, IL x")
        self.assertEqual((reason, notes), ("no ZIP code", "Will County, IL x"))
        self.assertEqual(rm.split_review("Will County, IL x"), ("", "Will County, IL x"))

    def test_match_rewrites_with_siftmap_and_clears_the_flag(self):
        r = row("560 BIRD STREET", "Elgin", "", notes="REVIEW ADDRESS (no ZIP code). Kane County, IL x")
        r["_status"] = "match"
        r["_fields"] = {"street": "560 Bird St", "city": "Elgin", "zip": "60123", "apn": "06-11-379-010"}
        clean, flagged = rm.apply([r])
        self.assertEqual((len(clean), len(flagged)), (1, 0))
        self.assertEqual((clean[0]["Property Street"], clean[0]["Property Zip Code"], clean[0]["APN"]),
                         ("560 Bird St", "60123", "06-11-379-010"))
        self.assertFalse(clean[0]["Notes"].startswith("REVIEW"))

    def test_miss_keeps_the_source_address_and_flags_it(self):
        r = row("7846 S EAST END Ave", "CHICAGO", "60649")
        r["_status"], r["_reason"] = "miss", "SiftMap could not confirm this address"
        clean, flagged = rm.apply([r])
        self.assertEqual((len(clean), len(flagged)), (0, 1))
        self.assertEqual(flagged[0]["Property Street"], "7846 S EAST END Ave")
        self.assertTrue(flagged[0]["Notes"].startswith("REVIEW ADDRESS (SiftMap could not confirm"))

    def test_row_with_an_apn_is_left_alone(self):
        r = row("1 A St", "X", "60001", apn="1-2-3")
        clean, flagged = rm.apply([r])
        self.assertEqual((len(clean), len(flagged)), (1, 0))


if __name__ == "__main__":
    unittest.main()
