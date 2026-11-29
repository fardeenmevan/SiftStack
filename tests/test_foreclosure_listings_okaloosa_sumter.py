"""Okaloosa (Bid4Assets) and Sumter (clerk cards) parsers. Synthetic fixtures, no network."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from foreclosure_listings.models import ParseContext, RawDoc  # noqa: E402
from foreclosure_listings.states.fl.sources import okaloosa as ok  # noqa: E402
from foreclosure_listings.states.fl.sources import sumter as su  # noqa: E402
from foreclosure_listings.states.fl.sources import sumter_tax_deeds as td  # noqa: E402

CTX = ParseContext(state="FL", run_date="2026-11-29", window_start=date(2026, 12, 5))


def doc(text, role, **req):
    import hashlib
    body = text.encode()
    return RawDoc(source_key="t", kind="html", url="u", body=body,
                  sha256=hashlib.sha256(body).hexdigest(), request={"role": role, **req})


# ── Okaloosa: the Location block cleaner ───────────────────────────────


def loc_html(*lines, parcel=""):
    cell = "<br>".join(lines)
    return (f"<table><tr><td><strong>Location:</strong></td><td>{cell}</td></tr></table>"
            f"<p>Parcel ID {parcel} Legal Description X</p>")


def test_okaloosa_plain_location():
    r = ok.read_location(loc_html("2869 SHOFFNER AVE,", "CRESTVIEW, FL 32539"))
    assert (r["street"], r["city"], r["zip"]) == ("2869 Shoffner Ave", "CRESTVIEW", "32539")


def test_okaloosa_city_glued_to_street_with_junk_second_line():
    r = ok.read_location(loc_html("100 Gulf Shore Drive, #104, Destin, FL", "#104, FL 32541"))
    assert r["street"].startswith("100 Gulf Shore Drive") and r["city"] == "Destin" and r["zip"] == "32541"
    assert r["unit"] == "104" or "104" in r["street"]


def test_okaloosa_no_address_published_is_not_guessed():
    r = ok.read_location(loc_html("FL"))
    assert not r["street"] and "no address published" in r["why"]


def test_okaloosa_missing_location_block():
    r = ok.read_location("<html><body>nothing</body></html>")
    assert not r["street"] and "Location" in r["why"]


def test_okaloosa_manual_case_match_ignores_punctuation_and_case():
    assert ok._norm_case("2025-CA-001340-F") == ok._norm_case("2025ca001340f")
    rows = ok.load_manual(b"case_number,street,city,zip,parcel\n2025CA001340F,205 Manring Dr,FWB,32547,1\nX,,Y,1,2\n")
    assert list(rows) == ["2025CA001340F"]            # the street-less row is skipped


# ── Sumter ─────────────────────────────────────────────────────────────


def card(status, date_s, case, parties, addr=None, judgment="$1.00"):
    a = (f'<div class="w-full"><label class="table-label">Address</label>'
         f'<a class="content-link" href="x">{addr}</a></div>') if addr else ""
    return f"""<div class="even:bg-gray-100"><div class="w-full grid md:grid-cols-3">
      <div class="w-full"><label class="table-label">Status</label><strong class="uppercase">{status}</strong></div>
      <div class="w-full"><label class="table-label">Sale Date</label><strong>{date_s}</strong></div>
      <div class="w-full"><label class="table-label">Case Number</label><strong>{case}</strong></div>
      <div class="w-full"><label class="table-label">Judgement Amount</label><strong>{judgment}</strong></div>
      <div class="w-full"><label class="table-label">Parties</label><strong>{parties}</strong></div>
      {a}</div></div>"""


PAGE = ("<html><body><h1>Foreclosure Sales</h1><p>Sales will be held and scheduled to be auctioned at 10:00am "
        "at the Sumter County Courthouse - Historic Wing</p>"
        + card("scheduled", "12/10/2026", "2025-CA-000001", "A BANK -VS- JOHN DOE", "42 ROBIN RD, WILDWOOD, FL 34785")
        + card("cancelled", "12/10/2026", "2025-CC-000002", "X -VS- Y")
        + card("scheduled", "12/17/2026", "2025-CA-000003", "B -VS- C", "1258 NILES COURT THE VILLAGES FL  32162")
        + card("scheduled", "11/12/2026", "2025-CA-000004", "D -VS- E", "1 OLD ST, BUSHNELL, FL 33513")
        + "</body></html>")


def test_sumter_address_splits():
    assert su.split_address("42 ROBIN RD, WILDWOOD, FL 34785") == ("42 ROBIN RD", "WILDWOOD", "34785")
    assert su.split_address("1258 NILES COURT THE VILLAGES FL  32162") == ("1258 NILES COURT", "THE VILLAGES", "32162")
    assert su.split_address("9252 CR 647S BUSHNELL FL  33513") == ("9252 CR 647S", "BUSHNELL", "33513")
    assert su.split_address("7 MYSTERY RD NOWHEREVILLE FL 33513")[1] == ""      # city unknown: left empty, never invented
    assert su.split_address("") == ("", "", "")


def test_sumter_parse_buckets_every_card():
    out = su.parse([doc(PAGE, "page")], CTX)
    assert not out.shape_errors and out.rows_seen == 4
    kept = {l.case_number: l for l in out.listings}
    assert set(kept) == {"2025-CA-000001", "2025-CA-000003"}
    assert kept["2025-CA-000001"].street == "42 Robin Rd" and kept["2025-CA-000001"].city == "Wildwood"
    assert kept["2025-CA-000001"].zip == "34785" and kept["2025-CA-000001"].sale_time == "10:00AM"
    assert kept["2025-CA-000003"].city == "The Villages"
    reasons = {l.case_number: l.filter_reason for l in out.filtered}
    assert "cancelled" in reasons["2025-CC-000002"]
    assert "2025-CA-000004" in reasons          # outside the window: filtered by the shared router
    assert out.rows_seen == len(out.listings) + len(out.filtered) + len(out.rejects)


def test_sumter_lost_label_fails_the_shape_check():
    bad = PAGE.replace("Case Number", "Docket")
    out = su.parse([doc(bad, "page")], CTX)
    assert out.shape_errors and not out.listings


def test_sumter_page_with_no_cards_is_a_shape_error():
    out = su.parse([doc("<html><body><h1>Oops</h1></body></html>", "page")], CTX)
    assert out.shape_errors


def test_okaloosa_case_caption_that_starts_with_digits_is_not_a_street():
    r = ok.read_location(loc_html("21st MORTGAGE CORPORATION vs. PATTERSON, MICHAEL SHAWN et al",
                                  "CRESTVIEW, FL 32536"))
    assert not r["street"] and "no address published" in r["why"]
    assert ok._is_street("100 1st St") and ok._is_street("4000 GULF TERRACE")
    assert not ok._is_street("21st MORTGAGE CORPORATION") and not ok._is_street("FL")


def test_okaloosa_all_caps_street_is_title_cased():
    r = ok.read_location(loc_html("3509 MELUS CT,,", "CRESTVIEW, FL 32539"))
    assert r["street"] == "3509 Melus Ct"


def test_sumter_one_comma_after_the_city():
    assert su.split_address("2441 SCHOENFELDT STREET THE VILLAGES, FL  32163") ==         ("2441 SCHOENFELDT STREET", "THE VILLAGES", "32163")
    assert su.split_address("42 ROBIN RD, WILDWOOD, FL 34785") == ("42 ROBIN RD", "WILDWOOD", "34785")


def test_sumter_the_vlgs_is_the_villages():
    assert su.split_address("2441 SCHOENFELDT STREET THE Vlgs FL 32163") == \
        ("2441 SCHOENFELDT STREET", "THE VILLAGES", "32163")


# ── Sumter tax deeds (JSON embedded in a Vue component) ───────────────


def td_page(sales):
    import html
    import json
    attr = html.escape(json.dumps(sales), quote=True)
    return (f'<html><body><h1>Tax Deed Sales</h1><div><tax-deed-sales :taxdeeds="{attr}" :other="1">'
            f"</tax-deed-sales></div></body></html>")


def sale(cert, parcel, owner="DODD, KEITH A", status="scheduled", iso="2027-01-07"):
    return {"cert": cert, "file": "5078", "parcel": parcel, "owner": owner, "status": status,
            "iso_sale_date": iso, "formatted_sale_date": "01/07/2027", "opening_bid": "29687.53",
            "cert_holder": "FIG 20, LLC", "link": f"https://www.sumterclerk.com/taxdeeds/x-{cert}/",
            "notes": "DATE: JANUARY 7, 2027, AT 11:00 A.M. \r\n \r\nLOCATION: SUMTER COUNTY OFFICIAL RECORD "
                     "OFFICE LOCATED AT 316 E ANDERSON AVE BUSHNELL FL 33513\r\n\r\nTHE HIGH BIDDER MUST POST"}


def test_tax_deeds_read_embedded_json_and_ship_streetless_with_a_parcel():
    out = td.parse([doc(td_page([sale("966", "J23-075"), sale("838", "G29A334", owner="GRIFFITH, TOMMY")]),
                        "page")], CTX)
    assert not out.shape_errors and out.rows_seen == 2 and len(out.listings) == 2
    l = out.listings[0]
    assert l.street == "" and l.raw["parcel_id"] == "J23-075" and l.raw["needs_apn_lookup"] is True
    assert l.sale_type == "Tax Deed Sale" and l.sale_time == "11:00 AM"
    assert l.listing_url == td.URL and "/x-966" not in l.listing_url and l.case_number == "File 5078 Cert 966"
    assert "Official Record" in l.place_of_sale
    assert out.rows_seen == len(out.listings) + len(out.filtered) + len(out.rejects)


def test_tax_deeds_html_entity_in_owner_is_decoded():
    out = td.parse([doc(td_page([sale("552", "F32U009", owner="HARDY, TIMOTHY L JR &amp; RACHAL L")]),
                        "page")], CTX)
    assert out.listings[0].raw["owner"] == "HARDY, TIMOTHY L JR & RACHAL L"


def test_tax_deeds_empty_array_is_an_honest_empty():
    out = td.parse([doc(td_page([]), "page")], CTX)
    assert not out.shape_errors and out.rows_seen == 0 and not out.listings


def test_tax_deeds_missing_component_is_a_failure_not_an_empty_month():
    out = td.parse([doc("<html><body><h1>Tax Deed Sales</h1></body></html>", "page")], CTX)
    assert out.shape_errors and "component" in out.shape_errors[0]


def test_tax_deeds_lost_field_fails_the_shape_check():
    bad = sale("1", "A1")
    del bad["parcel"]
    out = td.parse([doc(td_page([bad]), "page")], CTX)
    assert out.shape_errors


def test_tax_deeds_manual_parcel_address_is_applied_and_streetless_ones_still_go_to_siftmap():
    page = td_page([sale("838", "G29A334", owner="GRIFFITH, TOMMY"), sale("1", "J23-075")])
    manual = doc("parcel,street,city,zip\nG29A334,4330 NE 43rd St,Wildwood,34785\n", "manual")
    out = td.parse([doc(page, "page"), manual], CTX)
    by = {l.raw["parcel_id"]: l for l in out.listings}
    assert by["G29A334"].street == "4330 NE 43rd St" and by["G29A334"].city == "Wildwood"
    assert by["G29A334"].zip == "34785" and not by["G29A334"].raw.get("needs_apn_lookup")
    assert "operator-confirmed" in by["G29A334"].raw["matched_by"]
    assert by["J23-075"].street == "" and by["J23-075"].raw["needs_apn_lookup"] is True


def test_tax_deeds_manual_parcel_match_ignores_dashes_and_case():
    assert td._norm_parcel("g29-a334") == td._norm_parcel("G29A334")
    assert list(td.load_manual(b"parcel,street,city,zip\nF01-115,,X,1\n")) == []   # no street: skipped


def test_tax_deeds_cancelled_and_past_sales_are_filtered_not_shipped():
    out = td.parse([doc(td_page([sale("1", "A1", status="cancelled"), sale("2", "B2", iso="2026-11-12"),
                                 sale("3", "C3")]), "page")], CTX)
    assert [l.raw["cert"] for l in out.listings] == ["3"] and len(out.filtered) == 2


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)} tests passed")
