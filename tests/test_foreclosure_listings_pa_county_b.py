"""PA county sheriff group B: offline tests on synthetic documents (the repo is public)."""

import datetime
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from foreclosure_listings.models import ParseContext, RawDoc, SourceFetchError  # noqa: E402
from foreclosure_listings.registry import load_adapter, load_state_pack  # noqa: E402
from foreclosure_listings.states.pa import _b_common  # noqa: E402
from foreclosure_listings.states.pa.sources import (  # noqa: E402
    chester_sheriff, delaware_sheriff, mifflin_sheriff, montour_sheriff, northampton_sheriff,
    washington_sheriff, wyoming_sheriff)

CTX = ParseContext("PA", "2026-12-06", datetime.date(2026, 12, 13))


def doc(key, kind, body, **req):
    d = RawDoc(key, kind, "https://x.test/", body if isinstance(body, bytes) else body.encode(),
               sha256="s" + str(abs(hash(body)) % 10**8))
    d.request.update(req)
    return d


def pdf_bytes(items, size=(1008, 612)):
    """One-page PDF with text at exact (x, y) positions: [(x, y, text)]."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=size)
    c.setFont("Helvetica", 9)
    for x, y, t in items:
        c.drawString(x, y, t)
    c.save()
    return buf.getvalue()


class SplitTests(unittest.TestCase):
    def test_comma_free_address_splits_on_known_city_and_zip(self):
        self.assertEqual(_b_common.split_street_city("506 JOSHUA WAY KENNETT SQUARE, PA 19348")[:3],
                         ("506 JOSHUA WAY", "KENNETT SQUARE", "19348"))

    def test_alias_is_cut_from_street_and_city(self):
        s, c, z, _ = _b_common.split_street_city(
            "214 UNION AVENUE A.K.A 214 UNION STREET COATESVILLE, PA 19320")
        self.assertEqual((s, c, z), ("214 UNION AVENUE", "COATESVILLE", "19320"))
        s, c, z, _ = _b_common.split_street_city("101 BLOSSOM WAY POTTSTOWN AKA TOWNSHIP OF NORTH COVENTRY, PA 19464")
        self.assertEqual((s, c), ("101 BLOSSOM WAY", "POTTSTOWN"))

    def test_zip_before_state_and_municipality_hint(self):
        s, c, z, _ = _b_common.split_street_city("86 MARKEL RD MALVERN 19355, PA")
        self.assertEqual((c, z), ("MALVERN", "19355"))
        s, c, z, f = _b_common.split_street_city("710 DERWIN ROAD MONROE TWP PA 18636", hints=["MONROE TWP"])
        self.assertEqual((s, c, f), ("710 DERWIN ROAD", "MONROE TWP", ""))

    def test_no_backspace_bytes_in_the_group_b_files(self):
        root = Path(_b_common.__file__).parent
        for p in [root / "_b_common.py", root / "specs_county_b.py"] + list((root / "sources").glob("*_sheriff.py")):
            self.assertNotIn(b"\x08", p.read_bytes(), p.name)

    def test_muni_city(self):
        self.assertEqual(_b_common.muni_city("UPPER DARBY TWP."), "Upper Darby")
        self.assertEqual(_b_common.muni_city("CITY OF COATESVILLE"), "Coatesville")


class PackTests(unittest.TestCase):
    def test_specs_register_and_adapters_import_and_westmoreland_is_absent(self):
        keys = {s.key: s for s in load_state_pack("PA")}
        mine = [k for k in keys if k in (
            "chester_sheriff", "delaware_sheriff", "fayette_sheriff", "mifflin_sheriff", "montour_sheriff",
            "northampton_sheriff", "washington_sheriff", "wayne_sheriff", "wyoming_sheriff")]
        self.assertEqual(len(mine), 9)
        self.assertFalse([k for k in keys if "westmoreland" in k and "sheriff" in k])
        for k in mine:
            load_adapter(keys[k])
        for k in ("fayette_sheriff", "wayne_sheriff"):
            self.assertFalse(keys[k].enabled)
            self.assertTrue(keys[k].blocked_reason)


HEAD = ("<tr><th>Sale Number</th><th>Case Number</th><th>Case Title</th><th>Property Address</th>"
        "<th>Township</th><th>Plaintiff Attorney</th><th>Attorney Phone</th><th>Sale Status</th>"
        "<th>Debt Amount</th><th>Purchase Amount</th><th>Date Sold</th></tr>")


def chester_row(addr="12 EXAMPLE WAY MALVERN, PA 19355", status="FOR SALE", case="2025-00001-SSH"):
    return (f"<tr><td>26-1-1</td><td>{case}</td><td>EXAMPLE BANK VS DOE, JANE</td><td>{addr}</td>"
            f"<td>TREDYFFRIN</td><td>ROE, RICHARD</td><td>(215) 555-0100</td><td>{status}</td>"
            "<td>$100,000.00</td><td></td><td></td></tr>")


def chester_page(rows, date, declared=None):
    n = len(rows) if declared is None else declared
    html = (f"<html><body>{n} Properties as of Thursday, {date}<table id='gvResult'>{HEAD}"
            f"{''.join(rows)}</table></body></html>")
    return doc("chester_sheriff", "html", html, result_page=1, sale_date=date)


class ChesterTests(unittest.TestCase):
    def test_active_row_and_statuses(self):
        d = chester_page([chester_row(), chester_row("5 TEST LN EXTON, PA 19341", "STAYED", "2025-00002-SSH"),
                          chester_row("7 TEST LN EXTON, PA 19341", "STAY PER ATTY", "2025-00003-SSH"),
                          chester_row("9 TEST LN EXTON, PA 19341", "REAL ESTATE SOLD", "2025-00004-SSH"),
                          chester_row("11 TEST LN EXTON, PA 19341", "SOMETHING NEW", "2025-00005-SSH")],
                         "2027-01-21")
        o = chester_sheriff.parse([d], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        (li,) = o.listings
        self.assertEqual((li.street, li.city, li.zip, li.county, li.sale_date),
                         ("12 EXAMPLE WAY", "MALVERN", "19355", "Chester", datetime.date(2027, 1, 21)))
        self.assertEqual(len(o.filtered), 4)
        self.assertIn("SOMETHING NEW", " ".join(o.notes))

    def test_continued_is_filtered_only_when_target_page_fetched(self):
        cont = chester_row(status="CONTINUED PER ATTORNEY TO 02/18/2027")
        a = chester_page([cont], "2027-01-21")
        b = chester_page([chester_row(case="2025-00009-SSH")], "2027-02-18")
        o = chester_sheriff.parse([a, b], CTX)
        self.assertEqual(len(o.listings), 1)
        self.assertEqual(len(o.filtered), 1)
        o2 = chester_sheriff.parse([a], CTX)
        self.assertEqual(o2.listings[0].sale_date, datetime.date(2027, 2, 18))

    def test_declared_count_mismatch_fails_the_source(self):
        o = chester_sheriff.parse([chester_page([chester_row()], "2027-01-21", declared=3)], CTX)
        self.assertTrue(o.shape_errors)

    def test_table_gone_fails_and_zero_declared_is_an_empty_date(self):
        gone = doc("chester_sheriff", "html", "<html>nothing</html>", result_page=1, sale_date="2027-01-21")
        self.assertTrue(chester_sheriff.parse([gone], CTX).shape_errors)
        zero = doc("chester_sheriff", "html", "<html>0 Properties as of Friday</html>",
                   result_page=1, sale_date="2027-02-18")
        o = chester_sheriff.parse([zero], CTX)
        self.assertEqual((o.shape_errors, o.rows_seen), ([], 0))

    def test_inserted_column_is_caught(self):
        html = chester_page([chester_row()], "2027-01-21").text.replace(
            "<th>Township</th>", "<th>New</th><th>Township</th>")
        d = doc("chester_sheriff", "html", html, result_page=1, sale_date="2027-01-21")
        self.assertTrue(chester_sheriff.parse([d], CTX).shape_errors)


def dc_items(title, anchor, muni, street, case, status=None, y=500):
    items = [(410, 577, title), (40, 551, "No."), (403, 551, "Term & No."), (212, 550, "Location"),
             (487, 551, "Name"), (705, 551, "Debt"), (809, 551, "Attorney"), (132, 550, "Sold For"),
             (40, y, anchor), (212, y, muni), (406, y, case), (487, y, "Jane Doe"), (705, y, "$100,000.00"),
             (808, y, "Example Law LLC"), (212, y - 13, street)]
    if status:
        items.append((40, y - 14, status))
    return items


class DelawareTests(unittest.TestCase):
    def parse(self, items_list, role="list1"):
        docs = [doc("delaware_sheriff", "pdf", pdf_bytes(items), result_page=1, role=role)
                for items in items_list]
        return delaware_sheriff.parse(docs, CTX)

    def test_row_reads_municipality_street_case_and_title_date(self):
        o = self.parse([dc_items("Real Estate Sale for December 18, 2026", "1.", "Upper Darby Twp.",
                                 "12 Example Road,,", "26-000001")])
        self.assertEqual(o.shape_errors, [])
        (li,) = o.listings
        self.assertEqual((li.street, li.city, li.case_number, li.county, li.sale_date),
                         ("12 Example Road", "Upper Darby", "26-000001", "Delaware", datetime.date(2026, 12, 18)))
        self.assertEqual(li.raw["city_source"], "municipality")

    def test_stayed_filtered_continued_ships_with_new_date_alias_cut(self):
        o = self.parse([
            dc_items("Continued List for December 18, 2026", "1-October2026", "Aston Twp.",
                     "5 Test Lane,", "25-000002", status="STAYED", y=500) +
            dc_items("x", "2-October2026", "Chester", "9 Test Street, A/K/A 9 Other Street,", "25-000003",
                     status="CONTINUED TO FEBRUARY 19 2027 (2/120)", y=400)[8:]])
        self.assertTrue(o.balanced)
        self.assertEqual(len(o.filtered), 1)
        (li,) = o.listings
        self.assertEqual(li.street, "9 Test Street")
        self.assertEqual(li.sale_date, datetime.date(2027, 2, 19))

    def test_title_or_header_gone_fails(self):
        o = self.parse([[(40, 500, "1."), (212, 500, "Aston"), (212, 487, "5 Test Lane")]])
        self.assertTrue(o.shape_errors)


class MontourTests(unittest.TestCase):
    def test_entries_and_dates(self):
        items = [(262, 526, "MONTOUR COUNTY SHERIFF SALES"), (60, 482, "SALE DATE TIME"),
                 (403, 482, "DOCKET ADDRESS OF PROPERTY"), (60, 467, "25-Mar-26 11:00AM EXAMPLE BANK"),
                 (272, 467, "JOHN DOE"), (399, 467, "8ED-25"), (448, 467, "10 TEST RD DANVILLE, PA"),
                 (644, 467, "$48,361.23"), (61, 434, "29-Jan-27"), (118, 434, "11:00AM  EX BANK JANE ROE"),
                 (399, 434, "19ED-25 634 EXAMPLE ST CATAWISSA, PA"), (644, 434, "$83,939.07")]
        d = doc("montour_sheriff", "pdf", pdf_bytes(items), result_page=1)
        o = montour_sheriff.parse([d], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual((o.rows_seen, len(o.listings), len(o.filtered)), (2, 1, 1))
        li = o.listings[0]
        self.assertEqual((li.street, li.city, li.case_number, li.sale_date),
                         ("634 EXAMPLE ST", "CATAWISSA", "19ED-25", datetime.date(2027, 1, 29)))

    def test_missing_title_fails(self):
        d = doc("montour_sheriff", "pdf", pdf_bytes([(60, 467, "25-Mar-26 11:00AM X")]), result_page=1)
        self.assertTrue(montour_sheriff.parse([d], CTX).shape_errors)


WY_HEAD = "Sale Date,Time,Defendant,Parcel_No,Address,Municipality,Acres,Judgement,Attorney,Status"


def wy_csv(active, completed="02/12/2026,10:00 AM,OLD,1-1,1 OLD RD TOWN PA 18657,TOWN TWP,1 ACRES,$1,X,STAYED"):
    return (f"7,,,,,,,,,\n,,,ACTIVE SALES,,,,,,\n{WY_HEAD}\n{active}\n,,,COMPLETED SALES-2026,,,,,,\n"
            f"{completed}\n")


class WyomingTests(unittest.TestCase):
    def test_active_block_only_with_parcel_and_status(self):
        rows = ('02/04/2027,10:00 AM,SMITH,08-047.0-031-00-00-00,12 TEST ROAD TUNKHANNOCK PA 18657,'
                'FORKSTON TWP,1 ACRES,"$98,000.00",EXAMPLE LAW,ACTIVE\n'
                '02/11/2027,10:00 AM,JONES,01-001 + 01-002,7 TEST STREET DALTON PA 18414,OVERFIELD TWP,'
                '1 ACRES,"$1.00",EXAMPLE LAW,STAYED')
        o = wyoming_sheriff.parse([doc("wyoming_sheriff", "text", wy_csv(rows), result_page=1)], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual((o.rows_seen, len(o.listings), len(o.filtered)), (2, 1, 1))
        li = o.listings[0]
        self.assertEqual((li.street, li.city, li.zip, li.raw["parcel_id"]),
                         ("12 TEST ROAD", "TUNKHANNOCK", "18657", "08-047.0-031-00-00-00"))

    def test_empty_active_block_is_read_not_failed(self):
        o = wyoming_sheriff.parse([doc("wyoming_sheriff", "text", wy_csv(""), result_page=1)], CTX)
        self.assertEqual((o.shape_errors, o.rows_seen), ([], 0))

    def test_missing_marker_or_changed_header_fails(self):
        bad = wy_csv("").replace("ACTIVE SALES", "SOMETHING")
        self.assertTrue(wyoming_sheriff.parse([doc("wyoming_sheriff", "text", bad, result_page=1)], CTX).shape_errors)
        bad = wy_csv("").replace("Municipality", "City")
        self.assertTrue(wyoming_sheriff.parse([doc("wyoming_sheriff", "text", bad, result_page=1)], CTX).shape_errors)


def wa_pdf(blocks):
    """One-page PDF of the handbill text (each line on its own y)."""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 3000))
    c.setFont("Helvetica", 8)
    y = 2950
    for b in blocks:
        for line in b.splitlines():
            c.drawString(40, y, line)
            y -= 11
        y -= 30
    c.save()
    return buf.getvalue()


def wa_block(addr="12 EXAMPLE STREET, CANONSBURG, PA 15317", tail="", case="2026-100"):
    return (f"WRIT OF EXECUTION - MORTGAGE FORECLOSURE {case} filed in COMMON\n"
            "PLEAS of Washington County. ALL SALES WILL BE HELD ONLINE\n"
            "This public sale will be held at 10:00 A.M. on JAN 8, 2027:\n"
            "EXAMPLE BANK\nvs\nJANE DOE\nJUDGEMENT: $90,180.31\n"
            "LOCATION: Commonwealth of Pennsylvania, Washington County, Example Borough;\n"
            f"ADDRESS: {addr}\nTAX #: 080-020-00-06-0007-00\nIMPROVEMENTS: Residential Dwelling\n"
            f"ATTORNEY: EXAMPLE LAW PC, (215) 555-0100\n{tail}\n"
            "A schedule of distribution will be filed by the Sheriff.")


class WashingtonTests(unittest.TestCase):
    def test_blocks_dates_status_and_parcel(self):
        pdf = wa_pdf([wa_block(), wa_block("7 TEST LANE, WASHINGTON, PA 15301", "CONTINUED -\nFEB 5, 2027", "2026-101"),
                      wa_block("9 TEST LANE, WASHINGTON, PA 15301", "STAYED", "2026-102")])
        o = washington_sheriff.parse([doc("washington_sheriff", "pdf", pdf, result_page=1)], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual((o.rows_seen, len(o.listings), len(o.filtered)), (3, 2, 1))
        a, b = o.listings
        self.assertEqual((a.street, a.city, a.zip, a.case_number, a.sale_date, a.raw["parcel_id"]),
                         ("12 EXAMPLE STREET", "CANONSBURG", "15317", "2026-100", datetime.date(2027, 1, 8),
                          "080-020-00-06-0007-00"))
        self.assertEqual(b.sale_date, datetime.date(2027, 2, 5))

    def test_no_blocks_fails(self):
        o = washington_sheriff.parse([doc("washington_sheriff", "pdf", wa_pdf(["nothing here"]), result_page=1)], CTX)
        self.assertTrue(o.shape_errors)


NOR_KEYS = {"DocketNumber": "C-0048-CV-2025-00001", "CaseTitle": "BANK VS DOE", "SaleNumber": 1,
            "ParcelNumber": "N7NW4C%206%2011%20%200204", "SaleAddress": "12 EXAMPLE ST",
            "Town": "BETHLEHEM CITY", "Disposition": "CURRENT", "TextMonth": None, "DebtAmount": 1.0}


def nor_doc(items, date):
    return doc("northampton_sheriff", "json", json.dumps(items), result_page=1, sale_date=date)


class NorthamptonTests(unittest.TestCase):
    def test_dispositions_and_fields(self):
        items = [dict(NOR_KEYS),
                 dict(NOR_KEYS, DocketNumber="2", SaleAddress="5 EXAMPLE ST", Disposition="STAYED"),
                 dict(NOR_KEYS, DocketNumber="3", SaleAddress="7 EXAMPLE ST", Disposition="CONTINUED TO",
                      TextMonth="2027-02-05T00:00:00"),
                 dict(NOR_KEYS, DocketNumber="4", SaleAddress="WINTER ST"),
                 dict(NOR_KEYS, DocketNumber="5", SaleAddress="SOUTH SPRUCE ST, A/K/A 55 SOUTH SPRUCE ST")]
        filler = [dict(NOR_KEYS, DocketNumber=f"F{n}", SaleAddress=f"{100 + n} FILLER AVE")
                  for n in range(12)]
        o = northampton_sheriff.parse([nor_doc(items + filler, "2027-01-08"), nor_doc([], "2027-02-05")], CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertTrue(o.balanced)
        streets = sorted(l.street for l in o.listings if "FILLER" not in l.street)
        self.assertEqual(streets, ["12 EXAMPLE ST", "55 SOUTH SPRUCE ST"])
        li = next(l for l in o.listings if l.street == "12 EXAMPLE ST")
        self.assertEqual((li.city, li.zip, li.raw["parcel_id"], li.county),
                         ("Bethlehem", "", "N7NW4C 6 11 0204", "Northampton"))
        reasons = " ".join(l.filter_reason for l in o.filtered)
        self.assertIn("stayed", reasons)
        self.assertIn("listed on that date's page", reasons)
        self.assertIn("no house number", reasons)

    def test_continued_to_unfetched_date_ships_with_it(self):
        items = [dict(NOR_KEYS, Disposition="CONTINUED TO", TextMonth="2027-03-05T00:00:00")]
        o = northampton_sheriff.parse([nor_doc(items, "2027-01-08")], CTX)
        self.assertEqual(o.listings[0].sale_date, datetime.date(2027, 3, 5))

    def test_missing_key_fails(self):
        bad = dict(NOR_KEYS)
        del bad["Disposition"]
        self.assertTrue(northampton_sheriff.parse([nor_doc([bad], "2027-01-08")], CTX).shape_errors)


MIF_PAGE = """<html><div class="listing-widget-wrapper"><div class="original-data">
<div class="data-row row"><div class="col"><a href="/getmedia/a/Doe-1-2026">Doe 1-2026
<span class="sr-only">(opens in a new window)</span></a></div>
<div class="col"><em><strong>Date:</strong>&nbsp; Wednesday, January 20, 2027<br/><strong>Time:</strong> 10:15 AM</em></div></div>
<div class="data-row row"><div class="col"><a href="/getmedia/b/Roe-2-2026">Roe 2-2026</a></div>
<div class="col"><em><strong>Date:</strong>&nbsp; Postponed Until Wednesday, March 3, 2027<br/></em></div></div>
</div></div></html>"""


def mif_notice(addr):
    return pdf_bytes([(40, 700, "SHERIFF'S SALE"), (40, 680, "No. 1-2026"),
                      (40, 660, f"PROPERTY ADDRESS: {addr}"), (40, 640, "UPI / TAX PARCEL NUMBER: 15 ,12-0108A-,000"),
                      (40, 620, "Seized and taken into execution")], size=(612, 792))


class MifflinTests(unittest.TestCase):
    def docs(self):
        page = doc("mifflin_sheriff", "html", MIF_PAGE, result_page=1)
        n1 = doc("mifflin_sheriff", "pdf", mif_notice("10 Example Road, McClure, PA 17841"),
                 role="notice", href="/getmedia/a/Doe-1-2026")
        n2 = doc("mifflin_sheriff", "pdf", mif_notice("5 Test St, Lewistown, PA 17044"),
                 role="notice", href="/getmedia/b/Roe-2-2026")
        return [page, n1, n2]

    def test_page_date_wins_and_postponed_ships_new_date(self):
        o = mifflin_sheriff.parse(self.docs(), CTX)
        self.assertEqual(o.shape_errors, [])
        self.assertEqual(len(o.listings), 2)
        a, b = o.listings
        self.assertEqual((a.street, a.city, a.zip, a.case_number, a.sale_date, a.raw["parcel_id"]),
                         ("10 Example Road", "McClure", "17841", "1-2026", datetime.date(2027, 1, 20),
                          "15 ,12-0108A-,000"))
        self.assertEqual(b.sale_date, datetime.date(2027, 3, 3))

    def test_missing_notice_is_a_reject_and_missing_widget_fails(self):
        o = mifflin_sheriff.parse(self.docs()[:2], CTX)
        self.assertTrue(o.balanced)
        self.assertEqual(len(o.rejects), 1)
        page = doc("mifflin_sheriff", "html", "<html></html>", result_page=1)
        self.assertTrue(mifflin_sheriff.parse([page], CTX).shape_errors)


class PinnedIntermediateTests(unittest.TestCase):
    class _Resp:
        content = b"-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"

        def raise_for_status(self):
            pass

    class _Session:
        def get(self, url, timeout=0):
            return PinnedIntermediateTests._Resp()

        def mount(self, *a):
            raise AssertionError("must not mount an unverified certificate")

    def test_wrong_certificate_is_refused_before_anything_is_trusted(self):
        # The bytes are not even a certificate, and certainly not the pinned one: either way it
        # must fail loudly and mount nothing.
        with self.assertRaises(Exception):
            _b_common.mount_pinned_intermediate(self._Session(), "https://x.test/", "http://ca.test/x.crt",
                                                "0" * 64)

    def test_download_failure_is_a_fetch_error(self):
        class Boom:
            def get(self, *a, **k):
                raise OSError("down")

        with self.assertRaises(SourceFetchError):
            _b_common.mount_pinned_intermediate(Boom(), "https://x.test/", "http://ca.test/x.crt", "0" * 64)


if __name__ == "__main__":
    unittest.main()
