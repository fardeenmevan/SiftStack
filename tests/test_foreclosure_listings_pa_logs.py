"""Pennsylvania LOGS Legal: offline tests on synthetic rows (the repo is public)."""

import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings.firms import logs_legal_pa as pa  # noqa: E402
from foreclosure_listings.registry import load_state_pack  # noqa: E402
from foreclosure_listings.states.pa.counties import INDEX  # noqa: E402

SPEC = next(s for s in load_state_pack("PA") if s.key == "logs_legal")
IMPL = pa.LogsLegalUpcomingPA(SPEC, INDEX)
# 2026-12-15 00:00 UTC in epoch ms; 09:00 as ms since midnight.
DAY = 1797292800000


def row(**kw):
    base = {"COUNTY_NAME": "Allegheny", "SALE_DATE": DAY, "FULL_ADDRESS": "12 Elm Street, Pittsburgh, Pennsylvania 15201",
            "BID_AMOUNT": None, "MOST_RECENT_SALE_TIME": 32400000, "MOST_RECENT_SALE_RESULTS": None,
            "Foreclosure Status": "", "STATUS_NAME": "ACTIVE"}
    base.update(kw)
    return base


class PaLogsTests(unittest.TestCase):
    def test_active_row_reads_with_spelled_out_state(self):
        l, code, _ = IMPL._to_listing(row(), "s", 0)
        self.assertEqual((l.street, l.city, l.state, l.zip, l.county),
                         ("12 Elm Street", "Pittsburgh", "PA", "15201", "Allegheny"))
        self.assertEqual(l.sale_date, datetime.date(2026, 12, 15))
        self.assertEqual(l.sale_time, "9:00 AM")
        self.assertEqual(l.filter_reason, "")

    def test_on_hold_is_filtered_not_shipped(self):
        l, _, _ = IMPL._to_listing(row(STATUS_NAME="ON HOLD", **{"Foreclosure Status": "On Hold"}), "s", 0)
        self.assertTrue(l.filter_reason)

    def test_hold_flag_alone_filters_when_status_is_blank(self):
        l, _, _ = IMPL._to_listing(row(STATUS_NAME="", **{"Foreclosure Status": "On Hold"}), "s", 0)
        self.assertTrue(l.filter_reason)

    def test_previous_attempt_result_never_filters(self):
        # MOST_RECENT_SALE_RESULTS describes the PREVIOUS attempt ("Sale Invalid", "Postponed").
        for res in ("Sale Invalid", "Postponed"):
            l, _, _ = IMPL._to_listing(row(MOST_RECENT_SALE_RESULTS=res, STATUS_NAME="DELAYED"), "s", 0)
            self.assertEqual(l.filter_reason, "", res)
        self.assertTrue(any("DELAYED" in w for w in l.warnings))

    def test_wrong_state_rejected(self):
        l, code, _ = IMPL._to_listing(row(FULL_ADDRESS="1 Main St, Newark, NJ 07101"), "s", 0)
        self.assertIsNone(l)
        self.assertEqual(code, "WRONG_STATE")

    def test_columns_are_the_probed_set_and_exclude_refused_ones(self):
        for gone in ("SALES_DATE", "BID_AMNT", "CASE_COURT_NUMB", "CASE_COURT_NUMBER", "CASE_FILE_NUMB",
                     "SALE_TIME", "CASE_TYPE_NAME", "ORIGINAL_SALE_DATE", "OPT_FIELD_10"):
            self.assertNotIn(gone, pa.PENNSYLVANIA_COLUMNS)

    def test_county_index_knows_the_pa_counties_in_the_report(self):
        for c in ("Allegheny", "Philadelphia", "Pike", "Somerset"):
            self.assertTrue(INDEX.is_county(c))


if __name__ == "__main__":
    unittest.main()
