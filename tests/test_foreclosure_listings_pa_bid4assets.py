"""PA Bid4Assets firm + RealForeclose bindings. Synthetic fixtures (invented names and addresses), no network."""
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from foreclosure_listings import registry  # noqa: E402
from foreclosure_listings.firms import bid4assets as b4  # noqa: E402
from foreclosure_listings.models import ParseContext, RawDoc  # noqa: E402
from foreclosure_listings.states.pa.counties import INDEX  # noqa: E402
from foreclosure_listings.states.pa import specs_bid4assets, specs_realauction  # noqa: E402

CTX = ParseContext(state="PA", run_date="2026-12-06", window_start=date(2026, 12, 13))


def doc(text, role, **req):
    body = text.encode()
    return RawDoc(source_key="t", kind="html", url="u", body=body,
                  sha256=hashlib.sha256(body).hexdigest(), request={"role": role, **req})


def row(aid, addr, status="Preview", county="Adams", case="26-SU-1", apn="01-02", when="2027-01-15T12:00:00", **kw):
    r = {"AuctionID": aid, "CourtCase": case, "ActualCloseTime": when, "AuctionStatusString": status,
         "Address": addr, "Apn": apn, "County": county, "DebtAmount": 100000.0, "CloseTimeAsString": "12:00 PM",
         "Plaintiff": "ACME BANK", "Defendant": "DOE, JANE", "Township": "Sample Township",
         "IsStayed": status == "Stayed", "IsPostponed": status == "Postponed"}
    r.update(kw)
    return r


def grid(rows, total=None):
    return ('<div>"Data":' + json.dumps(rows) + f',"total":{len(rows) if total is None else total}</div>')


CAL = "<script>x?LandingPageId=AbC%3d%3d&y</script>"


def detail(*lines):
    return f"<table><tr><td><strong>Location:</strong></td><td>{'<br/>'.join(lines)}</td></tr></table>"


def firm(county="Adams", fixed_city="", key="adams_bid4assets"):
    spec = next(s for s in specs_bid4assets.SPECS if s.key == key)
    return b4.Bid4Assets(spec, INDEX, slug="x", county=county, state="PA", fixed_city=fixed_city)


def run(rows, details=None, f=None, total=None):
    f = f or firm()
    docs = [doc(CAL, "calendar"), doc(grid(rows, total), "list")]
    for aid, lines in (details or {}).items():
        docs.append(doc(detail(*lines), "detail", auction_id=str(aid)))
    return f.parse(docs, CTX)


# ── address splitting ──────────────────────────────────────────────────


def test_split_comma_forms():
    for addr, want in [("2809 Garretts Run Rd, Ford City PA  16226", ("2809 Garretts Run Rd", "Ford City", "16226")),
                       ("301 W. WATER STREET, LANSFORD, PA 18232", ("301 W. WATER STREET", "LANSFORD", "18232")),
                       ("216 W Fifth St. a/k/a 216 W 5th St. , BLOOMSBURG, PA 17815",
                        ("216 W Fifth St. a/k/a 216 W 5th St.", "BLOOMSBURG", "17815"))]:
        p = b4.split_list_address(addr)
        assert (p["street"], p["city"], p["zip"]) == want, addr


def test_split_no_comma_leaves_city_for_the_page():
    p = b4.split_list_address("502 Rockavon Road Narberth PA 19072")
    assert p["zip"] == "19072" and p["city"] == "" and p["tail"]


def test_split_fixed_city_philadelphia():
    p = b4.split_list_address(" 3362-64 E THOMPSON STREET PHILADELPHIA PA 19134", "Philadelphia")
    assert (p["street"], p["city"], p["zip"]) == ("3362-64 E THOMPSON STREET", "Philadelphia", "19134")


def test_split_street_only_has_no_tail():
    assert not b4.split_list_address("6505 BALTIMORE PIKE")["tail"]


def test_needs_detail_only_when_list_is_incomplete():
    assert b4.needs_detail({"Address": "6505 BALTIMORE PIKE"})
    assert b4.needs_detail({"Address": "502 Rockavon Road Narberth PA 19072"})
    assert not b4.needs_detail({"Address": "301 W. WATER STREET, LANSFORD, PA 18232"})
    assert not b4.needs_detail({"Address": "12 MAIN ST PHILADELPHIA PA 19134"}, "Philadelphia")


def test_parcel_cleaning():
    assert b4.clean_parcel("Unknown") == ("", [])
    assert b4.clean_parcel("  05W03 16100000   ")[0] == "05W03 16100000"
    assert b4.clean_parcel("030020903000; 030020904000") == ("030020903000", ["030020903000", "030020904000"])
    assert b4.clean_parcel("03-20-104-4945 AND 03-20-104-4983")[0] == "03-20-104-4945"
    assert b4.clean_parcel("21-0N06.-135.-000000")[0] == "21-0N06.-135.-000000"


def test_aka_rescue_when_primary_has_no_number():
    assert b4.pick_street("RD#1 BOX 47 REES HILL A/K/A 1116 UPPER SEESE HILL")[0] == "1116 UPPER SEESE HILL"
    assert b4.pick_street("3815 ASH DRIVE A/K/A 112 ASH DRIVE")[0] == "3815 ASH DRIVE"


# ── parse ──────────────────────────────────────────────────────────────


def test_street_only_row_takes_city_and_zip_from_page():
    out = run([row(1, "64 NORTH STREET")], {1: ["64 NORTH STREET", "LITTLESTOWN, PA 17340"]})
    (l,) = out.listings
    assert (l.street, l.city, l.zip, l.state, l.county) == ("64 NORTH STREET", "Littlestown", "17340", "PA", "Adams")
    assert l.listing_url.endswith("/auction/index/1") and l.raw["parcel_id"] == "01-02"
    assert out.balanced


def test_no_comma_row_splits_on_page_street_and_lifts_unit():
    f = firm("Montgomery", key="montgomery_bid4assets")
    out = run([row(2, "13 Kerwick Court Unit 13 North Wales PA 19454", county="Montgomery")],
              {2: ["13 Kerwick Court", "Unit 13 North Wales, PA 19454"]}, f)
    (l,) = out.listings
    assert (l.street, l.unit, l.city, l.zip) == ("13 Kerwick Court", "13", "North Wales", "19454")


def test_truncated_page_street_does_not_corrupt_city():
    out = run([row(3, "3362-64 E THOMPSON STREET")], {3: ["3362-64 E THOMPSON STREE", "T PHILADELPHIA, PA 19134"]})
    (l,) = out.listings
    assert l.street == "3362-64 E THOMPSON STREET" and l.city == "Philadelphia" and l.zip == "19134"


def test_philadelphia_needs_no_detail_pages():
    f = firm("Philadelphia", "Philadelphia", "philadelphia_bid4assets")
    out = run([row(4, "129 WEST ROOSEVELT BOULEVARD PHILADELPHIA PA 19120", county="Philadelphia")], f=f)
    (l,) = out.listings
    assert (l.street, l.city, l.zip) == ("129 WEST ROOSEVELT BOULEVARD", "Philadelphia", "19120")


def test_pr_typo_is_read_and_warned():
    f = firm("Armstrong", key="armstrong_bid4assets")
    out = run([row(5, "1513 Dime Rd, Vandergrift PR  15690", county="Armstrong")], f=f)
    (l,) = out.listings
    assert l.zip == "15690" and l.city == "Vandergrift" and any("PR" in w for w in l.warnings)


def test_chester_city_aka_keeps_first_name():
    f = firm("Chester", key="chester_bid4assets")
    out = run([row(6, "1129 YANKEE DR., DOWNINGTOWN AKA WEST BRADFORD PA  19335", county="Chester", apn="Unknown")], f=f)
    (l,) = out.listings
    assert l.city == "Downingtown" and l.raw["parcel_id"] == ""


def test_non_live_statuses_are_filtered_with_reason_not_rejected():
    rows = [row(7, "1 A ST, X, PA 15001", "Stayed"), row(8, "2 B ST, X, PA 15001", "Postponed"),
            row(9, "3 C ST, X, PA 15001", "Sold to Plaintiff"), row(10, "4 D ST, X, PA 15001")]
    out = run(rows)
    assert len(out.listings) == 1 and len(out.filtered) == 3 and not out.rejects and out.balanced
    assert all("not marketed" in l.filter_reason for l in out.filtered)


def test_stayed_row_never_displaces_a_live_row_for_the_same_house():
    out = run([row(11, "9 E ST, X, PA 15001", "Stayed"), row(12, "9 E ST, X, PA 15001")])
    assert [l.raw["auction_id"] for l in out.listings] == ["12"]


def test_missing_detail_page_is_a_reject_not_a_guess():
    out = run([row(13, "64 NORTH STREET")])
    assert not out.listings and out.rejects[0].reason_code == "SHAPE_MISMATCH" and out.balanced


def test_street_without_house_number_goes_to_apn_lookup_or_is_filtered():
    out = run([row(14, "SOME ROAD, X, PA 15001", apn="11-22"), row(15, "OTHER ROAD, X, PA 15001", apn="")])
    assert out.listings[0].raw["needs_apn_lookup"] and out.listings[0].street == ""
    assert "no street address" in out.filtered[0].filter_reason


def test_empty_storefront_is_accepted_only_with_the_page_read():
    f = firm("Cameron", key="cameron_bid4assets")
    out = run([], f=f)
    assert not out.shape_errors and out.rows_seen == 0 and out.declared_total == 0
    bad = f.parse([doc("<html>blocked</html>", "calendar"), doc("<html>blocked</html>", "list")], CTX)
    assert bad.shape_errors
    assert next(s for s in specs_bid4assets.SPECS if s.key == "cameron_bid4assets").may_be_empty


def test_wrong_county_and_count_mismatch_fail_loudly():
    assert "expected only Adams" in run([row(16, "1 A ST, X, PA 15001", county="Berks")]).shape_errors[0]
    assert "declared 5" in run([row(17, "1 A ST, X, PA 15001")], total=5).shape_errors[0]
    f = firm()
    assert f.parse([doc("<html></html>", "calendar"), doc(grid([row(1, "x")]), "list")], CTX).shape_errors
    r = row(18, "1 A ST, X, PA 15001")
    del r["CourtCase"]
    assert "lost its" in run([r]).shape_errors[0]


def test_duplicate_live_rows_collapse_with_a_reason():
    out = run([row(19, "5 F ST, X, PA 15001"), row(20, "5 F ST, X, PA 15001")])
    assert len(out.listings) == 1 and out.rejects[0].reason_code == "DUP_WITHIN_SOURCE" and out.balanced


def test_past_sale_date_is_filtered_by_window():
    out = run([row(21, "6 G ST, X, PA 15001", when="2026-12-10T12:00:00")])
    assert not out.listings and len(out.filtered) == 1 and out.balanced


def test_multi_house_sale_is_one_listing_per_house_and_balances():
    f = firm("Philadelphia", "Philadelphia", "philadelphia_bid4assets")
    addr = ("10 ALPHA STREET UNIT 1 PHILADELPHIA PA 19132 & 20 BETA STREET PHILADELPHIA PA 19133"
            " & 30 GAMMA STREET PHILADELPHIA PA 19134")
    out = run([row(30, addr, county="Philadelphia", apn="111 & 222 & 333")], f=f)
    assert [(l.street, l.unit, l.zip, l.raw["parcel_id"]) for l in out.listings] == [
        ("10 ALPHA STREET", "1", "19132", "111"), ("20 BETA STREET", "", "19133", "222"),
        ("30 GAMMA STREET", "", "19134", "333")]
    assert out.rows_seen == 3 and out.balanced


def test_multi_house_with_unpaired_parcels_guesses_none():
    f = firm("Philadelphia", "Philadelphia", "philadelphia_bid4assets")
    out = run([row(31, "10 ALPHA STREET PHILADELPHIA PA 19132 & 20 BETA STREET PHILADELPHIA PA 19133",
                   county="Philadelphia", apn="111")], f=f)
    assert [l.raw["parcel_id"] for l in out.listings] == ["", ""]


def test_one_house_written_twice_is_one_listing():
    f = firm("Chester", key="chester_bid4assets")
    out = run([row(32, "121 DAVIS RD & 121 DAVIS ROAD, MALVERN PA  19355", county="Chester")], f=f)
    assert len(out.listings) == 1 and out.listings[0].street == "121 DAVIS RD" and out.rows_seen == 1


def test_duplex_range_is_one_address():
    f = firm("Armstrong", key="armstrong_bid4assets")
    out = run([row(33, "121& 123 Bouch Rd, Kittanning PA  16201", county="Armstrong")], f=f)
    assert out.listings[0].street == "121-123 Bouch Rd"


def test_unit_designators_in_front_of_the_city_are_lifted():
    assert b4._split_unit_tail("Bldg 3, #108 Norristown") == ("108", "Norristown")
    assert b4._split_unit_tail("Condo L 5F Aka Unit L5F Blue Bell AKA Pellyn") == ("L5F", "Blue Bell AKA Pellyn")
    assert b4._split_unit_tail("King of Prussia") == ("", "King of Prussia")


def test_odd_state_token_and_missing_state_are_handled():
    f = firm("Carbon", key="carbon_bid4assets")
    out = run([row(34, "311 W. PATTERSON STREET, LANSFORD, OA 18232", county="Carbon")], f=f)
    assert out.listings[0].city == "Lansford" and out.listings[0].zip == "18232" and out.listings[0].warnings
    f = firm("Chester", key="chester_bid4assets")
    out = run([row(35, "86 MARKEL RD MALVERN 19355 AKA 86 MARKEL, MALVERN PA 19355", county="Chester")], f=f)
    assert out.listings[0].street == "86 MARKEL RD" and out.listings[0].city == "Malvern"


def test_page_and_list_naming_different_streets_is_flagged_for_review():
    out = run([row(36, "234 THIRD STREET")], {36: ["214 S 9TH STREET", "PORT CARBON, PA"]})
    (l,) = out.listings
    assert l.city == "Port Carbon" and l.zip == "" and "different streets" in l.raw["review_reason"]


def test_parcel_with_slash_splits_only_around_spaces():
    assert b4.clean_parcel("03-20-103-7828 / 024526")[0] == "03-20-103-7828"
    assert b4.clean_parcel("09-12-009-2762/ (011400)")[0] == "09-12-009-2762"
    assert b4.clean_parcel("12/34/56")[0] == "12/34/56"


def test_unit_after_comma_and_alias_street_in_city_position():
    f = firm("Montgomery", key="montgomery_bid4assets")
    out = run([row(40, "1202 Dekalb Street Bldg 3, #108 Norristown PA 19401", county="Montgomery"),
               row(41, "107 West Eighth Street AKA 107 8th Street Bridgeport PA 19405", county="Montgomery")],
              {41: ["107 West Eighth Street", "AKA 107 8th Street Bridgeport, PA 19405"]}, f)
    a, b = out.listings
    assert (a.city, a.unit) == ("Norristown", "108")
    assert b.street == "107 West Eighth Street" and b.unit == "" and b.zip == "19405"


# ── pack wiring ────────────────────────────────────────────────────────


def test_every_pa_b4a_and_realforeclose_source_loads_and_keys_are_unique():
    specs = specs_bid4assets.SPECS + specs_realauction.SPECS
    assert len(specs) == 26 and len({s.key for s in specs}) == 26
    for s in specs:
        mod = registry.load_adapter(s)
        assert mod.SPEC.key == s.key and callable(mod.fetch) and callable(mod.parse)
        assert s.key.split("_")[0] in {c.lower() for c in INDEX.names}


def test_realforeclose_family_is_off_with_the_robots_reason():
    for s in specs_realauction.SPECS:
        assert (not s.enabled) and "robots.txt" in s.blocked_reason


def test_bid4assets_specs_are_enabled_and_pa():
    assert len(specs_bid4assets.SPECS) == 15
    for s in specs_bid4assets.SPECS:
        assert s.enabled and s.state == "PA" and "bid4assets.com" in s.common_url


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)} tests passed")
