"""Connecticut pack: offline tests on synthetic notices and pages (the repo is public)."""

import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings import notes  # noqa: E402
from foreclosure_listings.models import Listing, ParseContext, RawDoc  # noqa: E402
from foreclosure_listings.registry import load_state_pack  # noqa: E402
from foreclosure_listings.states.ct import extract, towns  # noqa: E402
from foreclosure_listings.states.ct.sources import brock_scott as ct_brock  # noqa: E402
from foreclosure_listings.states.ct.sources import ct_public_notices as pn  # noqa: E402
from foreclosure_listings.states.ct.sources import ct_tax_sales as tax  # noqa: E402

CTX = ParseContext("CT", "2026-12-06", datetime.date(2026, 12, 13))


def doc(html, key="x", **attrs):
    return RawDoc(key, "html", "http://x", html.encode(), sha256="s")


NOTICE = ("LEGAL NOTICE FORECLOSURE AUCTION SALE Docket No.: {docket} Case Name: Example Bank v. Pat Doe "
          "Property Address: {addr} Property Type: Residential Date of Sale: {sale} "
          "Committee Name: Attorney A. Example Committee Phone Number: 555-0100 "
          "See Foreclosure Sales at www.jud.ct.gov")


def card(nid, text, run="December 6 2026", paper="The Example Press"):
    return (f'<div role="article"><div class="fluent-persona"><div class="name">{paper}</div></div>'
            f'<p class="x">Run Dates: <strong>{run}</strong></p>'
            f'<p id="content-notice_{nid}">{text}</p></div>')


def page(cards, kw="foreclosure", declared=None):
    n = len(cards) if declared is None else declared
    return (f'<html><body data-keyword="{kw}" data-declared="{n}">' + "".join(cards) + "</body></html>")


class ExtractTests(unittest.TestCase):
    def ex(self, addr, sale="December 19, 2026", docket="XYZ-CV-25-1234567-S"):
        return extract.extract(NOTICE.format(docket=docket, addr=addr, sale=sale))

    def test_plain_address_with_zip(self):
        e = self.ex("12 Example Road, Waterford, CT 06385")
        self.assertEqual((e["street"], e["town"], e["zip"]), ("12 Example Road", "Waterford", "06385"))
        self.assertEqual(e["sale_date"], datetime.date(2026, 12, 19))

    def test_village_and_no_comma_forms(self):
        e = self.ex("25 Sample Drive Uncasville, Connecticut")
        self.assertEqual((e["street"], e["town"]), ("25 Sample Drive", "Uncasville"))
        e = self.ex("9 East Sample Road. New Fairfield, CT")
        self.assertEqual((e["street"], e["town"]), ("9 East Sample Road", "New Fairfield"))

    def test_village_then_town_takes_the_town(self):
        e = self.ex("82 Sample Drive, Uncasville, Montville, CT")
        self.assertEqual((e["street"], e["town"]), ("82 Sample Drive", "Montville"))

    def test_city_of_county_of_form(self):
        e = self.ex("8 Sample Street in the City of Danbury, County of Fairfield, and State of CONNECTICUT")
        self.assertEqual((e["street"], e["town"]), ("8 Sample Street", "Danbury"))

    def test_unit_stays_with_street_and_aka_is_dropped(self):
        e = self.ex("27 Sample Lane, Unit 3C, Danbury, CT")
        self.assertEqual((e["street"], e["town"]), ("27 Sample Lane, Unit 3C", "Danbury"))
        e = self.ex("12 Bear Road, a/k/a 12 Bears Road, Newtown, CT 06470")
        self.assertEqual((e["street"], e["town"]), ("12 Bear Road", "Newtown"))

    def test_two_parcels_ship_the_first_and_flag_it(self):
        e = self.ex("758R Sample Hwy & 12 Other St, Ledyard, CT 06339")
        self.assertEqual(e["street"], "758R Sample Hwy")
        self.assertTrue(e["multi"])

    def test_no_cue_address_before_property_type(self):
        t = ("LEGAL NOTICE FORECLOSURE AUCTION SALE DOCKET NO. KNL-CV26-1234567S EXAMPLE FUND V. DOE, "
             "PAT ET AL 10 SAMPLE TRAIL GROTON, CONNECTICUT PROPERTY TYPE: RESIDENTIAL DEPOSIT: $1.00 "
             "DECEMBER 12, 2026 ON PREMISES AT NOON (INSPECTION 10:00AM-12:00 NOON)")
        e = extract.extract(t)
        self.assertEqual((e["street"], e["town"]), ("10 SAMPLE TRAIL", "GROTON"))
        self.assertEqual(e["sale_date"], datetime.date(2026, 12, 12))

    def test_date_forms(self):
        self.assertEqual(self.ex("1 A St, Kent, CT", "Saturday. November, 21, 2026 at 12:00 Noon")["sale_date"],
                         datetime.date(2026, 11, 21))
        t = "ADDRESS: 79 SAMPLE ROAD, NEW HARTFORD, CT DATE, LOCATION AND TIME OF SALE: 12/12/26 NOON ON THE PREMISES"
        e = extract.extract("FORECLOSURE ADVERTISEMENT " + t)
        self.assertEqual(e["sale_date"], datetime.date(2026, 12, 12))
        self.assertEqual(e["sale_time"], "12:00 noon")

    def test_postponed_notice_takes_the_new_date(self):
        e = self.ex("1 A St, Kent, CT", "December 5, 2026, postponed to January 9, 2027")
        self.assertEqual(e["sale_date"], datetime.date(2027, 1, 9))

    def test_docket_spellings_fold_to_one_core(self):
        cores = {extract.docket_core(s) for s in
                 ("KNL-CV25-6076180-S", "KNL CV 25-6076180-S", "CV-25-6076180-S", "LLI CV 25=6076180 S")}
        self.assertEqual(cores, {"CV256076180"})

    def test_land_is_flagged(self):
        self.assertTrue(self.ex("0 Sample Lane, Kent, CT")["land"])

    def test_notice_kinds(self):
        self.assertEqual(extract.notice_kind(NOTICE.format(docket="CV-25-1234567-S", addr="1 A St, Kent, CT",
                                                           sale="June 1, 2027")), "foreclosure_sale")
        self.assertEqual(extract.notice_kind("NOTICE OF PUBLIC HEARING The Town Council will hold a hearing"), "other")
        self.assertEqual(extract.notice_kind("Notice of lien sale of storage unit contents by Example Storage"),
                         "lien_sale")
        self.assertEqual(extract.notice_kind("SUMMONS in an action to foreclose a mortgage on premises"), "other")


class TownsTests(unittest.TestCase):
    def test_169_towns_and_village_map(self):
        self.assertEqual(len(towns.TOWNS), 169)
        self.assertEqual(towns.resolve("NIANTIC"), ("East Lyme", "village"))
        self.assertEqual(towns.resolve("old lyme"), ("Old Lyme", "town"))

    def test_ambiguous_village_is_not_guessed(self):
        self.assertEqual(towns.resolve("Mystic"), ("Mystic", "unknown"))
        self.assertEqual(towns.resolve("Nowhereville"), ("Nowhereville", "unknown"))


class PublicNoticeParseTests(unittest.TestCase):
    def parse(self, cards, **kw):
        return pn.parse([doc(page(cards, **kw))], CTX)

    def test_republications_fold_to_one_listing_with_newest_sale_date(self):
        a = NOTICE.format(docket="KNL-CV-25-1234567-S", addr="12 Example Road, Waterford, CT",
                          sale="December 19, 2026")
        b = NOTICE.format(docket="CV25-1234567-S", addr="12 Example Road, Waterford, CT",
                          sale="January 9, 2027")
        o = self.parse([card("1", a, "November 28 2026"), card("2", b, "December 6 2026")])
        self.assertEqual(o.rows_seen, 1)
        self.assertEqual(len(o.listings), 1)
        L = o.listings[0]
        self.assertEqual(L.sale_date, datetime.date(2027, 1, 9))
        self.assertTrue(any("sale date changed" in w for w in L.warnings))
        self.assertTrue(o.balanced)

    def test_county_is_the_town_and_note_reads_as_specified(self):
        t = NOTICE.format(docket="KNL-CV-25-1234567-S", addr="12 Example Road, Uncasville, CT 06382",
                          sale="December 19, 2026")
        o = self.parse([card("1", t)])
        L = o.listings[0]
        self.assertEqual((L.county, L.state, L.street), ("Montville", "CT", "12 Example Road"))
        self.assertEqual(notes.build_note(L, common_url=pn.SPEC.common_url),
                         "Montville County, CT Foreclosure Sale 12-19-2026, Auction URL connecticutpublicnotices.com "
                         "Docket Number: KNL-CV-25-1234567-S")

    def test_no_address_or_no_date_is_filtered_with_a_reason_not_rejected(self):
        noaddr = ("LEGAL NOTICE FORECLOSURE AUCTION SALE Docket No. KNL-CV-25-7654321-S Case Name: A v. B "
                  "Date of Sale: December 19, 2026 Committee Name: Attorney X")
        nodate = NOTICE.format(docket="KNL-CV-25-1111111-S", addr="5 Example Lane, Kent, CT",
                               sale="to be announced")
        o = self.parse([card("1", noaddr), card("2", nodate)])
        self.assertEqual((len(o.listings), len(o.filtered), len(o.rejects)), (0, 2, 0))
        reasons = " ".join(l.filter_reason for l in o.filtered)
        self.assertIn("no property address", reasons)
        self.assertIn("no sale date", reasons)
        self.assertTrue(o.balanced)

    def test_date_inside_window_filters_and_land_filters(self):
        soon = NOTICE.format(docket="KNL-CV-25-2222222-S", addr="5 Example Lane, Kent, CT", sale="December 12, 2026")
        land = NOTICE.format(docket="KNL-CV-25-3333333-S", addr="0 Example Lane, Kent, CT", sale="January 9, 2027")
        o = self.parse([card("1", soon), card("2", land)])
        self.assertEqual(len(o.listings), 0)
        self.assertEqual(len(o.filtered), 2)

    def test_other_notice_types_are_not_rows(self):
        hearing = "TOWN OF EXAMPLE NOTICE OF PUBLIC HEARING The Town Council will hold a hearing on Tuesday."
        sale = NOTICE.format(docket="KNL-CV-25-4444444-S", addr="5 Example Lane, Kent, CT", sale="January 9, 2027")
        o = self.parse([card("1", hearing), card("2", sale)])
        self.assertEqual(o.rows_seen, 1)
        self.assertEqual(len(o.listings), 1)

    def test_declared_count_mismatch_fails_the_source(self):
        t = NOTICE.format(docket="KNL-CV-25-4444444-S", addr="5 Example Lane, Kent, CT", sale="January 9, 2027")
        o = self.parse([card("1", t)], declared=37)
        self.assertTrue(o.shape_errors)

    def test_zero_cards_fail_loudly(self):
        o = pn.parse([doc(page([], declared=0))], CTX)
        self.assertTrue(o.shape_errors)

    def test_keywords_union_by_notice_id(self):
        t = NOTICE.format(docket="KNL-CV-25-4444444-S", addr="5 Example Lane, Kent, CT", sale="January 9, 2027")
        o = pn.parse([doc(page([card("1", t)])), doc(page([card("1", t)], kw="sheriff"))], CTX)
        self.assertEqual((o.rows_seen, len(o.listings)), (1, 1))

    def test_town_report_counts_notices_and_publications(self):
        a = NOTICE.format(docket="KNL-CV-25-1234567-S", addr="12 Example Road, Waterford, CT", sale="January 9, 2027")
        b = NOTICE.format(docket="KNL-CV-25-7777777-S", addr="3 Sample St, Niantic, CT", sale="January 9, 2027")
        r = pn.town_rows([doc(page([card("1", a), card("2", a, "November 29 2026"), card("3", b)]))])
        by = {x["town"]: x for x in r["rows"]}
        self.assertEqual(by["Waterford"]["cards"], 2)
        self.assertEqual(by["East Lyme"]["how"], "village")


TAX_NOTICE = ("PROPERTY AUCTION The tax collector of the Town of Examplebury has levied upon the following "
              "properties in Examplebury and slated them for public auction to satisfy delinquent taxes and "
              "charges under C.G.S. 12-157. Unless paid, these properties will be auctioned in \"as is\" "
              "condition at 10:00 a.m. on February 4, 2027 at the Examplebury Town Hall. "
              "20 Sample Street (Volume 1 Page 2) owned by Pat Doe, owing $1.00. "
              "0 Vacant Lane (Volume 3 Page 4) owned by Lee Roe, owing $2.00. "
              "Mobile home at 325 Sample Road, Trailer M68 (Volume 5 Page 6) owned by Sam Poe, owing $3.00.")


class PublicNoticeTaxTests(unittest.TestCase):
    def test_tax_notice_expands_to_one_listing_per_property(self):
        o = pn.parse([doc(page([card("1", TAX_NOTICE), card("2", TAX_NOTICE, "November 29 2026")]))], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual(o.rows_seen, 3)            # republication folded, 3 properties
        self.assertEqual(len(o.listings), 2)
        self.assertEqual(len(o.filtered), 1)        # house number 0 is land
        L = next(l for l in o.listings if l.street.startswith("20 "))
        self.assertEqual((L.sale_type, L.county, L.sale_date), ("Tax Deed Sale", "Examplebury",
                                                                datetime.date(2027, 2, 4)))
        self.assertTrue(o.balanced)

    def test_tax_result_notice_is_not_a_sale(self):
        res = ("PROPERTY AUCTION On November 17, 2026, the Town of Sherman auctioned 3 Sample Road East in "
               "Sherman to satisfy delinquent taxes. The property was sold to Pat Doe for $1.00. "
               "The redemption period expires on May 17, 2027.")
        self.assertEqual(extract.notice_kind(res), "other")

    def test_vehicle_and_storage_auctions_are_not_rows(self):
        veh = "PUBLIC NOTICE Public auction for vehicle: VIN#: ABC on 12/10/2026, 10:00 a.m. at 1 Example Ave, Cheshire, CT"
        sto = "NOTICE OF PUBLIC SALE To satisfy the owner's storage lien, Example Storage will sell at public lien sale"
        o = pn.parse([doc(page([card("1", veh), card("2", sto)]))], CTX)
        self.assertEqual(o.rows_seen, 0)
        self.assertEqual(o.shape_errors, [])


TAX_PAGE = """<html><body><div class="entry-content">
<p>Intro text. <span id="more-1"></span></p>
<p>MUNICIPALITY: Town of Examplebury<br />AUCTION DATE: 10:00 a.m. on February 2, 2027<br />LOCATION: Town Hall, 1 Green St, Kent CT</p>
<p><a href="https://cttaxsales.com/wp-content/uploads/x/a.pdf">12 Sample Road, Kent CT</a><br />
<a href="https://cttaxsales.com/wp-content/uploads/x/b.pdf">0 Sample Lane and 0 Other Lane, Kent CT</a><br />
<a href="https://cttaxsales.com/wp-content/uploads/x/c.pdf">Mobile home at 5 Park Rd, Trailer A1, Kent CT</a><br />
<a href="https://cttaxsales.com/wp-content/uploads/x/d.pdf">16 Beverly Road, Vernon and 5 Laurel Road, Bolton CT</a></p>
<p>MUNICIPALITY: Town of Kent<br />AUCTION DATE: 2:00 p.m. on February 5, 2027<br />LOCATION: Kent Hall</p>
<p>AUCTION HAS BEEN CANCELLED DUE TO BANKRUPTCY</p>
<p>MUNICIPALITY: Town of Wolcott<br />AUCTION DATE: TBA<br />LOCATION: TBA</p>
</div></body></html>"""


class TaxSalesTests(unittest.TestCase):
    def setUp(self):
        self.o = tax.parse([doc(TAX_PAGE)], CTX)

    def test_properties_split_and_town_is_county(self):
        self.assertEqual(self.o.shape_errors, [])
        got = {(l.street, l.unit, l.county) for l in self.o.listings}
        self.assertIn(("12 Sample Road", "", "Kent"), got)
        self.assertIn(("16 Beverly Road", "", "Vernon"), got)
        self.assertIn(("5 Laurel Road", "", "Bolton"), got)
        self.assertIn(("5 Park Rd", "Trailer A1", "Kent"), got)

    def test_land_cancelled_and_tba_are_filtered_with_reasons(self):
        reasons = [l.filter_reason for l in self.o.filtered]
        self.assertEqual(sum("vacant land" in r for r in reasons), 2)
        self.assertTrue(any("cancelled" in r for r in reasons))
        self.assertTrue(any("no properties listed" in r for r in reasons))
        self.assertTrue(self.o.balanced)

    def test_note_says_tax_deed_sale_with_the_pdf_link(self):
        L = next(l for l in self.o.listings if l.street == "12 Sample Road")
        self.assertEqual(notes.build_note(L), "Kent County, CT Tax Deed Sale 02-02-2027, "
                                              "Auction URL cttaxsales.com/wp-content/uploads/x/a.pdf")

    def test_layout_change_fails_loudly(self):
        self.assertTrue(tax.parse([doc("<html><body><p>nothing</p></body></html>")], CTX).shape_errors)


class BrockScottCTTests(unittest.TestCase):
    def test_declared_zero_is_an_empty_source_not_a_failure(self):
        o = ct_brock.parse([doc("<html><body><p>Showing 0 of 0 foreclosure sales in CT</p></body></html>")], CTX)
        self.assertEqual((o.shape_errors, o.rows_seen), ([], 0))

    def test_no_table_and_no_declared_count_still_fails(self):
        o = ct_brock.parse([doc("<html><body><p>maintenance</p></body></html>")], CTX)
        self.assertTrue(o.shape_errors)

    def test_county_becomes_the_town(self):
        html = ('<html><body><p>Showing 1 of 1 foreclosure sales in CT</p><table class="bs-table"><tr>'
                + "".join(f"<th>{h}</th>" for h in ["County", "Sale Date", "State", "Court SP #", "Case #",
                                                     "Address", "Opening Bid Amt", "Book Page"])
                + "</tr><tr><td>New London</td><td>01/09/2027</td><td>CT</td><td></td><td>1</td>"
                  "<td>12 Example Rd   Niantic, CT 06357</td><td>$1.00</td><td>1/2</td></tr></table></body></html>")
        o = ct_brock.parse([doc(html)], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual(o.listings[0].county, "East Lyme")


class PackTests(unittest.TestCase):
    def test_pack_loads_and_judicial_is_off_with_the_robots_reason(self):
        specs = {s.key: s for s in load_state_pack("CT")}
        self.assertFalse(specs["ct_judicial"].enabled)
        self.assertIn("robots.txt", specs["ct_judicial"].blocked_reason)
        for k in ("ct_public_notices", "brock_scott", "ct_tax_sales"):
            self.assertTrue(specs[k].enabled, k)

    def test_siftmap_address_stage_is_on_and_skips_county_equality_for_towns(self):
        from foreclosure_listings import registry, siftmap_address
        self.assertTrue(registry.siftmap_address("CT"))
        seen = {}

        class FakeSA:
            @staticmethod
            def match(street, city, state, z, apn, county):
                seen["county"], seen["city"] = county, city
                return None

            @staticmethod
            def cty(c):
                return c

        listing = Listing(source="ct_public_notices", county="Montville", street="105 Driscoll Dr",
                          city="Montville", state="CT",
                          raw={"county_is_town": True, "alias_city": "Uncasville"})
        found, _route = siftmap_address.lookup_live(listing, FakeSA)
        self.assertIsNone(found)
        self.assertEqual(seen["county"], "")          # a town is never required to equal SiftMap's county
        labels = [v[0] for v in siftmap_address.variants(listing)]
        self.assertIn("alias city", labels)           # the published village is tried as the city

    def test_judicial_fetch_refuses(self):
        from foreclosure_listings.models import SourceBlocked
        from foreclosure_listings.states.ct.sources import ct_judicial
        with self.assertRaises(SourceBlocked):
            ct_judicial.fetch(None)


if __name__ == "__main__":
    unittest.main()
