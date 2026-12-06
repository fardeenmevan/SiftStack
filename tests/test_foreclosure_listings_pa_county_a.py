"""Pennsylvania county sheriffs, group A: offline tests on synthetic documents (public repo).

The PDF parsers read text produced by pdfminer, so the extractors are patched to return invented text
in the same layout; everything after extraction (the part that breaks when a site changes) runs for real.
"""

import datetime
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings.models import ParseContext, RawDoc  # noqa: E402
from foreclosure_listings.registry import load_state_pack  # noqa: E402
from foreclosure_listings.states.pa.sources import (  # noqa: E402
    allegheny_sheriff, bucks_sheriff, clarion_sheriff, lackawanna_sheriff, mercer_sheriff)

CTX = ParseContext("PA", "2026-12-06", datetime.date(2026, 12, 13))


def doc(body=b"x", kind="pdf", result_page=1):
    d = RawDoc("k", kind, "http://x/doc", body, sha256="sha")
    d.request["result_page"] = result_page
    return d


def card(case, status, tracts, sale_type, tracts_text, comments="Comments: NEED O/C"):
    head = ["Sale", "Case Number", "Sale Type", "Status", "Tracts", "Cost & Tax Bid", "3129.2", "Svs",
            "3129.3 OK", status, str(tracts), "$10,000.00", "11JAN20", case, sale_type, "X", "X",
            "Plaintiff(s):", "Attorney for the Plaintiff:", "Defendant(s):", "Property", "Municipality",
            "Parcel/Tax ID:", "Some School District", "SOME FIRM LLC", "Doe, Jane"]
    return "\n\n".join(head + tracts_text + ([comments] if comments else []))


def alle_text(cards):
    return "DISCLAIMER\n\nDate of Sale: Monday, January 4, 2027\n\n" + "\n\n".join(cards) + \
        "\n\nPage 1 of 1\n\n(c) CountySuite Sheriff, Teleosoft, Inc.\n\nPrinted:  12/4/2026\n"


class AlleghenyTests(unittest.TestCase):
    def run_parse(self, cards):
        with mock.patch.object(allegheny_sheriff._pdf, "text", return_value=alle_text(cards)):
            return allegheny_sheriff.parse([doc()], CTX)

    def test_active_postponed_and_vacant_tracts(self):
        cards = [
            card("GD-20-000001", "Active", 1, "Real Estate Sale - Mortgage Foreclosure",
                 ["Pittsburgh", "123-A-45", "12 ELM STREET", "PITTSBURGH, PA 15201"]),
            card("GD-20-000002", "Postponed to 3/1/2027", 1, "Real Estate Sale - Sci Fa Sur Tax Lien",
                 ["Harrison", "555-B-6", "9 OAK AVE", "NATRONA HEIGHTS, PA 15065"]),
            card("GD-20-000003", "Active", 2, "Real Estate Sale - Mortgage Foreclosure",
                 ["Mount Oliver", "1-C-2", "40 PINE ST - 25TH", "WARD", "PITTSBURGH, PA 15210",
                  "Mount Oliver", "1-C-3", "PINE STREET - VACANT", "LAND", "PITTSBURGH, PA 15210"]),
            card("GD-20-000004", "Active", 1, "Real Estate Sale - Sci Fa Sur Tax Lien",
                 ["Pittsburgh", "9-D-1", "7 MAPLE LN", "PITTSBURGH, PA 15201"]),
        ]
        o = self.run_parse(cards)
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        self.assertEqual(o.rows_seen, 5)
        by_case = {(l.case_number, l.street): l for l in o.listings + o.filtered}
        self.assertEqual(by_case[("GD-20-000001", "12 ELM STREET")].zip, "15201")
        self.assertIn("Postponed", by_case[("GD-20-000002", "9 OAK AVE")].filter_reason)
        self.assertEqual(by_case[("GD-20-000003", "40 PINE ST")].filter_reason, "")   # ward note split off
        self.assertIn("tax-lien", by_case[("GD-20-000004", "7 MAPLE LN")].filter_reason)   # not a foreclosure
        vacant = [l for l in o.filtered if "vacant" in l.filter_reason]
        self.assertEqual(len(vacant), 1)
        self.assertEqual(by_case[("GD-20-000001", "12 ELM STREET")].raw["parcel_id"], "123-A-45")

    def test_tract_count_mismatch_rejects_the_whole_card(self):
        cards = [card("GD-20-000009", "Active", 3, "Real Estate Sale - Mortgage Foreclosure",
                      ["Pittsburgh", "123-A-45", "12 ELM STREET", "PITTSBURGH, PA 15201"])]
        o = self.run_parse(cards)
        self.assertEqual(len(o.rejects), 1)
        self.assertEqual(o.rejects[0].reason_code, "SHAPE_MISMATCH")
        self.assertTrue(o.balanced)

    def test_unknown_status_is_rejected_not_shipped(self):
        cards = [card("GD-20-000010", "Active", 1, "Real Estate Sale", ["P", "1-A-1", "1 A ST", "X, PA 15000"])]
        cards[0] = cards[0].replace("\n\nActive\n\n", "\n\nMoney Maybe\n\n")
        o = self.run_parse(cards)
        self.assertEqual(o.rejects[0].reason_code, "SHAPE_MISMATCH")

    def test_last_card_without_comments_line_still_reads(self):
        cards = [card("GD-20-000011", "Active", 1, "Real Estate Sale - Mortgage Foreclosure",
                      ["Pittsburgh", "123-A-45", "12 ELM STREET", "PITTSBURGH, PA 15201"], comments="")]
        self.assertEqual(len(self.run_parse(cards).listings) + len(self.run_parse(cards).filtered), 1)

    def test_a_stray_firm_line_before_the_street_is_ignored(self):
        cards = [card("GD-20-000012", "Active", 1, "Real Estate Sale - Mortgage Foreclosure",
                      ["Hampton", "718-A-278", "SOME FIRM LLP", "2203 Duncan Avenue", "P.C.",
                       "ALLISON PARK, PA 15101"])]
        o = self.run_parse(cards)
        self.assertEqual((o.listings + o.filtered)[0].street, "2203 Duncan Avenue")

    def test_no_cards_is_a_shape_error(self):
        with mock.patch.object(allegheny_sheriff._pdf, "text", return_value="nothing here"):
            self.assertTrue(allegheny_sheriff.parse([doc()], CTX).shape_errors)


BUCKS_HEAD = ("By virtue of Writ of Execution ... will be sold at public sale on Friday, January 8, 2027 at "
              "eleven o'clock A.M. the following real estate ")


def bucks_entry(n, status_a, status_b, writ, parcel, defendants, street, city):
    return (f"{n} Writ of Execution: {writ} Receipt Number: 2026 1 00001 {status_a} Tax Parcel: {parcel} "
            f"{status_b} Real Debt: $100,000.00 Attorney for Plt: Some Firm LLP EXAMPLE BANK VS. "
            f"{defendants}, {street}, {city}. MESSUAGE AND TRACT IN THE TOWNSHIP OF SOMEWHERE.")


class BucksTests(unittest.TestCase):
    def run_parse(self, text):
        with mock.patch.object(bucks_sheriff._pdf_lines, "joined", return_value=text):
            return bucks_sheriff.parse([doc()], CTX)

    def test_statuses_units_and_aka(self):
        text = BUCKS_HEAD + " ".join([
            bucks_entry(1, "", "", "2020-00001", "01-001-001", "JANE DOE", "10 MAPLE AVENUE", "LEVITTOWN"),
            bucks_entry(2, "Off", "", "2020-00002", "01-001-002", "JOHN ROE", "11 MAPLE AVENUE", "LEVITTOWN"),
            bucks_entry(3, "Adjourned", "to 3/12/2027", "2020-00003", "01-001-003", "A B", "12 MAPLE AVENUE", "YARDLEY"),
            bucks_entry(4, "From", "10/9/2026 Sale", "2020-00004", "01-001-004", "C D",
                        "13 MAPLE AVENUE AKA 13 MAPLE DRIVE", "YARDLEY"),
            bucks_entry(5, "", "", "2020-00005", "01-001-005", "E F, G H", "603 CEDAR DRIVE, UNIT 109",
                        "YARDLEY"),
        ])
        o = self.run_parse(text)
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        self.assertEqual(o.rows_seen, 5)
        live = {l.case_number: l for l in o.listings + o.filtered}
        self.assertEqual(live["2020-00001"].sale_date, datetime.date(2027, 1, 8))
        self.assertEqual(live["2020-00001"].city, "LEVITTOWN")
        self.assertEqual(live["2020-00001"].zip, "")
        self.assertIn("off", live["2020-00002"].filter_reason)
        self.assertIn("Adjourned to 3/12/2027", live["2020-00003"].filter_reason)
        self.assertEqual(live["2020-00004"].filter_reason, "")
        self.assertEqual(live["2020-00004"].street, "13 MAPLE AVENUE")
        self.assertTrue(live["2020-00004"].warnings)
        self.assertIn("109", live["2020-00005"].street + live["2020-00005"].unit)
        self.assertEqual(live["2020-00001"].raw["parcel_id"], "01-001-001")

    def test_broken_entry_numbering_is_a_shape_error(self):
        text = BUCKS_HEAD + " ".join([
            bucks_entry(1, "", "", "2020-00001", "01-001-001", "JANE DOE", "10 MAPLE AVENUE", "LEVITTOWN"),
            bucks_entry(3, "", "", "2020-00003", "01-001-003", "JANE DOE", "12 MAPLE AVENUE", "LEVITTOWN"),
        ])
        self.assertTrue(self.run_parse(text).shape_errors)

    def test_page_furniture_between_entries_is_ignored(self):
        e1 = bucks_entry(1, "", "", "2020-00001", "01-001-001", "JANE DOE", "10 MAPLE AVENUE", "LEVITTOWN")
        e2 = bucks_entry(2, "", "", "2020-00002", "01-001-002", "JOHN ROE", "11 MAPLE AVENUE", "LEVITTOWN")
        noise = "12/3/2026 2:55:36 PM Page 1 of 2 County of Bucks Sheriff Real Estate Sales Report 1/8/2027 FINAL"
        o = self.run_parse(f"{BUCKS_HEAD}{e1} {noise} {e2}")
        self.assertEqual(o.shape_errors, [])
        self.assertEqual(len(o.listings) + len(o.filtered), 2)

    def test_period_before_street_after_last_defendant(self):
        entry = ("1 Writ of Execution: 2020-00001 Receipt Number: 2026 1 00001 Tax Parcel: 01-001-001 "
                 "Real Debt: $1.00 Attorney for Plt: Some Firm LLP EXAMPLE BANK VS. JOSEPH W. DOE, "
                 "CHRISTINE ROE. 856 DUCHESS DRIVE, YARDLEY. MESSUAGE AND TRACT IN THE TOWNSHIP OF X.")
        o = self.run_parse(BUCKS_HEAD + entry)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual((o.listings + o.filtered)[0].street, "856 DUCHESS DRIVE")


MERCER_LINES = [
    "updated Tuesday, November 17, 2026 8:06 AM", "-----------",
    "Writ of Execution Number 2024-0001", "Status SALE",
    "Property known as 1 TEST ROAD, GREENVILLE PA 16125", "Judgment $104,429.39",
    "Defendant(s) JANE DOE", "Attorney for the Plaintiff SOME LAW", "Plaintiff EXAMPLE BANK", "-----------",
    "Writ of Execution Number 2024-0002", "Status STAYED",
    "Property known as 2 TEST ROAD, SHARON PA 16146", "Judgment $5,000.00",
    "Defendant(s) JOHN ROE", "Attorney for the Plaintiff SOME LAW", "Plaintiff EXAMPLE BANK", "-----------",
    "Writ of Execution Number 2024-0003", "Status SALE",
    "Property known as 3 TEST ROAD., 4 OTHER ST. 16146 5 THIRD ST. 16121", "Judgment $5,000.00",
    "\f",
]
MERCER_PAGE = ("<html><table><tr><td>SHERIFF SALE SCHEDULE</td></tr>"
               "<tr><td>SHERIFF'S SALE DATE</td><td>LAST DATE</td></tr>"
               "<tr><td>01/11/2027</td><td>10/23/2026</td></tr><tr><td>03/08/2027</td><td>12/18/2026</td></tr>"
               "</table></html>")


class MercerTests(unittest.TestCase):
    def run_parse(self, page=MERCER_PAGE, lines=MERCER_LINES):
        p = doc(page.encode(), kind="html", result_page=0)
        with mock.patch.object(mercer_sheriff._pdf_lines, "lines", return_value=lines):
            return mercer_sheriff.parse([p, doc()], CTX)

    def test_sale_date_comes_from_the_schedule_and_status_filters(self):
        o = self.run_parse()
        self.assertTrue(o.balanced)
        by = {l.case_number: l for l in o.listings + o.filtered}
        self.assertEqual(by["2024-0001"].sale_date, datetime.date(2027, 1, 11))
        self.assertEqual((by["2024-0001"].street, by["2024-0001"].city, by["2024-0001"].zip),
                         ("1 TEST ROAD", "GREENVILLE", "16125"))
        self.assertIn("STAYED", by["2024-0002"].filter_reason)
        # A multi-property writ is rejected, never half-read.
        self.assertEqual([r.reason_code for r in o.rejects], ["SHAPE_MISMATCH"])

    def test_no_schedule_means_no_dates_and_every_row_rejected(self):
        o = self.run_parse(page="<html><table><tr><td>nothing</td></tr></table></html>")
        self.assertEqual(len(o.listings), 0)
        self.assertEqual({r.reason_code for r in o.rejects}, {"NO_SALE_DATE"})
        self.assertTrue(o.balanced)

    def test_no_blocks_is_a_shape_error(self):
        self.assertTrue(self.run_parse(lines=["nothing", "\f"]).shape_errors)


LACK_LINES = [
    "BY VIRTUE OF CERTAIN WRITS ... ON FRIDAY,", "JANUARY 29, 2027 AT 10 AM OF SAID DAY.",
    "SALE 1",
    "By virtue of a Writ of Execution filed to No. 664-Civil-2026 - Example Bank vs. Jane Doe, owner of",
    "property situate in the City of Scranton, Lackawanna County, Pennsylvania, being: 1 Ash Street.",
    "Scranton, PA 18510.", "Assessed Map#: 15707-010-009", "Attorney: Someone, Esq",
    "SALE 2",
    "BY VIRTUE of a Writ of Execution filed to No. 26-CV-2670, EXAMPLE AGENCY, vs. JOHN ROE.",
    "Real Estate: 1305 TEST AVENUE L-6 SCRANTON, PA 18505 Municipality: 19th Ward - City of Scranton",
    "Lackawanna County, PA Assessment Map: 16704030018",
    "SALE 3",
    "By virtue of a Writ of Execution No. 2024-07000, Some Authority vs. A B. A B, owner(s) of property",
    "situate in Jefferson Township, Lackawanna County, PA, being: 2131 Test Lake Road. 75 ft X 225 ft",
    "Property ID#: 14902-030-002",
    "SALE 4",
    "By virtue of a Writ of Execution filed to No. 2025-08931, Example Mortgage vs. C D. C D, owner(s) of",
    "property situate in Newton Township, Lackawanna County, PA, being 15 Forest Drive, Clarks Summit, PA.",
    "Residential dwelling. This sale has been CANCELLED.",
    "SALE 5",
    "Text with no recognisable address at all.",
]


class LackawannaTests(unittest.TestCase):
    def run_parse(self, lines=LACK_LINES):
        with mock.patch.object(lackawanna_sheriff._pdf_lines, "lines", return_value=lines):
            return lackawanna_sheriff.parse([doc()], CTX)

    def test_address_ladder_and_cancel_text(self):
        o = self.run_parse()
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        by = {l.street: l for l in o.listings + o.filtered}
        a = by["1 Ash Street"]
        self.assertEqual((a.city, a.zip, a.case_number, a.sale_date),
                         ("Scranton", "18510", "664-Civil-2026", datetime.date(2027, 1, 29)))
        b = by["1305 TEST AVENUE"] if "1305 TEST AVENUE" in by else by["1305 TEST AVENUE L-6"]
        self.assertEqual((b.city, b.zip), ("Scranton", "18505"))
        c = by["2131 Test Lake Road"]
        self.assertEqual((c.city, c.zip), ("Jefferson Township", ""))
        self.assertTrue(c.warnings)
        d = by["15 Forest Drive"]
        self.assertIn("CANCEL", d.filter_reason.upper())
        self.assertEqual(len(o.rejects), 1)                       # SALE 5, never guessed

    def test_skipped_sale_number_is_a_shape_error(self):
        lines = [l for l in LACK_LINES if l != "SALE 2"]
        self.assertTrue(self.run_parse(lines).shape_errors)

    def test_missing_sale_date_is_a_shape_error(self):
        lines = [l.replace("JANUARY 29, 2027", "SOON") for l in LACK_LINES]
        self.assertTrue(self.run_parse(lines).shape_errors)


CLARION_PAGE = """<html><base href="https://example.test/"><body>
<a href="n1.pdf">JANE DOE; JOHN DOE - 10 TEST RD., RIMERSBURG, PA - 12/11/26</a>
<a href="n2.pdf">A ROE - 20 MAIN ST., STRATTANVILLE, PA&nbsp; 16258 - POSTPONED 1/8/27</a>
<a href="n3.pdf">B POE - 30 ELM ST, KNOX, PA&nbsp; 16232 - SOLD 5/8/26</a>
<a href="n4.pdf">C COE - 40 OAK ST, CLARION, PA 16214 - CANCELED 12/11/26</a>
<a href="n5.pdf">Unknown Heirs of D Foe - 50 PENN ST, NEW BETHLEHEM, PA&nbsp; 16242</a>
<a href="n6.pdf">Shawn Ruth - 60 RTE 208, Knox, PA&nbsp; 16232 - Continued</a>
<a href="x.pdf">Real Estate Tax Sale Law - Title of the Act</a>
</body></html>"""


class ClarionTests(unittest.TestCase):
    def run_parse(self, html=CLARION_PAGE):
        return clarion_sheriff.parse([doc(html.encode(), kind="html")], CTX)

    def test_link_text_states(self):
        o = self.run_parse()
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        self.assertEqual(o.rows_seen, 6)               # the tax-law link is not a sale link
        by = {l.street: l for l in o.listings + o.filtered}
        self.assertEqual(by["10 TEST RD."].sale_date, datetime.date(2026, 12, 11))
        self.assertEqual(by["10 TEST RD."].listing_url, "https://example.test/n1.pdf")
        self.assertEqual(by["20 MAIN ST."].sale_date, datetime.date(2027, 1, 8))
        self.assertEqual(by["20 MAIN ST."].zip, "16258")
        self.assertEqual(by["20 MAIN ST."].filter_reason, "")
        self.assertIn("SOLD", by["30 ELM ST"].filter_reason)
        self.assertIn("CANCELED", by["40 OAK ST"].filter_reason)
        self.assertIn("no sale date", by["50 PENN ST"].filter_reason)
        self.assertIn("Continued", by["60 RTE 208"].filter_reason)

    def test_no_sale_links_is_a_shape_error(self):
        self.assertTrue(self.run_parse("<html><a href='x'>nothing</a></html>").shape_errors)


class PackTests(unittest.TestCase):
    def test_pack_loads_with_unique_keys_and_group_a_disabled_reasons(self):
        specs = load_state_pack("PA")
        keys = {s.key for s in specs}
        for k in ("allegheny_sheriff", "bucks_sheriff", "mercer_sheriff", "lackawanna_sheriff",
                  "clarion_sheriff", "logs_legal"):
            self.assertIn(k, keys)
        self.assertNotIn("clinton_sheriff", keys)
        for s in specs:
            if not s.enabled:
                self.assertTrue(s.blocked_reason, s.key)



class SplitStreetUnitKeywordTests(unittest.TestCase):
    def test_ste_inside_a_street_name_is_not_a_suite(self):
        from foreclosure_listings.states.pa import _b_common
        # Chester 2026-12-06: "STE" + "EPLEWOOD" turned 106 STEEPLEWOOD DRIVE into "106 DRIVE # EPLEWOOD".
        self.assertEqual(_b_common.split_street_city("106 STEEPLEWOOD DRIVE EXTON, PA 19341")[:3],
                         ("106 STEEPLEWOOD DRIVE", "EXTON", "19341"))
        self.assertEqual(_b_common.split_street_city("5 OAK ST STE 200 YORK, PA 17401")[0], "5 OAK ST STE 200")
        self.assertEqual(_b_common.split_street_city("3 UNITY RD YORK, PA 17401")[0], "3 UNITY RD")

if __name__ == "__main__":
    unittest.main()
