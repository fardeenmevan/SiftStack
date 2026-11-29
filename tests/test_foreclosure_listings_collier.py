"""Collier source: defendant -> parcel matching and cache rules. No network."""
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from foreclosure_listings.states.fl.sources import collier as c  # noqa: E402
from foreclosure_listings.models import Listing  # noqa: E402

UC = {"0": "VACANT RESIDENTIAL", "1": "SINGLE FAMILY RESIDENTIAL"}


def row(folio, owner1, site="1 MAIN ST", uc="1", imp="100000", mail2="", **kw):
    r = {"Folio": folio, "ParcelId": folio, "OwnerLine1": owner1, "OwnerLine2": mail2,
         "UseCode": uc, "ImprovementsJustValue": imp, "SiteStreetAddress": site,
         "SiteStreetNumber": site.split()[0], "SiteStreetName": site.split()[1],
         "SiteCity": "NAPLES", "SiteZipCode": "34120"}
    r.update(kw)
    return r


def party(last, first="", kind="Defendant"):
    full = f"{last}, {first}" if first else last
    return {"partyType": kind, "lastName": last, "firstName": first, "fullName": full}


def lst():
    return Listing(source="collier")


def test_person_matches_last_first_and_middle():
    kind, key = c.classify_party(party("Lageman", "Char"))
    assert c.party_matches(kind, key, ["LAGEMAN, CHAR P"])
    assert not c.party_matches(kind, key, ["LAGEMAN, CHARLES"])
    assert not c.party_matches(kind, key, ["SMITH, CHAR"])


def test_co_defendants_are_never_owners():
    for name in ("Unknown Spouse Of A B", "United States Of America", "Cypress Trace Condominium",
                 "Wells Fargo Bank", "Unknown Tenant 1", "Golden Gate Estates Area Civic Association"):
        assert c.classify_party(party(name)) == (None, ""), name


def test_entity_matches_by_normalized_name():
    kind, key = c.classify_party(party("Sorrento 72 Llc"))
    assert kind == "entity" and c.party_matches(kind, key, ["SORRENTO 72 LLC"])
    assert not c.party_matches(kind, key, ["SORRENTO 73 LLC"])


def test_land_only_is_dropped():
    ps = [party("Lageman", "Char")]
    roll = [row("1", "LAGEMAN, CHAR P", uc="0", imp="0")]
    street, why = c._address_for(lst(), ps, roll, UC)
    assert not street and "land" in why


def test_spouse_confirmation_beats_a_namesake():
    ps = [party("Nash", "Kevin"), party("Nash", "Megan")]
    roll = [row("1", "NASH, KEVIN M", site="10 OAK CIR", OwnerLine2="NASH, MEGAN A"),
            row("2", "NASH, KEVIN", site="99 ELM ST")]
    l = lst()
    street, why = c._address_for(l, ps, roll, UC)
    assert street.startswith("10 Oak") and not why
    assert l.raw["matched_defendants"] == 2


def test_tie_is_ambiguous_not_guessed():
    ps = [party("Smith", "John")]
    roll = [row("1", "SMITH, JOHN", site="1 A ST"), row("2", "SMITH, JOHN", site="2 B ST")]
    l = lst()
    street, why = c._address_for(l, ps, roll, UC)
    assert not street and why.startswith("ambiguous") and len(l.raw["candidates"]) == 2


def test_owner_occupied_breaks_a_tie():
    ps = [party("Smith", "John")]
    roll = [row("1", "SMITH, JOHN", site="1 A ST", mail2="1 A ST"),
            row("2", "SMITH, JOHN", site="2 B ST", mail2="PO BOX 9")]
    street, why = c._address_for(lst(), ps, roll, UC)
    assert street.startswith("1 A") and not why


def test_no_match_has_a_reason():
    street, why = c._address_for(lst(), [party("Zed", "Q")], [row("1", "SMITH, JOHN")], UC)
    assert not street and "no parcel" in why


def test_street_is_title_cased_and_standardized():
    l = lst()
    c._address_for(l, [party("Smith", "John")], [row("1", "SMITH, JOHN", site="5690 AGOSTINO WAY")], UC)
    assert l.street == "5690 Agostino Way" and l.city == "Naples" and l.zip == "34120"


def test_ensure_roll_never_redownloads_the_same_day():
    tmp_path = Path(tempfile.mkdtemp())
    folder = tmp_path / "collier"
    folder.mkdir()
    for n in ("int_parcels", "int_usecodes"):
        (folder / f"{n}_2026-11-29.zip").write_bytes(b"PK")

    class Boom:
        def get(self, *a, **k):
            raise AssertionError("downloaded again")

    p, u, d, warn = c.ensure_roll(tmp_path, "2026-11-29", session=Boom())
    assert p and u and d == "2026-11-29" and not warn


def test_ensure_roll_falls_back_to_cache_and_says_so():
    tmp_path = Path(tempfile.mkdtemp())
    folder = tmp_path / "collier"
    folder.mkdir()
    for n in ("int_parcels", "int_usecodes"):
        (folder / f"{n}_2026-11-10.zip").write_bytes(b"PK")

    class Down:
        def get(self, *a, **k):
            raise RuntimeError("offline")

    p, u, d, warn = c.ensure_roll(tmp_path, "2026-11-29", session=Down())
    assert d == "2026-11-10" and "not downloaded" in warn and "cached" in warn


def test_slice_roll_keeps_only_possible_owners():
    tmp_path = Path(tempfile.mkdtemp())
    cols = c.SLICE_COLS
    lines = [",".join(cols)]
    for i in range(c.MIN_ROLL_ROWS + 5):
        r = {k: "" for k in cols}
        r.update(Folio=str(i), ParcelId=str(i), OwnerLine1="DOE, JANE" if i != 7 else "LAGEMAN, CHAR P")
        lines.append(",".join('"%s"' % r[k] for k in cols))
    zp = tmp_path / "p.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("int_parcels.csv", "\n".join(lines))
    text, scanned = c.slice_roll(zp, [c.classify_party(party("Lageman", "Char"))])
    assert scanned > c.MIN_ROLL_ROWS and text.count("\n") == 2 and "LAGEMAN" in text


def test_a_recent_roll_is_reused_without_downloading():
    tmp_path = Path(tempfile.mkdtemp())
    folder = tmp_path / "collier"
    folder.mkdir()
    for n in ("int_parcels", "int_usecodes"):
        (folder / f"{n}_2026-11-25.zip").write_bytes(b"PK")

    class Boom:
        def get(self, *a, **k):
            raise AssertionError("downloaded although a 4-day-old roll was cached")

    p, u, d, warn = c.ensure_roll(tmp_path, "2026-11-29", session=Boom())
    assert d == "2026-11-25" and not warn


def test_manual_match_is_found_by_case_base_and_builds_a_unit():
    manual = {"11-2026-CC-002270": {"case_number": "11-2026-CC-002270", "parcel": "76060320000",
                                    "street": "540 S COLLIER BLVD", "unit": "211",
                                    "city": "MARCO ISLAND", "zip": "34145", "owner": "SURF CLUB"}}
    row = c.manual_for("11-2026-CC-002270-0001-01", manual)
    assert row is not None and c.manual_for("11-2026-CC-002271-0001-01", manual) is None
    res = c.manual_result(row)
    assert res["street"] == "540 S Collier Blvd" and res["unit"] == "211" and res["city"] == "Marco Island"
    l = lst()
    c.apply_result(l, res)
    assert l.street == "540 S Collier Blvd" and l.unit == "211" and l.raw["parcel_id"] == "76060320000"
    assert "operator-confirmed" in l.raw["matched_by"]


def test_result_round_trips_through_json_for_the_case_cache():
    import json
    res = c.resolve_case([party("Smith", "John")], [row("1", "SMITH, JOHN", site="1 A ST")], UC)
    assert json.loads(json.dumps(res)) == res and res["status"] == "addressed"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)} tests passed")
