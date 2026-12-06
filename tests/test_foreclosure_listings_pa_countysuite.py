"""PA CountySuite + Civilview: offline tests on synthetic pages (the repo is public)."""

import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings.firms import civilview, countysuite  # noqa: E402
from foreclosure_listings.models import ParseContext, RawDoc  # noqa: E402
from foreclosure_listings.registry import load_adapter, load_state_pack  # noqa: E402
from foreclosure_listings.states.pa import specs_civilview, specs_countysuite  # noqa: E402
from foreclosure_listings.states.pa.sources import butler_sheriff, erie_sheriff, lehigh_civilview  # noqa: E402

CTX = ParseContext("PA", "2026-12-06", datetime.date(2026, 12, 13))

TS_HEAD = ("<tr><th>Case No.</th><th>Case Participants</th><th>Attorney</th><th>Property Address</th>"
           "<th>Judgment</th><th>Status</th><th><div class='sr-only'>view handbill</div></th></tr>")


def ts_row(case="ED-1-2026<br/>(2026-1)", addr="12 TEST LANE<br/>MARS, PA 16046<br/>ADAMS TOWNSHIP<br/>UPI#: 010-A1-0000",
           status="Active", bid="$100,000.00"):
    return (f"<tr><td>{case}</td><td>EXAMPLE BANK<br/> vs. <br/>DOE, JANE</td><td>FIRM LLP</td>"
            f"<td>{addr}</td><td>{bid}</td><td>{status}</td>"
            f"<td><a href='/Sheriff.SaleListing/PropertySales/Poster/1'>x</a></td></tr>")


def ts_table(rows):
    return f"<table class='ts-table'><thead>{TS_HEAD}</thead><tbody>{''.join(rows)}</tbody></table>"


EMPTY = ("<table><thead>" + TS_HEAD + "</thead><tbody><tr><td colspan='99'>"
         "<div class='emptymessage'>No listings were found</div></td></tr></tbody></table>")


def sale_doc(html, date="2027-01-15", key="butler_sheriff"):
    d = RawDoc(key, "html", "https://x.test/Sheriff.SaleListing/PropertySales/SaleListingDetails",
               html.encode(), sha256="s")
    d.request.update({"role": "sale", "result_page": 1, "sale_id": "9", "sale_date": date})
    return d


def parse_ts(*pairs):
    return butler_sheriff.parse([sale_doc(h, d) for h, d in pairs], CTX)


class CountySuiteParseTests(unittest.TestCase):
    def test_active_row_reads_street_city_zip_parcel_case_and_date(self):
        o = parse_ts((ts_table([ts_row()]), "2027-01-15"))
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        (li,) = o.listings
        self.assertEqual((li.street, li.city, li.state, li.zip), ("12 TEST LANE", "MARS", "PA", "16046"))
        self.assertEqual(li.county, "Butler")
        self.assertEqual(li.sale_date, datetime.date(2027, 1, 15))
        self.assertEqual(li.case_number, "ED-1-2026 (2026-1)")
        self.assertEqual(li.raw["parcel_id"], "010-A1-0000")
        self.assertEqual(li.raw["municipality"], "ADAMS TOWNSHIP")
        self.assertTrue(li.listing_url.endswith("/Sheriff.SaleListing/PropertySales/Poster/1"))

    def test_empty_list_is_a_read_page_not_a_failure(self):
        o = parse_ts((EMPTY, "2027-03-19"))
        self.assertEqual((o.rows_seen, o.shape_errors), (0, []))

    def test_cancelled_is_filtered_with_its_reason_not_rejected(self):
        o = parse_ts((ts_table([ts_row(status="Cancelled<br/>(11/4/2026)")]), "2027-01-15"))
        self.assertEqual((len(o.listings), len(o.rejects), len(o.filtered)), (0, 0, 1))
        self.assertIn("cancelled", o.filtered[0].filter_reason)
        self.assertTrue(o.balanced)

    def test_previously_postponed_marker_is_still_live(self):
        o = parse_ts((ts_table([ts_row(status="Active (P)")]), "2027-01-15"))
        self.assertEqual(len(o.listings), 1)

    def test_postponed_is_filtered_when_the_new_date_was_fetched(self):
        a = ts_table([ts_row(status="Postponed<br/>(2/12/2027)")])
        b = ts_table([ts_row(status="Active (P)")])
        o = parse_ts((a, "2027-01-15"), (b, "2027-02-12"))
        self.assertEqual([x.sale_date for x in o.listings], [datetime.date(2027, 2, 12)])
        self.assertEqual(len(o.filtered), 1)
        self.assertIn("listed on that sale date", o.filtered[0].filter_reason)

    def test_postponed_to_a_date_not_fetched_ships_at_the_new_date(self):
        o = parse_ts((ts_table([ts_row(status="Postponed<br/>(3/19/2027)")]), "2027-01-15"))
        (li,) = o.listings
        self.assertEqual(li.sale_date, datetime.date(2027, 3, 19))
        self.assertTrue(li.warnings)

    def test_stayed_is_filtered(self):
        o = parse_ts((ts_table([ts_row(status="Stayed<br/>(11/17/2026)")]), "2027-01-15"))
        self.assertEqual(len(o.filtered), 1)

    def test_unknown_status_is_a_reject(self):
        o = parse_ts((ts_table([ts_row(status="Frobnicated")]), "2027-01-15"))
        self.assertEqual((len(o.listings), len(o.rejects)), (0, 1))

    def test_live_row_wins_over_a_dead_duplicate_on_the_same_date(self):
        rows = [ts_row(status="Cancelled<br/>(11/4/2026)"), ts_row(status="Active")]
        o = parse_ts((ts_table(rows), "2027-01-15"))
        self.assertEqual(len(o.listings), 1)
        self.assertEqual(len(o.rejects), 1)
        self.assertEqual(o.rejects[0].reason_code, "DUP_WITHIN_SOURCE")

    def test_aka_street_and_unit(self):
        o = parse_ts((ts_table([ts_row(addr="200 3RD STREET A/K/A 200 THIRD STREET<br/>READING, PA 19604")]),
                      "2027-01-15"))
        (li,) = o.listings
        self.assertEqual(li.street, "200 3RD STREET")
        self.assertEqual(li.raw["aka"], "200 THIRD STREET")

    def test_other_state_is_rejected(self):
        o = parse_ts((ts_table([ts_row(addr="1 MAIN ST<br/>BUFFALO, NY 14201")]), "2027-01-15"))
        self.assertEqual(o.rejects[0].reason_code, "WRONG_STATE")

    def test_inserted_column_fails_the_source_loudly(self):
        html = ts_table([ts_row()]).replace("<th>Judgment</th>", "<th>Bid</th><th>Judgment</th>")
        o = parse_ts((html, "2027-01-15"))
        self.assertTrue(o.shape_errors)

    def test_table_gone_is_a_shape_error(self):
        o = parse_ts(("<html>Runtime Error</html>", "2027-01-15"))
        self.assertTrue(o.shape_errors)

    def test_no_sale_list_fetched_is_a_shape_error(self):
        d = RawDoc("butler_sheriff", "html", "x", b"<html/>", sha256="s")
        d.request["role"] = "index"
        self.assertTrue(butler_sheriff.parse([d], CTX).shape_errors)


class BlairTests(unittest.TestCase):
    def test_blair_is_bound_to_its_county_and_parses(self):
        from foreclosure_listings.states.pa.sources import blair_sheriff
        d = sale_doc(ts_table([ts_row(addr="3 SAMPLE AVE<br/>ALTOONA, PA 16601<br/>ALTOONA CITY")]),
                     "2027-01-15", key="blair_sheriff")
        o = blair_sheriff.parse([d], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual((o.listings[0].county, o.listings[0].city), ("Blair", "ALTOONA"))
        self.assertTrue(blair_sheriff.SPEC.enabled)


class HelperTests(unittest.TestCase):
    def test_sale_options_reads_dates_and_selection(self):
        html = ("<select id='SaleId'><option value='1'>Friday, January 15, 2027</option>"
                "<option value='2' selected>Friday, March 19, 2027</option></select>")
        self.assertEqual(countysuite.sale_options(html),
                         [("1", datetime.date(2027, 1, 15), False), ("2", datetime.date(2027, 3, 19), True)])

    def test_erie_sale_code_is_not_a_parcel(self):
        self.assertEqual(countysuite.clean_parcel("19 NOVEMBER #12"), "")
        self.assertEqual(countysuite.clean_parcel("09531769027270"), "09531769027270")

    def test_two_parcels_keep_the_first(self):
        self.assertEqual(countysuite.clean_parcel("05-06-114  05-06-114B"), "05-06-114")

    def test_status_vocabulary(self):
        self.assertEqual(countysuite.parse_status("Cancelled\n( 12/2/2026 )"), ("cancelled", "12/2/2026"))
        self.assertEqual(countysuite.parse_status("Active (P)"), ("active", "P"))

    def test_webforms_skin_reads_the_six_column_table(self):
        head = "".join(f"<th>{h}</th>" for h in
                        ["Case No.", "Case Participants", "Attorney", "Property Address", "Judgment", "Status"])
        row = ("<tr><td>2026-1</td><td>BANK<br/>vs.<br/>DOE, J</td><td>FIRM</td>"
               "<td>5 SAMPLE ST<br/>ERIE, PA 16501<br/>Erie City<br/>UPI#: 19 JANUARY #12</td>"
               "<td>$5.00</td><td>Active</td></tr>")
        d = RawDoc("erie_sheriff", "html", "https://x.test/", f"<table><tr>{head}</tr>{row}</table>".encode(),
                   sha256="s")
        d.request.update({"role": "sale", "result_page": 1, "sale_date": "2027-01-22"})
        o = erie_sheriff.parse([d], CTX)
        self.assertEqual(o.shape_errors, [])
        (li,) = o.listings
        self.assertEqual((li.street, li.city, li.zip, li.county), ("5 SAMPLE ST", "ERIE", "16501", "Erie"))
        self.assertNotIn("parcel_id", li.raw)


LV_HEAD = ["", "Sheriff #", "Sales Date", "Plaintiff", "Defendant", "Address", "Attorney Name",
           "Parcel #", "Court Case #"]


def lv_page(rows):
    head = "".join(f"<th>{h}</th>" for h in LV_HEAD)
    body = "".join(
        "<tr><td><a href='/Sales/SaleDetails?PropertyId=1'>View Details</a></td>"
        + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table class='table table-striped'><tr>{head}</tr>{body}</table>"


def lv_row(addr="1 SAMPLE ST ALLENTOWN PA 18102", date="1/22/2027", parcel="123456789012 1"):
    return ["2500001", date, "EXAMPLE BANK", "DOE, JANE", addr, "FIRM", parcel, "2024-C-0001"]


class CivilviewTests(unittest.TestCase):
    def parse(self, rows):
        d = RawDoc("lehigh_civilview", "html", "https://salesweb.civilview.com/Sales/SalesSearch?countyId=51",
                   lv_page(rows).encode(), sha256="s")
        d.request["result_page"] = 1
        return lehigh_civilview.parse([d], CTX)

    def test_row_reads_city_parcel_and_court_case(self):
        o = self.parse([lv_row()])
        self.assertEqual(o.shape_errors, [])
        (li,) = o.listings
        self.assertEqual((li.street, li.city, li.state, li.zip, li.county),
                         ("1 SAMPLE ST", "ALLENTOWN", "PA", "18102", "Lehigh"))
        self.assertEqual(li.raw["parcel_id"], "123456789012-1")
        self.assertEqual(li.case_number, "2024-C-0001")
        self.assertEqual(li.sale_date, datetime.date(2027, 1, 22))

    def test_city_made_of_suffix_words_is_not_cut_at_the_suffix(self):
        o = self.parse([lv_row(addr="5 EXAMPLE RD CENTER VALLEY PA 18034")])
        (li,) = o.listings
        self.assertEqual((li.street, li.city), ("5 EXAMPLE RD", "CENTER VALLEY"))

    def test_unit_before_the_city_goes_to_the_unit(self):
        o = self.parse([lv_row(addr="9 SAMPLE RD UNIT 11 ALLENTOWN PA 18103")])
        (li,) = o.listings
        self.assertEqual((li.street, li.unit, li.city), ("9 SAMPLE RD", "11", "ALLENTOWN"))

    def test_unknown_city_is_guessed_and_flagged(self):
        o = self.parse([lv_row(addr="9 SAMPLE RD NOWHEREVILLE PA 18103")])
        (li,) = o.listings
        self.assertEqual(li.city, "NOWHEREVILLE")
        self.assertTrue(li.warnings)

    def test_changed_header_fails_the_source(self):
        html = lv_page([lv_row()]).replace("<th>Defendant</th>", "<th>Owner</th>")
        d = RawDoc("lehigh_civilview", "html", "x", html.encode(), sha256="s")
        d.request["result_page"] = 1
        self.assertTrue(lehigh_civilview.parse([d], CTX).shape_errors)

    def test_parcel_normalizer(self):
        self.assertEqual(civilview.normalize_parcel("549667862274 1"), "549667862274-1")
        self.assertEqual(civilview.normalize_parcel("549667862274-1"), "549667862274-1")


class PackWiringTests(unittest.TestCase):
    def test_every_spec_has_an_adapter_and_keys_are_unique(self):
        mine = [s for s in load_state_pack("PA")
                if s.key in {x.key for x in specs_countysuite.SPECS + specs_civilview.SPECS}]
        self.assertEqual(len(mine), 16)
        self.assertEqual(len({s.key for s in mine}), 16)
        for s in mine:
            load_adapter(s)

    def test_disabled_sources_say_why(self):
        mine = {x.key for x in specs_countysuite.SPECS}
        off = [s for s in load_state_pack("PA") if not s.enabled and s.key in mine]
        self.assertEqual({s.key for s in off}, {"crawford_sheriff", "huntingdon_sheriff", "snyder_sheriff"})
        self.assertTrue(all(s.blocked_reason for s in off))

    def test_lehigh_city_list_is_upper_case_and_nonempty(self):
        self.assertIn("CENTER VALLEY", specs_civilview.LEHIGH_CITIES)


if __name__ == "__main__":
    unittest.main()
