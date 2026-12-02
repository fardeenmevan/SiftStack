"""Parcel-shape tables for Ohio and Florida, the shared engine, and the case-sensitive APN search.
No network. Run: python tests/test_apn_formats.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import sift_address_check as sa  # noqa: E402
from foreclosure_listings import apn_shape, siftmap_resolve  # noqa: E402
from foreclosure_listings.states.fl import apn_formats as fl  # noqa: E402
from foreclosure_listings.states.oh import apn_formats as oh  # noqa: E402

FL_PAIRS = json.loads((ROOT / "src/foreclosure_listings/states/fl/apn_pairs.json").read_text(encoding="utf-8"))


def test_broward_rows_from_the_brief():
    # SiftMap stores letters lowercase; its APN search is case-sensitive.
    assert fl.to_siftmap("Broward", "494111-AF-0240") == "49-41-11-af-0240"
    assert fl.to_siftmap("Broward", "494122BD0130") == "49-41-22-bd-0130"
    assert fl.to_siftmap("Broward", "474233100360") == "47-42-33-10-0360"


def test_cuyahoga_condo_letter_suffix():
    assert oh.to_siftmap("Cuyahoga", "64930816C") == "649-30-816c"
    assert oh.to_siftmap("Cuyahoga", "10821032") == "108-21-032"


def test_every_florida_pair_reproduces():
    bad = [(k, a, s) for k, ps in FL_PAIRS.items() for a, s in ps
           if (fl.to_siftmap(k, a) or "").lower() != s.lower()]
    assert not bad, bad[:5]


def test_every_table_key_is_a_county_name():
    # Keys are looked up from a listing's county, so a source-named key could never be reached.
    from foreclosure_listings.apn_shape import county_key
    from foreclosure_listings.states.fl.counties import COUNTIES
    assert set(fl.FORMATS) <= {county_key(c) for c in COUNTIES}


def test_identity_counties_are_left_as_printed():
    assert fl.to_siftmap("Miami-Dade", "01-3122-052-2400") == "01-3122-052-2400"
    assert fl.to_siftmap("Marion", "25827-002-00") == "25827-002-00"      # Marion's own grouping varies


def test_unmapped_florida_counties_are_not_guessed():
    for county in ("Brevard", "Calhoun", "Hernando", "Suwannee", "Nowhere"):
        assert fl.to_siftmap(county, "2412345") is None


def test_engine_refuses_what_it_cannot_do():
    assert apn_shape.format_apn({"templates": {"7": "##-#####"}}, "") is None
    assert apn_shape.format_apn({"templates": {"7": "##-#####"}}, "SEE SPECIAL NOTE") is None
    assert apn_shape.format_apn({"templates": {"7": "##-#####"}}, "123456789") is None   # no template for 9
    assert apn_shape.format_apn({"templates": {"7": "##-#####"}}, "6823603") == "68-23603"


def test_apn_search_also_tries_lowercase():
    v = sa.apn_variants("49-41-11-AF-0240")
    assert v[0] == "49-41-11-AF-0240" and "49-41-11-af-0240" in v    # original order unchanged
    plain = sa.apn_variants("123-456")                                 # no letters: no lowercase twin
    assert plain[:2] == ["123-456", "123456"] and all(x == x.lower() for x in plain)


def test_state_variants_reach_both_states_and_ignore_others():
    assert siftmap_resolve.state_variants("FL", "Broward", "494111-AF-0240") == ["49-41-11-af-0240"]
    assert siftmap_resolve.state_variants("OH", "Summit", "6823603") == ["68-23603"]
    assert siftmap_resolve.state_variants("TN", "Knox", "6823603") == []


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
