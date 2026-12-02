"""Address, date and money normalization for the foreclosure listing pipeline.

Every case here came from a real row on one of the eight Alabama sources. The
match keys built on top of this decide whether the same house arriving from
three different law firms collapses to one skip-trace charge or three, so a
quiet regression here costs money rather than breaking a build.

Run: python tests/test_foreclosure_listings_normalize.py   (or pytest)
"""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import normalize  # noqa: E402


# ── unit extraction ────────────────────────────────────────────────────

def test_unit_hash_form_is_extracted():
    """The regression that shipped: a leading \\b killed the "#" branch.

    In "Road #B3" the characters either side of the boundary are a space and
    a "#", both non-word, so \\b never matched and the unit stayed glued to the
    street -- which silently merges two condos into one property key.
    """
    street, unit = normalize.extract_unit("219 Pleasure Point Road #B3")
    assert street == "219 Pleasure Point Road", street
    assert unit == "B3", unit


def test_unit_keyword_forms():
    for raw, want_street, want_unit in [
        ("1200 Main St Apt 4B", "1200 Main St", "4B"),
        ("1200 Main St Unit 12", "1200 Main St", "12"),
        ("9111 Cross Park Dr Ste D200", "9111 Cross Park Dr", "D200"),
        ("40 Oak Ln, Bldg 3", "40 Oak Ln", "3"),
    ]:
        street, unit = normalize.extract_unit(raw)
        assert (street, unit) == (want_street, want_unit), raw


def test_no_unit_leaves_street_untouched():
    for raw in ["6128 County Road 58", "2271 Driftwood Loop West", "79 Co Road 637"]:
        street, unit = normalize.extract_unit(raw)
        assert street == raw and unit == "", raw


def test_bare_hash_is_not_a_unit():
    street, unit = normalize.extract_unit("100 Elm St #")
    assert unit == "", "a trailing # with nothing after it is noise"
    assert "Elm" in street


# ── street normalization ───────────────────────────────────────────────

def test_suffix_variants_collapse():
    """Eight sources abbreviate differently. Without this they are eight properties."""
    forms = ["1605 Sandstone Court", "1605 Sandstone Ct", "1605 SANDSTONE CT.",
             "1605 Sandstone Crt"]
    keys = {normalize.normalize_street(f) for f in forms}
    assert keys == {"1605 SANDSTONE CT"}, keys


def test_directionals_collapse_at_either_end():
    assert normalize.normalize_street("305 McNutt Drive NW") == "305 MCNUTT DR NW"
    assert normalize.normalize_street("3506 South Georgetown Dr") == "3506 S GEORGETOWN DR"
    assert normalize.normalize_street("2271 Driftwood Loop West") == "2271 DRIFTWOOD LOOP W"


def test_spelled_out_ordinals_become_digits():
    a = normalize.normalize_street("111 Seventh Avenue NE")
    b = normalize.normalize_street("111 7th Ave NE")
    assert a == b == "111 7TH AVE NE", (a, b)


def test_house_number_is_never_treated_as_a_suffix():
    """A suffix word in position 0 is part of the name, not a suffix."""
    assert normalize.normalize_street("Park Place Dr") == "PARK PL DR"


# ── match keys ─────────────────────────────────────────────────────────

def test_property_key_ignores_the_sale_date():
    """A postponed auction is the same house, not a new lead."""
    a = normalize.property_key("1605 Sandstone Ct", "", "36117")
    b = normalize.property_key("1605 SANDSTONE COURT", "", "36117-1234")
    assert a == b


def test_merge_key_separates_two_sale_dates():
    a = normalize.merge_key("1605 Sandstone Ct", "", "36117", date(2026, 9, 23))
    b = normalize.merge_key("1605 Sandstone Ct", "", "36117", date(2026, 10, 21))
    assert a != b


def test_unit_keeps_two_condos_apart():
    a = normalize.property_key("219 Pleasure Point Rd", "B3", "36278")
    b = normalize.property_key("219 Pleasure Point Rd", "B4", "36278")
    assert a != b, "dropping the unit would merge two different properties"


# ── address block splitting ────────────────────────────────────────────

def test_split_street_and_city_only():
    """Halliday publishes no state and no ZIP. That is expected, not an error."""
    s, c, st, z = normalize.split_address_block("1605 Sandstone Court, Montgomery")
    assert (s, c, st, z) == ("1605 Sandstone Court", "Montgomery", "", "")


def test_split_full_comma_form():
    s, c, st, z = normalize.split_address_block("3506 S Georgetown Dr, Montgomery, AL 36109")
    assert (s, c, st, z) == ("3506 S Georgetown Dr", "Montgomery", "AL", "36109")


def test_split_newline_form():
    """Foreclosure Hotline writes the address across two lines.

    dispo_buyers.split_mail cannot do this -- no comma, no semicolon -- which
    is why this function exists rather than reusing that one.
    """
    s, c, st, z = normalize.split_address_block("308 Early Harvest Court\nHarvest AL 35749")
    assert (s, c, st, z) == ("308 Early Harvest Court", "Harvest", "AL", "35749")


def test_split_spelled_out_state_and_multispace_separator():
    """Brock & Scott's real form: "Alabama" spelled out, and the street
    divided from the city by a RUN OF SPACES rather than a <br>."""
    s, c, st, z = normalize.split_address_block(
        "1078 County Road 7   Woodville, Alabama 35776")
    assert (s, c, st, z) == ("1078 County Road 7", "Woodville", "AL", "35776")


def test_cell_text_preserves_the_multispace_separator():
    """The regression: clean_text flattened the run of spaces that is the only
    evidence of where the street ends, and the city vanished into the street."""
    got = normalize.cell_text("2631 Scott Rd   Slocomb, Alabama 36375")
    assert got == "2631 Scott Rd\nSlocomb, Alabama 36375", repr(got)
    assert normalize.clean_text("2631 Scott Rd   Slocomb") == "2631 Scott Rd Slocomb"


def test_cell_text_leaves_ordinary_cells_alone():
    assert normalize.cell_text("  Montgomery ") == "Montgomery"
    assert normalize.cell_text("1605 Sandstone Court, Montgomery") == \
        "1605 Sandstone Court, Montgomery"


def test_split_never_invents_a_city():
    """A guessed city is worse than a blank one: Smarty will happily verify a
    real address in the wrong town."""
    s, c, st, z = normalize.split_address_block("6128 County Road 58")
    assert c == "", c
    assert z == "" and st == ""


def test_split_empty_is_empty():
    assert normalize.split_address_block("") == ("", "", "", "")
    assert normalize.split_address_block(None) == ("", "", "", "")


# ── dates and money ────────────────────────────────────────────────────

def test_parse_date_formats():
    assert normalize.parse_date("09/23/2026") == date(2026, 9, 23)
    assert normalize.parse_date("2026-09-23") == date(2026, 9, 23)
    assert normalize.parse_date("9/23/26") == date(2026, 9, 23)


def test_parse_date_refuses_to_guess():
    for junk in ["", "TBD", "see notice", "Fall 2026"]:
        assert normalize.parse_date(junk) is None, junk


def test_notes_date_format_is_mm_dd_yyyy():
    assert normalize.fmt_date_notes(date(2026, 11, 20)) == "11-20-2026"


def test_zero_opening_bid_means_absent():
    """Every one of these sites publishes 0.00 for "not yet set". Carrying it
    through as a number would put a literal $0 in front of a buyer."""
    assert normalize.parse_money("0.00") == ""
    assert normalize.parse_money("$0") == ""


def test_parse_money_strips_formatting():
    assert normalize.parse_money("81,200.00") == "81200.00"
    assert normalize.parse_money("$147,550.00 (o)") == "147550.00"
    assert normalize.parse_money("Auction.com") == ""


def test_standardize_street_abbreviates_the_suffix_slot():
    S = normalize.standardize_street
    assert S("519 Auburn Avenue") == "519 Auburn Ave"
    assert S("2016 Kensington Court") == "2016 Kensington Ct"
    assert S("2755 Cedar Circle") == "2755 Cedar Cir"
    assert S("8556 Highlands Trace") == "8556 Highlands Trce"


def test_standardize_street_handles_spelled_out_directionals():
    S = normalize.standardize_street
    assert S("502 Haynes Road Northeast") == "502 Haynes Rd NE"
    assert S("627 17th Street South") == "627 17th St S"
    assert S("2005 Princeton Boulevard Southwest") == "2005 Princeton Blvd SW"
    assert S("3506 South Georgetown Dr") == "3506 S Georgetown Dr"


def test_a_suffix_word_in_the_name_slot_is_not_a_suffix():
    """The guard that keeps "Avenue Q" an avenue.

    AVENUE and GREEN are both Publication 28 suffixes, so a table applied
    without regard to position renames the street. "5200 Avenue Q" must not
    become "5200 Ave Q", and "108 W Green" must not become "108 W Grn" -- a
    line cannot be a house number, a directional and a suffix with no name.
    """
    S = normalize.standardize_street
    assert S("5200 Avenue Q") == "5200 Avenue Q"
    assert S("3414 Ave Q") == "3414 Ave Q"
    assert S("108 W Green") == "108 W Green"
    # A SPELLED-OUT cardinal is the name and the next word is plainly the suffix: SiftMap stores
    # "38 South St" and "628 North Ave" (NY corrections, 2026-12-02), so these abbreviate.
    assert S("12 West Lane") == "12 West Ln"
    assert S("38 South Street") == "38 South St"
    assert S("628 North Avenue") == "628 North Ave"


def test_county_roads_converge_on_smartys_spelling():
    S = normalize.standardize_street
    assert S("375 Co Rd 361") == "375 County Road 361"
    assert S("6990 County Rd 90") == "6990 County Road 90"
    assert S("88 County Road 588") == "88 County Road 588"
    assert S("3850 County Highway 57") == "3850 County Highway 57"


def test_standardizing_never_moves_the_ledger_key():
    """The expensive failure this pairing exists to prevent.

    The ledger keys on normalize_street. If display standardization rewrote a
    street in a way the match key did not follow, every affected house would
    hash differently on the next run and be re-emitted as a brand new lead:
    one property, two paid skip traces. Every variant below must collapse to
    one key whether or not it has been standardized first.
    """
    N, S = normalize.normalize_street, normalize.standardize_street
    for raw in ("375 Co Rd 361", "6990 County Rd 90", "519 Auburn Avenue",
                "502 Haynes Road Northeast", "109 9Th Court West",
                "100 Main St.", "5200 Avenue Q", "108 W Green"):
        assert N(raw) == N(S(raw)), raw
    assert N("375 Co Rd 361") == N("375 County Road 361")


def test_standardizing_twice_changes_nothing():
    S = normalize.standardize_street
    for raw in ("519 Auburn Avenue", "502 Haynes Road Northeast",
                "375 Co Rd 361", "5200 Avenue Q", "", "   "):
        assert S(S(raw)) == S(raw), raw


def test_standardize_street_fixes_ordinal_case_and_trailing_periods():
    S = normalize.standardize_street
    assert S("109 9Th Court West") == "109 9th Ct W"
    assert S("627 12Th Plz") == "627 12th Plz"
    assert S("100 Main St.") == "100 Main St"
    assert S("") == ""


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
