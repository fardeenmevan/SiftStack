"""Lake County clerk source: calendar reading, defendant -> owner matching, covered cases. No network."""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from foreclosure_listings import snapshots  # noqa: E402
from foreclosure_listings.models import ParseContext  # noqa: E402
from foreclosure_listings.states.fl.sources import lake_clerk as lk  # noqa: E402

LEGEND = "Foreclosure Sales (F) = Case Number - Plaintiff vs Defendant(s)"


def item(day, label, link_id, typ="Foreclosure", cls="pscalendar-foreclosure", extra=""):
    return f'''<div class="event_item">
<div class="event_time" style="width:115px;">
{day}<br />
11:00 AM	 -   11:30 AM
</div>
<div class="event_type" style="margin-left: 15px;width:85px;" >
{typ}
</div>
<div style="margin-left: 220px; font-size:smaller;">
<strong><a href="/sale_details.aspx?id={link_id}">
<span class='{cls}'>{label}</span></a></strong> &nbsp;
{extra}
<br />
Lake County Courthouse, Lobby
</div>
<div style="clear: both;"></div>
</div>
<div class="event_separator"></div>'''


def page(*items):
    return "<html><body>" + LEGEND + "".join(items) + "</body></html>"


CANCEL = "<span class='pscalendar-red'>Canceled Order</span>"


def party(last, first="", kind="Defendant"):
    return {"partyType": kind, "lastName": last, "firstName": first,
            "fullName": f"{last}, {first}" if first else last}


def row(parcel, owner, addr="1 MAIN ST", uc="001", area="1500", yr="1990", hmstd="25000",
        own_addr=None, city="CLERMONT", zip_="34711"):
    return {"PARCEL_ID": parcel, "DOR_UC": uc, "OWN_NAME": owner, "OWN_ADDR1": own_addr or addr,
            "PHY_ADDR1": addr, "PHY_ADDR2": "", "PHY_CITY": city, "PHY_ZIPCD": zip_,
            "TOT_LVG_AREA": area, "ACT_YR_BLT": yr, "NO_RES_UNTS": "1", "EXMPT_01": hmstd, "JV_HMSTD": hmstd}


# ── the calendar ────────────────────────────────────────────────────────


def test_year_comes_from_the_weekday():
    run = date(2026, 12, 4)
    assert lk.infer_date("Tue", 12, 8, run) == date(2026, 12, 8)
    assert lk.infer_date("Tue", 1, 5, run) == date(2027, 1, 5)     # the next January, not 2021 or 2032
    assert lk.infer_date("Tue", 3, 2, run) == date(2027, 3, 2)


def test_a_weekday_that_fits_no_year_raises():
    try:
        lk.infer_date("Mon", 12, 8, date(2026, 12, 4))   # 12/8 is never a Monday in range
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_calendar_items_are_read_with_status_and_link():
    html = page(
        item("Tue, 12/8", "2024CA000186: PENNYMAC LOAN SERVICES LLC vs NATALIA NATAL ET AL", 20584),
        item("Tue, 12/8", "2025CA001729: U.S. BANK NATIONAL ASSOCIATION  vs TIFFANY MONIQUE CARTWRIGHT, ET AL",
             20672, cls="pscalendar-cancelled", extra=CANCEL))
    rows = lk.parse_calendar(html, date(2026, 12, 4))
    assert [r["case"] for r in rows] == ["2024CA000186", "2025CA001729"]
    assert rows[0]["date"] == "2026-12-08" and rows[0]["start"] == "11:00 AM"
    assert rows[0]["plaintiff"] == "PENNYMAC LOAN SERVICES LLC"
    assert rows[0]["defendants_text"] == "NATALIA NATAL ET AL"
    assert not rows[0]["cancelled"] and rows[1]["cancelled"]
    assert rows[1]["cancel_reason"] == "Canceled Order"
    assert rows[0]["url"].endswith("/sale_details.aspx?id=20584")


def test_an_unreadable_item_is_an_error_not_a_gap():
    bad = page(item("Tue, 12/8", "no case number here", 1))
    try:
        lk.parse_calendar(bad, date(2026, 12, 4))
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_case_number_normalisation_matches_showcase_form():
    assert lk._norm_case("35-2025-CA-002898-AXXX-01") == "2025CA002898"
    assert lk._norm_case("35-2025-CC-005329-AXXX-01") == "2025CC005329"


# ── defendants and owners ───────────────────────────────────────────────


def test_aka_and_trust_words_do_not_break_a_person():
    kind, key = lk.classify_party(party("CALDERON AKA LUIS CALDERON", "LUIS"))
    assert kind == "person" and key[:2] == (("CALDERON",), "LUIS")
    assert lk.party_matches(kind, key, "CALDERON LUIS E & KEILA")


def test_lenders_associations_and_unknowns_are_never_owners():
    for name in ("UNKNOWN SPOUSE OF JOHN SMITH", "BELLA COLLINA PROPERTY OWNERS ASSOCIATION INC",
                 "WELLS FARGO BANK NA", "UNITED STATES OF AMERICA", "LAKE COUNTY", "UNKNOWN TENANT 1",
                 "MORTGAGE ELECTRONIC REGISTRATION SYSTEMS INC"):
        assert lk.classify_party(party(name)) == (None, ""), name


def test_a_trustee_defendant_still_matches_the_trust_owner():
    kind, key = lk.classify_party(party("TITE", "DIANE", ))
    assert lk.party_matches(kind, key, "DIANE L TITE TRUST")
    assert lk.party_matches(kind, key, "TITE DIANE L  LIFE ESTATE")


def test_spouse_with_a_different_surname_on_the_owner_line():
    kind, key = lk.classify_party(party("BISHOP", "TIFFANY"))
    assert lk.party_matches(kind, key, "BISHOP RILEY & TIFFANY")
    assert not lk.party_matches(kind, key, "BISHOP RILEY & TIMOTHY")
    assert not lk.party_matches(kind, key, "BISHOPS TIFFANY")


def test_a_first_name_clipped_at_thirty_characters_still_matches():
    owner = "ANGEVINE JAMES L AND JACQUELIN"          # exactly 30: the roll truncates here
    assert len(owner) == 30
    kind, key = lk.classify_party(party("ANGEVINE", "JACQUELINE"))
    assert lk.party_matches(kind, key, owner)
    short = "ANGEVINE JAMES AND JACQUELIN"             # a short line is not clipped
    assert not lk.party_matches(kind, key, short)


def test_entity_matches_ignoring_llc_punctuation():
    kind, key = lk.classify_party(party("SUNRISE HOLDINGS L.L.C."))
    assert kind == "entity" and lk.party_matches(kind, key, "SUNRISE HOLDINGS LLC")
    assert not lk.party_matches(kind, key, "SUNRISE HOLDINGS 2 LLC")


# ── choosing the parcel ─────────────────────────────────────────────────


def test_land_only_parcels_are_dropped():
    ps = [party("NATAL", "NATALIA")]
    out = lk.resolve_case(ps, [row("1", "NATAL NATALIA", uc="000", area="0", yr="0")])
    assert out["status"] == "unresolved" and "land" in out["reason"]


def test_two_defendants_on_one_parcel_beat_a_namesake():
    ps = [party("NASH", "KEVIN"), party("NASH", "MEGAN")]
    roll = [row("A", "NASH KEVIN & MEGAN", addr="10 OAK ST"), row("B", "NASH KEVIN", addr="99 ELM ST")]
    out = lk.resolve_case(ps, roll)
    assert out["status"] == "addressed" and out["parcel"] == "A"
    assert out["street"] == "10 Oak St" and out["matched_defendants"] == 2
    assert out["zip"] == "34711" and out["city"] == "Clermont"


def test_equal_candidates_are_ambiguous_and_listed_not_guessed():
    ps = [party("SMITH", "JOHN")]
    roll = [row("A", "SMITH JOHN", addr="1 A ST", own_addr="PO BOX 1"),
            row("B", "SMITH JOHN", addr="2 B ST", own_addr="PO BOX 2")]
    out = lk.resolve_case(ps, roll)
    assert out["status"] == "unresolved" and "ambiguous" in out["reason"]
    assert {c["parcel"] for c in out["candidates"]} == {"A", "B"}


def test_the_case_type_breaks_a_tie_toward_the_matching_homestead_status():
    ps = [party("SMITH", "JOHN")]
    roll = [row("H", "SMITH JOHN", addr="1 A ST", own_addr="PO BOX 1", hmstd="25000"),
            row("N", "SMITH JOHN", addr="2 B ST", own_addr="PO BOX 2", hmstd="")]
    assert lk.resolve_case(ps, roll, "Homestead Residential Foreclosure $50,001-$249,999")["parcel"] == "H"
    assert lk.resolve_case(ps, roll, "Non-homestead Residential Foreclosure $50,001-$249,999")["parcel"] == "N"


def test_owner_living_there_breaks_the_remaining_tie():
    ps = [party("SMITH", "JOHN")]
    roll = [row("A", "SMITH JOHN", addr="1 A ST", own_addr="1 A ST"),
            row("B", "SMITH JOHN", addr="2 B ST", own_addr="PO BOX 2")]
    assert lk.resolve_case(ps, roll)["parcel"] == "A"


def test_one_name_not_living_there_warns():
    ps = [party("SMITH", "JOHN")]
    out = lk.resolve_case(ps, [row("B", "SMITH JOHN", addr="2 B ST", own_addr="PO BOX 2")])
    assert out["status"] == "addressed" and any("ONE defendant" in w for w in out["warnings"])


def test_middle_initial_and_suffix_pick_the_right_namesake():
    ps = [{"partyType": "Defendant", "lastName": "GREGORY", "firstName": "JAMES", "middleName": "CARL",
           "fullName": "GREGORY, JAMES CARL"}]
    roll = [row("M", "GREGORY JAMES M III & PAULA M", addr="41303 BURTON LN", own_addr="PO BOX 1"),
            row("C", "GREGORY JAMES C", addr="41000 POSEY DR", own_addr="PO BOX 2")]
    out = lk.resolve_case(ps, roll)
    assert out["status"] == "addressed" and out["parcel"] == "C"
    sr = [{"partyType": "Defendant", "lastName": "WATKINS SR", "firstName": "JAMES", "middleName": "A",
           "fullName": "WATKINS SR, JAMES A"}]
    roll2 = [row("X", "WATKINS JAMES R & DANIELLE L", addr="1 A ST", own_addr="PO BOX 1"),
             row("Y", "WATKINS JAMES A SR", addr="2 B ST", own_addr="PO BOX 2")]
    assert lk.resolve_case(sr, roll2)["parcel"] == "Y"


def test_a_lone_match_with_a_conflicting_middle_initial_ships_with_a_warning():
    ps = [{"partyType": "Defendant", "lastName": "GREGORY", "firstName": "JAMES", "middleName": "CARL",
           "fullName": "GREGORY, JAMES CARL"}]
    out = lk.resolve_case(ps, [row("M", "GREGORY JAMES M", addr="1 A ST", own_addr="1 A ST")])
    assert out["status"] == "addressed" and any("middle name" in w for w in out["warnings"])


def test_case_type_guard_keeps_hoa_liens_and_drops_unrelated_suits():
    for ok in ("Homestead Residential Foreclosure $50,001-$249,999", "Other Real Property Actions $0 - $50,000",
               "Non-homestead Residential Foreclosure $250,000 or More"):
        assert lk._SALE_CASE_RX.search(ok), ok
    assert not lk._SALE_CASE_RX.search("Negligence-Premises Liability Commercial")


def test_a_case_with_only_lender_defendants_says_why():
    out = lk.resolve_case([party("WELLS FARGO BANK NA")], [])
    assert out["status"] == "unresolved" and "could own" in out["reason"]


def test_no_owner_match_says_why():
    out = lk.resolve_case([party("NOBODY", "HERE")], [row("A", "SMITH JOHN")])
    assert out["status"] == "unresolved" and "no parcel" in out["reason"]


# ── parse: covered, cancelled, duplicates, accounting ───────────────────


def _docs(items, resolved, covered=None, run="2026-12-04"):
    cal = snapshots.make_doc("lake_clerk", "html", lk.CALENDAR, page(*items).encode(), seq=0, transport="http")
    cal.request["role"] = "calendar"
    res = snapshots.make_doc("lake_clerk", "json", lk.SHOWCASE, json.dumps(resolved).encode(), seq=1,
                             transport="http")
    res.request["role"] = "resolved"
    cov = snapshots.make_doc("lake_clerk", "json", "file://c", json.dumps(covered or {}).encode(), seq=2,
                             transport="http")
    cov.request["role"] = "covered"
    return [cal, res, cov]


def _ok(street="10 Oak St", parcel="A"):
    return {"resolved_on": "2026-12-04", "plaintiff": "BANK", "defendants": ["X"], "case_type": "",
            "result": {"status": "addressed", "source": "auto", "street": street, "unit": "", "city": "Clermont",
                       "zip": "34711", "parcel": parcel, "owner": "X", "use": "001", "matched_defendants": 2,
                       "owner_occupied": True, "warnings": [], "reason": "", "candidates": []}}


def _parse(items, resolved, covered=None, window=date(2026, 12, 4)):
    ctx = ParseContext(state="FL", run_date="2026-12-04", window_start=window)
    return lk.parse(_docs(items, resolved, covered), ctx)


def test_a_live_case_ships_with_the_clerks_own_link():
    out = _parse([item("Tue, 12/8", "2024CA000186: PENNYMAC vs NATALIA NATAL ET AL", 20584)],
                 {"2024CA000186": _ok()})
    assert len(out.listings) == 1 and not out.shape_errors
    l = out.listings[0]
    assert (l.street, l.city, l.zip, l.state) == ("10 Oak St", "Clermont", "34711", "FL")
    assert l.sale_date == date(2026, 12, 8) and l.sale_time == "11:00 AM ET"
    assert l.listing_url.endswith("sale_details.aspx?id=20584") and l.raw["parcel_id"] == "A"


def test_cancelled_and_reset_case_ships_only_the_live_row():
    items = [item("Tue, 12/8", "2025CA002386: CROSSCOUNTRY vs ZACHARY CUENCA ET AL", 1,
                  cls="pscalendar-cancelled", extra=CANCEL),
             item("Tue, 2/23", "2025CA002386: CROSSCOUNTRY vs ZACHARY CUENCA ET AL", 2)]
    out = _parse(items, {"2025CA002386": _ok()})
    assert len(out.listings) == 1 and out.listings[0].sale_date == date(2027, 2, 23)
    assert len(out.filtered) == 1 and "canceled order" in out.filtered[0].filter_reason.lower()


def test_covered_sale_is_not_shipped_but_a_new_date_is():
    items = [item("Tue, 12/8", "2024CA000186: PENNYMAC vs NATALIA NATAL ET AL", 1),
             item("Tue, 1/5", "2024CA000186: PENNYMAC vs NATALIA NATAL ET AL", 2)]
    out = _parse(items, {"2024CA000186": _ok()}, covered={"2024CA000186": ["2026-12-08"]})
    assert [l.sale_date for l in out.listings] == [date(2027, 1, 5)]
    assert any("handled by hand" in f.filter_reason for f in out.filtered)


def test_unresolved_and_ambiguous_are_filtered_with_the_reason():
    bad = {"resolved_on": "2026-12-04", "plaintiff": "B", "defendants": [], "case_type": "",
           "result": {"status": "unresolved", "source": "auto", "candidates": [], "warnings": [],
                      "reason": "no parcel on the county tax roll has an owner matching any defendant"}}
    out = _parse([item("Tue, 12/8", "2024CA000186: PENNYMAC vs NATALIA NATAL ET AL", 1)],
                 {"2024CA000186": bad})
    assert not out.listings and "no parcel" in out.filtered[0].filter_reason


def test_sale_before_the_window_is_filtered():
    out = _parse([item("Tue, 12/8", "2024CA000186: PENNYMAC vs NATALIA NATAL ET AL", 1)],
                 {"2024CA000186": _ok()}, window=date(2026, 12, 20))
    assert not out.listings and "window" in out.filtered[0].filter_reason


def test_every_calendar_row_is_accounted_for():
    items = [item("Tue, 12/8", "2024CA000186: PENNYMAC vs NATALIA NATAL ET AL", 1),
             item("Tue, 12/8", "2025CA001729: US BANK vs TIFFANY CARTWRIGHT ET AL", 2,
                  cls="pscalendar-cancelled", extra=CANCEL),
             item("Tue, 12/15", "2025CA001899: LAKEVIEW vs KRISTY JOVEL ET AL", 3),
             item("Tue, 12/15", "2025CA001899: LAKEVIEW vs KRISTY JOVEL ET AL", 4)]
    out = _parse(items, {"2024CA000186": _ok(), "2025CA001899": _ok("20 Elm St", "B")})
    assert out.rows_seen == 4 == len(out.listings) + len(out.filtered) + len(out.rejects)
    assert out.declared_total == 4


def test_a_page_without_its_legend_is_a_shape_error():
    docs = _docs([item("Tue, 12/8", "2024CA000186: P vs D ET AL", 1)], {})
    docs[0] = snapshots.make_doc("lake_clerk", "html", lk.CALENDAR, b"<html>maintenance</html>", seq=0,
                                 transport="http")
    docs[0].request["role"] = "calendar"
    out = lk.parse(docs, ParseContext(state="FL", run_date="2026-12-04", window_start=date(2026, 12, 4)))
    assert out.shape_errors


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for f in fns:
        f()
    print(f"{len(fns)} passed")
