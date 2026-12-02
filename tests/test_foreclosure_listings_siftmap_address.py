"""Address-keyed SiftMap stage (siftmap_address), offline: the lookup is injected.

Pins what the 2026-12-02 New York corrections taught (127 rows hand-corrected to SiftMap's form):
postal city and ZIP and unit come from SiftMap, never from the notice; the notice's town, a Queens
hyphen, a house-number range and an a/k/a are all variants to TRY; the ledger keys never move; an
unanswered SiftMap is not a miss; and a house the notice gives two addresses for, which SiftMap
confirms neither of, goes to review.

Run: python tests/test_foreclosure_listings_siftmap_address.py   (or pytest)
"""

import os
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import ledger as ledger_mod  # noqa: E402
from foreclosure_listings import siftmap_address as sa  # noqa: E402
from foreclosure_listings import siftmap_resolve as sr  # noqa: E402
from foreclosure_listings import smarty  # noqa: E402
from foreclosure_listings.models import Listing  # noqa: E402

D = date(2026, 12, 9)


def L(street, city="", zip_="", unit="", county="Westchester", raw=None):
    return Listing(source="column_ny", county=county, sale_date=D, street=street, unit=unit, city=city,
                   state="NY", zip=zip_, case_number="1/2025", raw=dict(raw or {}))


def REC(street, city, zip_, apn="552000 1-2-3", structure="single_family"):
    return {"street": street, "city": city, "state": "NY", "zip": zip_, "apn": apn, "structure": structure,
            "how": "x", "via": "notice"}


def _cache():
    return sa.AddressCache(Path(tempfile.mkdtemp()) / "c.json")


def _run(listings, table, errors=()):
    """table: {street_with_unit_lowercase: record}. Records the variants asked about, in order."""
    asked = []

    def lookup(l):
        for label, street, city, z in sa.variants(l):
            asked.append(street)
            if street in errors:
                raise sr.SiftMapError("boom")
            if street in table:
                return table[street], label
        return None, ""
    kept, dropped, st = sa.resolve(listings, state="NY", cache=_cache(), lookup=lookup)
    return kept, dropped, st, asked


def test_postal_city_zip_unit_and_apn_come_from_siftmap_and_the_key_fields_do_not_move():
    l = L("69 Corbin Hill Rd", city="Fort Montgomery", zip_="")
    key_before = ledger_mod.Ledger.key(l)
    kept, _d, st, _a = _run([l], {"69 Corbin Hill Rd": REC("69 Corbin Hill Rd # 12", "Fort Montgomery", "10922", "334089 11-6-78")})
    assert st.matched == 1 and kept[0].siftmap["street"] == "69 Corbin Hill Rd # 12"
    assert (l.street, l.zip, l.unit) == ("69 Corbin Hill Rd", "", "")           # the ledger's fields untouched
    assert ledger_mod.Ledger.key(l) == key_before
    shipped = sr.canonicalize([l])[0]
    assert (shipped.street, shipped.zip) == ("69 Corbin Hill Rd # 12", "10922")


def test_missing_zip_or_city_is_satisfied_by_siftmap_not_held():
    l = L("111 Bedford Center Rd", city="", zip_="10507")
    assert "no city" in smarty.unverified_reason(l)
    _run([l], {"111 Bedford Center Rd": REC("111 Bedford Center Rd", "Bedford Hills", "10507")})
    assert smarty.unverified_reason(l) == ""


def test_queens_hyphen_and_range_variants_are_tried_in_order():
    q = L("107-06 110th St", city="Richmond Hill", county="Queens")
    v = [x[1] for x in sa.variants(q)]
    assert v[0] == "107-06 110th St" and "10706 110th St" in v
    r = L("41-43 Water St", city="Attica", county="Wyoming")
    v = [x[1] for x in sa.variants(r)]
    assert "41 Water St # 43" in v and "41 Water St" in v
    kept, _d, st, asked = _run([r], {"41 Water St # 43": REC("41 Water St # 43", "Attica", "14011")})
    assert st.matched == 1 and kept[0].raw["siftmap_via"] == "range: first # last"
    assert asked[0] == "41-43 Water St"                                         # the notice's own spelling first


def test_alias_street_and_alias_city_are_tried():
    l = L("97 Route 139", city="Somers", zip_="10536", raw={"aliases": ["97 Primrose Street"]})
    kept, _d, st, _a = _run([l], {"97 Primrose Street": REC("97 Primrose St", "Katonah", "10536")})
    assert kept[0].raw["siftmap_via"] == "alias street"
    c = L("2269 Judge Rd", city="Alabama", zip_="14125", county="Genesee", raw={"alias_city": "Oakfield"})
    assert [x[2] for x in sa.variants(c)] == ["Alabama", "Oakfield"]


def test_unmatched_two_address_notice_goes_to_review_and_a_plain_miss_does_not():
    both = L("97 Route 139", city="Somers", zip_="10536", raw={"aliases": ["97 Primrose Street"]})
    plain = L("5 Elm St", city="Rye", zip_="10580")
    kept, _d, st, _a = _run([both, plain], {})
    assert st.unmatched == 2
    assert "a/k/a" in smarty.unverified_reason(both)
    assert smarty.unverified_reason(plain) == ""                                 # ships as printed, as before


def test_siftmap_not_answering_is_not_a_miss_and_is_not_cached():
    l = L("5 Elm St", city="Rye", zip_="10580")
    cache = _cache()
    kept, _d, st = sa.resolve([l], state="NY", cache=cache, lookup=lambda x: (_ for _ in ()).throw(sr.SiftMapError("down")))
    assert st.errors == 1 and st.unavailable and l.raw["siftmap_status"] == "unchecked" and not cache.data
    assert kept == [l]                                                           # still ships, as printed


def test_land_is_dropped_and_a_hit_is_cached_for_good():
    l = L("9 Lot Rd", city="Rye", zip_="10580")
    cache = _cache()
    table = {"9 Lot Rd": REC("9 Lot Rd", "Rye", "10580", structure="land_residential")}
    kept, dropped, st = sa.resolve([l], state="NY", cache=cache,
                                   lookup=lambda x: (table["9 Lot Rd"], "notice"))
    assert not kept and dropped == [l] and st.land_dropped == 1 and "land parcel" in l.filter_reason
    l2 = L("9 Lot Rd", city="Rye", zip_="10580")
    _k, _d, st2 = sa.resolve([l2], state="NY", cache=cache, lookup=lambda x: (_ for _ in ()).throw(AssertionError("cached")))
    assert st2.cached == 1


def test_a_miss_expires_after_a_day_but_a_hit_does_not():
    import time
    cache = _cache()
    cache.put("miss", False, None)
    cache.put("hit", True, {"street": "x"})
    cache.data["miss"]["at"] = time.time() - 2 * 24 * 3600
    cache.data["hit"]["at"] = time.time() - 400 * 24 * 3600
    assert cache.get("miss") is None and cache.get("hit") is not None


def test_wrong_matches_seen_live_are_refused():
    P = sa.plausible
    c = lambda st, city, z: {"street": st, "city": city, "postal_code": z}
    assert not P("41-43 Water St", "Attica", "14011", c("41 Water St", "Perry", "14530"))        # same county, other town
    assert P("41-43 Water St", "Attica", "14011", c("41 Water St # 43", "Attica", "14011"))
    assert not P("160-20 Union Tpke", "Fresh Meadows", "11366", c("160-06 Union Tpke", "Fresh Meadows", "11366"))
    assert P("16020 Union Tpke", "Fresh Meadows", "11366", c("160-20 Union Tpke", "Fresh Meadows", "11366"))
    assert not P("5-7 Main St", "Oakfield", "14125", c("5 W Main St", "Corfu", "14036"))        # range end, different name
    assert P("569-575 Prospect Ave", "Bronx", "", c("569 Prospect Ave", "Bronx", "10455"))      # range end, same name
    assert not P("308 W 142nd St", "New York", "", c("308 W 102nd St", "New York", "10025"))     # numbered street
    assert P("2269 Judge Rd", "Alabama", "14125", c("2269 Judge Rd", "Oakfield", "14125"))       # ZIP agrees, city is SiftMap's


def test_state_must_ask_for_the_stage():
    from foreclosure_listings import registry
    assert registry.siftmap_address("NY") is True
    assert registry.siftmap_address("AL") is False


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
