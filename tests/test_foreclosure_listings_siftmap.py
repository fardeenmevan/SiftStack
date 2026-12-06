"""SiftMap parcel check (siftmap_resolve), offline: the lookup is injected.

What each test pins, from the 2026-11-28 Miami-Dade run:

- Land is dropped on SiftMap's ``property_type`` (``land_residential``,
  ``land_commercial``). It first read ``structure_type``, which is a different,
  often empty field, and the live run dropped 0 of 3 land parcels.
- A street-less listing with a parcel is resolved through the parcel; one
  SiftMap does not hold is dropped as likely land. A parcel SiftMap does not
  hold but with a county street ships as the county wrote it.
- SiftMap NOT ANSWERING is never read as "no such parcel": it is not cached, it
  does not drop an addressed listing, and it drops a street-less one with the
  outage as the reason.
- The shipped address is SiftMap's, applied to COPIES. The first version mutated
  the ledger's own objects, the ledger then recorded SiftMap-spelled keys, and
  29 of 77 properties shipped again as new on the second run.

Run: python tests/test_foreclosure_listings_siftmap.py   (or pytest)
"""

import os
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import normalize  # noqa: E402
from foreclosure_listings import siftmap_resolve as sm  # noqa: E402
from foreclosure_listings.models import Listing  # noqa: E402

D = date(2026, 12, 7)


def listing(case, *, street="5300 NW 87th AVE", unit="", city="Miami", zip_="33178",
            apn="35-3021-020-2140", needs=False):
    raw = {"parcel_id": apn}
    if needs:
        raw["needs_apn_lookup"] = True
    return Listing(source="miami_dade", county="Miami-Dade", sale_date=D, street=street, unit=unit,
                   city=city, state="FL", zip=zip_, case_number=case, raw=raw)


def rec(street="5300 Nw 87th Ave # 1406", city="Doral", zip_="33178", structure="condo"):
    return {"street": street, "city": city, "state": "FL", "zip": zip_, "apn": "x", "structure": structure}


class FakeLookup:
    def __init__(self, table, fail=()):
        self.table, self.fail, self.calls = table, set(fail), []

    def __call__(self, apn, state, county, address=None):
        self.calls.append(apn)
        self.addresses = getattr(self, "addresses", {})
        self.addresses[apn] = address
        if apn in self.fail:
            raise sm.SiftMapError("autocomplete answered HTTP 503")
        return self.table.get(apn)


def _cache(tmp):
    return sm.SiftCache(Path(tmp) / "siftmap_cache.json")


def test_a_state_with_no_parcel_numbers_skips_the_stage_and_never_calls_siftmap():
    with tempfile.TemporaryDirectory() as tmp:
        look = FakeLookup({})
        l = Listing(source="x", county="Knox", sale_date=D, street="1 Main St", state="TN")
        kept, dropped, st = sm.resolve([l], state="TN", cache=_cache(tmp), lookup=look)
        assert kept == [l] and dropped == [] and st.skipped and look.calls == []


def test_land_is_dropped_on_property_type_and_a_condo_is_kept():
    with tempfile.TemporaryDirectory() as tmp:
        look = FakeLookup({"A1": rec(structure="land_residential"), "B1": rec(structure="land_commercial"),
                           "C1": rec(structure="condo"), "D1": rec(structure="single_family_residence")})
        ls = [listing("1", apn="A1"), listing("2", apn="B1"), listing("3", apn="C1"), listing("4", apn="D1")]
        kept, dropped, st = sm.resolve(ls, state="FL", cache=_cache(tmp), lookup=look)
        assert [l.case_number for l in kept] == ["3", "4"]
        assert [l.case_number for l in dropped] == ["1", "2"]
        assert all(l.filter_reason.startswith("land parcel per SiftMap") for l in dropped)
        assert "land_residential" in dropped[0].filter_reason and st.land_dropped == 2


def test_the_land_class_test_reads_the_value_not_the_field_name():
    assert sm.is_land("land_residential") and sm.is_land("Land_Commercial")
    assert not sm.is_land("condo") and not sm.is_land("") and not sm.is_land(None)


def test_a_street_less_parcel_is_resolved_through_siftmap_and_ships_its_address():
    with tempfile.TemporaryDirectory() as tmp:
        look = FakeLookup({"P1": rec(street="12 Nw 5th St # 3", city="Homestead", zip_="33030")})
        l = listing("1", street="", city="Florida City", zip_="33034", apn="P1", needs=True)
        kept, dropped, st = sm.resolve([l], state="FL", cache=_cache(tmp), lookup=look)
        assert dropped == [] and st.filled == 1
        got = kept[0]
        assert (got.street, got.unit, got.city, got.zip) == ("12 Nw 5th St", "3", "Homestead", "33030")
        assert "needs_apn_lookup" not in got.raw and got.warnings


def test_a_street_less_parcel_siftmap_does_not_hold_is_dropped_as_likely_land():
    with tempfile.TemporaryDirectory() as tmp:
        l = listing("1", street="", apn="30-9905-000-1170", needs=True)
        kept, dropped, st = sm.resolve([l], state="FL", cache=_cache(tmp), lookup=FakeLookup({}))
        assert kept == [] and st.unresolved_dropped == 1
        assert "no record of parcel 30-9905-000-1170" in dropped[0].filter_reason
        assert "land or right-of-way" in dropped[0].filter_reason


def test_an_addressed_parcel_siftmap_does_not_hold_ships_as_the_county_wrote_it():
    with tempfile.TemporaryDirectory() as tmp:
        l = listing("1", apn="NOPE1")
        kept, dropped, st = sm.resolve([l], state="FL", cache=_cache(tmp), lookup=FakeLookup({}))
        assert kept == [l] and dropped == [] and st.unmatched_kept == 1 and not l.siftmap


def test_a_siftmap_outage_is_not_a_no_is_not_cached_and_holds_every_unchecked_listing():
    with tempfile.TemporaryDirectory() as tmp:
        cache = _cache(tmp)
        look = FakeLookup({}, fail={"DOWN1", "DOWN2"})
        addressed = listing("1", apn="DOWN1")
        bare = listing("2", street="", apn="DOWN2", needs=True)
        kept, dropped, st = sm.resolve([addressed, bare], state="FL", cache=cache, lookup=look)
        # BOTH are held: an addressed listing shipped unchecked would skip the land check and
        # the ledger would remember it as shipped, so land could never be caught afterwards
        assert kept == [] and dropped == [addressed, bare]
        assert "held" in addressed.filter_reason and "retried next run" in addressed.filter_reason
        assert "retried next run" in bare.filter_reason
        assert st.errors == 2 and st.held == 2 and st.unavailable and "did not answer" in st.notes[0]
        assert cache.data == {}                                     # nothing remembered as a miss
        # next run, SiftMap is back: it asks again and both resolve
        look2 = FakeLookup({"DOWN1": rec(structure="land_residential"),
                            "DOWN2": rec(street="9 Sw 3rd Ave", city="Miami")})
        addressed.filter_reason = bare.filter_reason = ""
        kept2, dropped2, st2 = sm.resolve([addressed, bare], state="FL", cache=cache, lookup=look2)
        assert sorted(look2.calls) == ["DOWN1", "DOWN2"] and st2.filled == 1
        assert [l.case_number for l in dropped2] == ["1"]          # and the land check finally ran on it
        assert "land parcel" in dropped2[0].filter_reason


def test_results_are_cached_and_an_old_miss_is_retried():
    with tempfile.TemporaryDirectory() as tmp:
        cache = _cache(tmp)
        look = FakeLookup({"H1": rec()})
        sm.resolve([listing("1", apn="H1"), listing("2", apn="MISS1")], state="FL", cache=cache, lookup=look)
        assert sorted(look.calls) == ["H1", "MISS1"]
        look2 = FakeLookup({"H1": rec(), "MISS1": rec()})
        _k, _d, st = sm.resolve([listing("1", apn="H1"), listing("2", apn="MISS1")], state="FL",
                                cache=_cache(tmp), lookup=look2)
        assert look2.calls == [] and st.cached == 2                  # served from disk
        # age the miss past its TTL: it is asked again, the hit never is
        c3 = _cache(tmp)
        key = sm.SiftCache.key("FL", "Miami-Dade", "MISS1")
        c3.data[key]["at"] = time.time() - sm.MISS_TTL_SECONDS - 5
        look3 = FakeLookup({"H1": rec(), "MISS1": rec()})
        sm.resolve([listing("1", apn="H1"), listing("2", apn="MISS1")], state="FL", cache=c3, lookup=look3)
        assert look3.calls == ["MISS1"]


def test_multiple_parcels_and_blank_parcels_are_not_looked_up():
    assert sm.parcel_of(listing("1", apn="MULTIPLE PARCELS")) == ""
    assert sm.parcel_of(listing("2", apn="Property Appraiser")) == ""
    assert sm.parcel_of(listing("3", apn="30-4909-011-0380")) == "30-4909-011-0380"


def test_a_different_house_number_for_the_same_parcel_is_counted_and_noted():
    with tempfile.TemporaryDirectory() as tmp:
        look = FakeLookup({"X1": rec(street="159 Ne 6th St Unit 1602", city="Miami", zip_="33132")})
        l = listing("1", street="601 NE 1st AVE", unit="1602", apn="X1")
        kept, _d, st = sm.resolve([l], state="FL", cache=_cache(tmp), lookup=look)
        assert st.house_number_differs == 1 and "differs from SiftMap" in kept[0].warnings[0]


def test_a_matched_parcel_supplies_a_missing_city_and_zip_and_settles_a_review_flag():
    # Hillsborough tax deeds publish a street and no city or ZIP; Flagler and Indian River
    # run the house number into the street name and are flagged for review.
    with tempfile.TemporaryDirectory() as tmp:
        look = FakeLookup({"H1": rec(street="7710 Gray Moss Ln", city="Tampa", zip_="33615"),
                           "F1": rec(street="20 Roxanne Ln", city="Palm Coast", zip_="32164")})
        h = listing("1", street="7710 GRAY MOSS LN", city="", zip_="", apn="H1")
        f = listing("2", street="20ROXANNE LN", city="Palm Coast", zip_="32164", apn="F1")
        f.raw["review_reason"] = "the county's address looks malformed"
        unmatched = listing("3", street="9ROSE CT", apn="NOPE1")
        unmatched.raw["review_reason"] = "the county's address looks malformed"
        kept, _d, _st = sm.resolve([h, f, unmatched], state="FL", cache=_cache(tmp), lookup=look)
        assert (h.city, h.zip) == ("Tampa", "33615")
        assert "review_reason" not in f.raw                        # SiftMap's spelling will ship
        assert "review_reason" in unmatched.raw                    # no match: the flag stays

def test_canonicalize_ships_siftmaps_spelling_on_copies_and_leaves_the_ledger_keys_alone():
    orig = listing("1", street="5300 NW 87th AVE", unit="1406", city="Miami", zip_="33178")
    orig.siftmap = rec(street="5300 Nw 87th Ave # 1406", city="Doral")
    other = listing("2", street="1 TEST ST")                       # no SiftMap record: unchanged
    key_before = normalize.merge_key(orig.street, orig.unit, orig.zip, orig.sale_date)

    out = sm.canonicalize([orig, other])
    assert out[0] is not orig and out[1] is not other
    assert (out[0].street, out[0].unit, out[0].city) == ("5300 Nw 87th Ave # 1406", "", "Doral")
    assert (out[1].street, out[1].city) == ("1 TEST ST", "Miami")
    assert sm.changed([orig, other], out) == 1

    # the originals, which the ledger commits from, are untouched, so their key is the county's
    assert (orig.street, orig.unit, orig.city) == ("5300 NW 87th AVE", "1406", "Miami")
    assert normalize.merge_key(orig.street, orig.unit, orig.zip, orig.sale_date) == key_before
    # and copying must not alias the mutable fields
    out[0].raw["x"] = 1
    out[0].warnings.append("w")
    assert "x" not in orig.raw and not orig.warnings


def test_canonicalize_keeps_the_house_number_when_siftmap_holds_the_parcel_under_a_bare_street():
    # Venango 925 W FIRST STREET, parcel 16,012.-115..-000: SiftMap stores it as "Cowell Ave".
    l = listing("1", street="925 W FIRST STREET", city="OIL CITY", zip_="16301")
    l.siftmap = rec(street="Cowell Ave", city="Oil City")
    out = sm.canonicalize([l])[0]
    assert out.street == "925 W FIRST STREET"
    assert (out.city, out.zip) == ("OIL CITY", "16301")      # the county's whole address ships


def test_philadelphia_opa_numbers_are_searched_in_siftmaps_dashed_shape():
    # Fardeen 2026-12-06: 882923790 is stored as 88-2923790; SiftMap's APN search finds only that form.
    assert sm.state_variants("PA", "Philadelphia", "882923790") == ["88-2923790"]
    assert sm.state_variants("PA", "Philadelphia County", "882923790") == []   # county key is exact
    assert sm.state_variants("PA", "Bucks", "882923790") == []


def test_the_live_lookup_distinguishes_no_record_from_no_answer():
    """lookup_live raises on a non-200 and returns None only on a genuine miss."""
    import sift_address_check as sa

    real = sa.call
    try:
        sa.call = lambda path, method="GET", body=None: (503, "unavailable")
        try:
            sm.lookup_live("30-4909-011-0380", "FL", "Miami-Dade")
        except sm.SiftMapError as exc:
            assert "HTTP 503" in str(exc)
        else:
            raise AssertionError("a 503 must raise, not read as 'no such parcel'")

        sa.call = lambda path, method="GET", body=None: (200, {"data": []})
        assert sm.lookup_live("30-4909-011-0380", "FL", "Miami-Dade") is None   # a real miss
    finally:
        sa.call = real


def test_an_exhausted_time_budget_never_stalls_the_run_and_loses_nothing_cached():
    with tempfile.TemporaryDirectory() as tmp:
        cache = _cache(tmp)
        done = FakeLookup({"A1": rec()})
        sm.resolve([listing("1", apn="A1")], state="FL", cache=cache, lookup=done)      # A1 is now cached
        cache = _cache(tmp)
        look = FakeLookup({"B1": rec(), "C1": rec()})
        addressed = listing("2", apn="B1")
        bare = listing("3", street="", apn="C1", needs=True)
        kept, dropped, st = sm.resolve([listing("1", apn="A1"), addressed, bare], state="FL",
                                       cache=cache, lookup=look, budget=-1)
        assert look.calls == []                                      # out of time: nothing asked
        assert st.cached == 1 and st.errors == 2 and st.held == 2 and st.unavailable
        assert "budget" in st.notes[0]
        assert [l.case_number for l in kept] == ["1"]                # the cached one still ships
        assert addressed in dropped and bare in dropped              # unchecked ones wait for the next run


def test_the_address_route_finds_a_parcel_stored_in_another_dash_pattern_but_never_a_different_parcel():
    """Citrus writes 19E19S020030 01160 0260; SiftMap stores 19e-19s-02-0030-01160-0260 and its
    search only finds the stored form. The address route opens same-house-number candidates and
    accepts one only if its APN equals ours with punctuation removed."""
    import sift_address_check as sa

    details = {
        "1": {"apn": "19e-19s-02-0030-01160-0260", "county": "Citrus", "property_type": "condo"},
        "2": {"apn": "19e-19s-02-0030-99999-9999", "county": "Citrus", "property_type": "condo"},
        "3": {"apn": "19e-19s-02-0030-01160-0260", "county": "Marion", "property_type": "condo"},
    }
    cands = {
        "4060 E Bennett St, Inverness, FL 34453": [
            {"id": "2", "address": "4060 E Bennett St # 2, Inverness, FL 34453"},   # same house, other parcel
            {"id": "9", "address": "77 Other Rd, Inverness, FL 34453"},              # other house: never opened
            {"id": "1", "address": "4060 E Bennett St, Inverness, FL 34453"},
        ],
    }
    opened = []

    def fake_call(path, method="GET", body=None):
        if path.startswith("/properties/search-autocomplete"):
            q = body["search"].lower()                    # the real search is case-insensitive
            hits = {k.lower(): v for k, v in cands.items()}
            return 200, {"data": hits.get(q, [])}         # an APN search finds nothing, as in life
        if path.startswith("/properties/detail/"):
            i = path.rstrip("/").split("/")[-1]
            opened.append(i)
            return 200, details[i]
        raise AssertionError(path)

    real = sa.call
    sa.call = fake_call
    try:
        addr = {"street": "4060 E BENNETT ST", "city": "Inverness", "zip": "34453"}
        got = sm.lookup_live("19E19S020030 01160 0260", "FL", "Citrus", addr)
        assert got and got["street"] == "4060 E Bennett St" and got["structure"] == "condo"
        assert "9" not in opened                                   # a different house number is never opened
        # a parcel number that belongs to nobody at this address is refused, not guessed
        assert sm.lookup_live("11E11S111111 11111 1111", "FL", "Citrus", addr) is None
        # the right APN under the wrong county is refused as well
        cands["4060 E Bennett St, Inverness, FL 34453"] = [
            {"id": "3", "address": "4060 E Bennett St, Inverness, FL 34453"}]
        assert sm.lookup_live("19E19S020030 01160 0260", "FL", "Citrus", addr) is None
        # no address, no address route: only the parcel search runs
        opened.clear()
        assert sm.lookup_live("19E19S020030 01160 0260", "FL", "Citrus", None) is None and opened == []
    finally:
        sa.call = real


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
