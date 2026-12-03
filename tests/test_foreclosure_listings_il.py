"""Illinois pack: offline tests on synthetic pages (the repo is public, so no real notices)."""

import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings.models import ParseContext, RawDoc  # noqa: E402
from foreclosure_listings.registry import load_state_pack  # noqa: E402
from foreclosure_listings.states.il import addr  # noqa: E402
from foreclosure_listings.states.il.sources import (  # noqa: E402
    adams_sheriff, carroll_sheriff, cook_sheriff, dekalb_sheriff, dupage_sheriff, ijsc, kane_sheriff,
    ogle_sheriff, peoria_sheriff, tjsc)

CTX = ParseContext("IL", "2026-12-03", datetime.date(2026, 12, 10))


def doc(html, key="x"):
    d = RawDoc(key, "html", "http://x", html.encode(), sha256="s")
    d.request["result_page"] = 1
    return d


TJSC_HEAD = ("Sale Date Sale Time File Number Case Number Firm Name Address City County "
             "Zip Code Opening Bid Required % Down Sale Amount Continuance Sold To").split(" ")


def tjsc_page(rows, foot=True):
    head = "".join(f"<th>{h}</th>" for h in
                   ["Sale Date", "Sale Time", "File Number", "Case Number", "Firm Name", "Address",
                    "City", "County", "Zip Code", "Opening Bid", "Required % Down", "Sale Amount",
                    "Continuance", "Sold To"])
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    tf = f"<tfoot><tr>{head}</tr></tfoot>" if foot else ""
    return (f'<table id="basic-datatables"><thead><tr>{head}</tr></thead>{tf}'
            f"<tbody>{body}</tbody></table>")


def tj_row(date="12/15/2026", addr_="1 MAIN ST", sold=""):
    return [date, "10:00 AM", "46-1", "2026CH1", "FIRM", addr_, "AURORA", "Kane", "60505",
            "$100.00", "25", "$0.00", "", sold]


class TjscTests(unittest.TestCase):
    def test_footer_header_does_not_double_the_header(self):
        o = tjsc.parse([doc(tjsc_page([tj_row()]))], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual(len(o.listings), 1)
        self.assertEqual(o.listings[0].county, "Kane")

    def test_sold_sale_is_filtered_not_shipped(self):
        o = tjsc.parse([doc(tjsc_page([tj_row(sold="BANK")]))], CTX)
        self.assertEqual((len(o.listings), len(o.filtered)), (0, 1))
        self.assertTrue(o.balanced)

    def test_inserted_column_fails_the_source(self):
        html = tjsc_page([tj_row()]).replace("<th>City</th>", "<th>Extra</th><th>City</th>", 1)
        self.assertTrue(tjsc.parse([doc(html)], CTX).shape_errors)


class CookTests(unittest.TestCase):
    PAGE = ("<table><thead><tr><th>Case Number</th><th>Internal Sheriff File Number</th>"
            "<th>Property Address</th><th>Opening Bid</th><th>Plaintiff Attorney</th>"
            "<th>Date Sale Set</th><th>Case Status</th></tr></thead>"
            "<tr><td>1</td><td>2</td><td>\n 419 KENSINGTON DRIVE  STREAMWOOD 60107\n </td>"
            "<td>$5.00</td><td>A</td><td>12/15/2026</td><td>{status}</td></tr></table>")

    def test_double_space_separates_street_and_city(self):
        o = cook_sheriff.parse([doc(self.PAGE.format(status="Open"))], CTX)
        l = o.listings[0]
        self.assertEqual((l.street, l.city, l.zip, l.county), ("419 KENSINGTON DRIVE", "STREAMWOOD", "60107", "Cook"))

    def test_cancelled_case_is_filtered(self):
        o = cook_sheriff.parse([doc(self.PAGE.format(status="Cancelled"))], CTX)
        self.assertEqual((len(o.listings), len(o.filtered)), (0, 1))


class IjscTests(unittest.TestCase):
    HEAD = ("Sale Date,Continued Date,Sale Time,County,Case Number,File Number,Firm Name,"
            "Property Address,City,Property Zip,Status,Bid Amount,Successful Bidder,"
            "Practice Area,Alt Sale Time").split(",")

    def page(self, rows):
        h = "".join(f"<th>{c}</th>" for c in self.HEAD)
        b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
        return f'<table id="footable_202"><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table>'

    def row(self, addr_="125 Graymoor Ln., Olympia Fields, IL 60461", status="", moved=""):
        return ["12/15/2026", moved, "11:00 a.m.", "Cook", "22 CH 1", "F", "FIRM", addr_, "",
                "60461", status, "", "", "IJSC Sales", ""]

    def test_address_status_and_continuance(self):
        a = "{} Graymoor Ln., Olympia Fields, IL 60461"
        rows = [self.row(), self.row(a.format(2), status="Cancelled"),
                self.row(a.format(3), status="To Plaintiff"), self.row(a.format(4), moved="1/12/2027")]
        o = ijsc.parse([doc(self.page(rows))], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual(len(o.filtered), 2)
        self.assertTrue(o.balanced)
        self.assertEqual(o.listings[0].city, "Olympia Fields")
        self.assertEqual(o.listings[-1].sale_date, datetime.date(2027, 1, 12))

    def test_addressless_rows_are_filtered_and_do_not_collide(self):
        rows = [self.row(addr_=""), self.row(addr_="")]
        o = ijsc.parse([doc(self.page(rows))], CTX)
        self.assertEqual((len(o.listings), len(o.rejects), len(o.filtered)), (0, 0, 2))

    def test_state_typo_is_read_as_il(self):
        o = ijsc.parse([doc(self.page([self.row(addr_="507 S. WELLS ST., BUFFALO, lL 62515")]))], CTX)
        self.assertEqual(len(o.listings), 1)


class AddrTests(unittest.TestCase):
    def test_known_city_beats_street_suffix_guess(self):
        self.assertEqual(addr.split_street_city("1200 W ST CHARLES RD ELGIN IL 60120")[:3],
                         ("1200 W ST CHARLES RD", "ELGIN", "60120"))

    def test_longest_city_wins(self):
        self.assertEqual(addr.split_street_city("500 N WEST CHICAGO AVE WEST CHICAGO IL 60185")[1],
                         "WEST CHICAGO")

    def test_spelled_out_suffix_still_splits_an_unknown_city(self):
        self.assertEqual(addr.split_street_city("922 North Oak Creek Drive Genoa IL 60135")[:3],
                         ("922 North Oak Creek Drive", "Genoa", "60135"))

    def test_unknown_city_is_flagged(self):
        self.assertTrue(addr.split_street_city("100 MAIN ST UNKNOWNVILLE IL 60000")[3])


class CountyPageTests(unittest.TestCase):
    def test_adams_header_in_first_row_and_no_zip(self):
        html = ("<table><tr><td>Sale Date</td><td>Case #</td><td>Defendant</td><td>Address</td></tr>"
                "<tr><td>12/21/2026</td><td>2025FC67</td><td>Stroud</td><td>422 York St, Quincy, IL</td></tr></table>")
        o = adams_sheriff.parse([doc(html)], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual((o.listings[0].street, o.listings[0].city, o.listings[0].county),
                         ("422 York St", "Quincy", "Adams"))

    def test_adams_missing_table_fails_instead_of_reading_as_empty(self):
        self.assertTrue(adams_sheriff.parse([doc("<p>moved</p>")], CTX).shape_errors)

    def test_carroll_continued_date_and_padding_rows(self):
        html = ("<table><tr><td>Date</td><td>Case #</td><td>Name / Address</td><td>Status</td></tr>"
                "<tr><td>12/15/2026</td><td>2025FC11</td><td>513 Wellmoor St. Savanna / Bank vs. Doe</td>"
                "<td>Continued to 01/12/27</td></tr><tr><td></td><td></td><td></td><td></td></tr></table>")
        o = carroll_sheriff.parse([doc(html)], CTX)
        self.assertEqual((o.rows_seen, len(o.listings)), (1, 1))
        self.assertEqual(o.listings[0].sale_date, datetime.date(2027, 1, 12))

    def test_ogle_status_words(self):
        def page(*cells):
            body = "".join(f"<tr><td>{d}</td><td>25 FC {i}</td><td>{c}</td></tr>"
                           for i, (d, c) in enumerate(cells))
            return f"<table><thead><tr><th>Date</th><th>Number</th><th>Name/Address</th></tr></thead>{body}</table>"
        o = ogle_sheriff.parse([doc(page(
            ("12/18/26", "Bank v. Doe, 6780 N. Friday Road, Byron, IL 61010"),
            ("12/18/26", "Bank v. Roe, 1 Elm Street, Oregon, IL 61061  CANCELLED"),
            ("12/18/26", "Bank v. Poe, 2 Oak Street, Rochelle, IL 61068 CONTINUED")))], CTX)
        self.assertEqual((len(o.listings), len(o.filtered)), (1, 2))
        self.assertEqual(o.listings[0].zip, "61010")

    def test_peoria_ics_unfolds_and_unescapes(self):
        bs = chr(92)
        ics = (chr(13) + chr(10)).join([
            'BEGIN:VCALENDAR', 'BEGIN:VEVENT', 'DTSTART;TZID=America/Chicago:20261214T083000',
            'SUMMARY:26FC73' + bs + '; US BANK VS JOEL WYCKOFF' + bs + '; 5018 N BELLEVUE PL' + bs + ', PEORIA HEI',
            ' GHTS' + bs + ', IL 61616', 'END:VEVENT', 'END:VCALENDAR', ''])
        d = RawDoc('peoria_sheriff', 'text', 'u', ics.encode(), sha256='s')
        d.request['result_page'] = 1
        o = peoria_sheriff.parse([d], CTX)
        l = o.listings[0]
        self.assertEqual((l.street, l.city, l.zip, l.case_number),
                         ('5018 N BELLEVUE PL', 'PEORIA HEIGHTS', '61616', '26FC73'))

    def test_peoria_non_calendar_fails(self):
        d = RawDoc("peoria_sheriff", "text", "u", b"<html>nope</html>", sha256="s")
        d.request["result_page"] = 1
        self.assertTrue(peoria_sheriff.parse([d], CTX).shape_errors)

    def test_dupage_payload_entries_and_unit_before_city(self):
        bs = chr(92)
        lt, gt = bs + 'u003c', bs + 'u003e'
        q = bs + '"'
        br = lt + 'br /' + gt
        blob = (q + 'title' + q + ':' + q + 'BANK VS DOE' + q + ',' + q + 'content' + q + ':' + q + lt + 'p' + gt + br
                + 'Sale Date: 12/15/2026' + br + 'Case Number: 26FC48' + br + 'Opening Bid: Not Provided' + br + br
                + 'Property Address: 548 TIMBER RIDGE APT 207 CAROL STREAM 60188' + br + 'Attorney: X')
        o = dupage_sheriff.parse([doc(blob)], CTX)
        self.assertEqual(o.shape_errors, [])
        l = o.listings[0]
        self.assertEqual((l.street, l.unit, l.city, l.zip), ('548 TIMBER RIDGE', '207', 'CAROL STREAM', '60188'))

    def test_dupage_changed_payload_fails(self):
        self.assertTrue(dupage_sheriff.parse([doc("<html>no data</html>")], CTX).shape_errors)

    def test_kane_rows_rebuilt_and_stray_row_rejected(self):
        import foreclosure_listings.states.il._pdf as _pdf
        lines = ["Kane County Sheriff", "Sale Yr Sales Date Chancery# Sheriff's# Property Address Judgment Amt",
                 "2026 12/15/2026 25FC669 26SCH118 333 GRANT PL Aurora 48,375.07",
                 "12/17/2026 garbled row"]
        real = _pdf.rows
        _pdf.rows = lambda _b: lines
        try:
            d = RawDoc("kane_sheriff", "pdf", "u", b"%PDF", sha256="s")
            d.request["result_page"] = 1
            o = kane_sheriff.parse([d], CTX)
        finally:
            _pdf.rows = real
        self.assertEqual((len(o.listings), len(o.rejects)), (1, 1))
        self.assertEqual((o.listings[0].street, o.listings[0].city), ("333 GRANT PL", "Aurora"))

    def test_dekalb_entries_use_the_last_line_and_stop_at_the_disclaimer(self):
        import foreclosure_listings.states.il._pdf as _pdf
        text = chr(10).join([
            "SHERIFF SALE SCHEDULE 2026", "Updated November 30, 2026",
            "December 17, 2026 at 1:00 p.m. at the DeKalb County Public Safety Building",
            "25 FC 126  Rocket Mortgage vs. Jane Day 1 vs. X", "Johnson, Blumberg",
            "922 North Oak Creek Drive Genoa, IL 60135",
            "26 FC 60  Bank vs. Doe", "Cont. to 01/14/27Codilis & Associates",
            "32806 5 Points Rd, Kingston, IL 60145",
            "Disclaimer: All sales are subject to change."])
        real = _pdf.text
        _pdf.text = lambda _b: text
        try:
            d = RawDoc("dekalb_sheriff", "pdf", "u", b"%PDF", sha256="s")
            d.request["result_page"] = 1
            o = dekalb_sheriff.parse([d], CTX)
        finally:
            _pdf.text = real
        self.assertEqual(o.shape_errors, [])
        got = {l.case_number: (l.street, l.city, l.sale_date) for l in o.listings}
        self.assertEqual(got["25 FC 126"][:2], ("922 North Oak Creek Drive", "Genoa"))
        self.assertEqual(got["26 FC 60"], ("32806 5 Points Rd", "Kingston", datetime.date(2027, 1, 14)))


class LogsIllinoisTests(unittest.TestCase):
    def test_columns_and_row_reading(self):
        from foreclosure_listings.firms import logs_legal as firm
        from foreclosure_listings.states.il.counties import INDEX
        spec = next(x for x in load_state_pack("IL") if x.key == "logs_legal")
        impl = firm.LogsLegalUpcomingIL(spec, INDEX)
        # 2026-12-15 00:00 UTC as epoch ms; 10:00 as ms since midnight.
        row = {"COUNTY_NAME": "Boone", "SALE_DATE": 1797292800000, "SALE_TIME": 36000000,
               "CASE_COURT_NUMBER": "25 FC 34", "FULL_ADDRESS": "1625 Wildrose, Belvidere, Illinois 61008",
               "OPT_FIELD_10": "auction.com", "STATUS_NAME": "ACTIVE", "CASE_TYPE_NAME": "Foreclosure"}
        l, code, _ = impl._to_listing(row, "s", 0)
        self.assertEqual((l.street, l.city, l.state, l.zip, l.county, l.case_number),
                         ("1625 Wildrose", "Belvidere", "IL", "61008", "Boone", "25 FC 34"))
        self.assertEqual(l.sale_date, datetime.date(2026, 12, 15))
        self.assertEqual(l.filter_reason, "")
        row["STATUS_NAME"] = "ON TERMINAL HOLD"
        self.assertTrue(impl._to_listing(row, "s", 0)[0].filter_reason)

    def test_no_columns_the_report_refused(self):
        from foreclosure_listings.firms import logs_legal as firm
        for gone in ("SALES_DATE", "BID_AMNT", "SALE_RESULTS", "CASE_COURT_NUMB"):
            self.assertNotIn(gone, firm.ILLINOIS_COLUMNS)


class PackTests(unittest.TestCase):
    def test_pack_loads_and_disabled_sources_carry_reasons(self):
        specs = load_state_pack("IL")
        for s in specs:
            if not s.enabled:
                self.assertTrue(s.blocked_reason, s.key)
        self.assertIn("roup", {s.key for s in specs if not s.enabled})


if __name__ == "__main__":
    unittest.main()
