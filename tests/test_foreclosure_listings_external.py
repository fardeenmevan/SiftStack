"""The one-way link to the Auction-Pipeline's auction.com and Xome databases.

Every test builds throwaway SQLite files shaped like the two real scrapers'
tables, so nothing here touches C:\\Work or the network.

Run:  python tests/test_foreclosure_listings_external.py
"""

import json
import os
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import external_seen, ledger as ledger_mod  # noqa: E402
from foreclosure_listings.models import Listing  # noqa: E402

TODAY = date(2026, 11, 6)
SALE = date(2026, 12, 15)


def L(**kw):
    base = dict(source="better_choice", street="613 Bell Ridge Rd", city="Kingsport",
                state="TN", zip="37665", county="Sullivan", sale_date=SALE,
                case_number="1154-3664A")
    base.update(kw)
    return Listing(**base)


def _dbs(auction_rows=(), xome_rows=()):
    d = Path(tempfile.mkdtemp())
    a, x = d / "auction-tracker.db", d / "xome_tracker.db"
    con = sqlite3.connect(a)
    con.execute("CREATE TABLE seen_listings (listing_key TEXT PRIMARY KEY, listing_id TEXT, "
                "listing_page_path TEXT, auction_date TEXT, full_address TEXT, "
                "property_state TEXT, property_county TEXT, first_seen_utc TEXT, "
                "last_seen_utc TEXT, times_seen INTEGER, first_seen_run_id INTEGER)")
    for i, (addr, st, county, sale) in enumerate(auction_rows):
        con.execute("INSERT INTO seen_listings VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (f"k{i}", str(i), f"/details/x-{i}", sale, addr, st, county,
                     "2026-11-02T07:40:19+00:00", "2026-11-06T07:40:19+00:00", 1, 1))
    con.commit(); con.close()
    con = sqlite3.connect(x)
    con.execute("CREATE TABLE seen (dedupe_key TEXT PRIMARY KEY, property_url TEXT NOT NULL, "
                "auction_date TEXT, listing_id TEXT, first_seen TEXT NOT NULL, "
                "last_seen TEXT NOT NULL, row_json TEXT NOT NULL)")
    for i, row in enumerate(xome_rows):
        con.execute("INSERT INTO seen VALUES (?,?,?,?,?,?,?)",
                    (f"x{i}", row.get("Property URL", f"xome.com/{i}"), row["Auction Date"],
                     str(i), "2026-11-01T00:00:00", "2026-11-05T00:00:00", json.dumps(row)))
    con.commit(); con.close()
    return a, x


def _run(listings, a, x, state="TN"):
    seen = external_seen.load(state, auction_com_db=a, xome_db=x)
    book = ledger_mod.Ledger(Path(tempfile.mkdtemp()) / "ledger.json")
    ship, stats, verdicts = ledger_mod.apply(book, listings, today=TODAY,
                                             run_date="2026-11-06", external=seen)
    return ship, stats, verdicts, book, seen


def test_same_house_same_date_on_auction_com_is_not_shipped():
    a, x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan", "12-15-2026")])
    ship, stats, _v, _b, _s = _run([L()], a, x)
    assert ship == [] and stats.external == 1 and stats.new == 0
    reason = stats.suppressed[0]["Reason"]
    assert "auction.com" in reason and "2026-11-02" in reason


def test_a_different_sale_date_still_ships():
    # A reschedule is a new lead under this ledger's own rule.
    a, x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan", "11-20-2026")])
    ship, stats, _v, _b, _s = _run([L()], a, x)
    assert len(ship) == 1 and stats.external == 0


def test_xome_is_matched_too_and_spelling_does_not_matter():
    a, x = _dbs(xome_rows=[{"Property Address": "613 Bell Ridge Road", "Property Zip": "37665",
                            "Property State": "TN", "Property County": "SULLIVAN",
                            "Auction Date": "12-15-2026"}])
    ship, stats, _v, _b, _s = _run([L()], a, x)
    assert ship == [] and stats.external == 1
    assert "xome" in stats.suppressed[0]["Reason"]


def test_a_zipless_row_matches_on_state_and_county():
    a, x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan County", "12-15-2026")])
    ship, stats, _v, _b, _s = _run([L(zip="")], a, x)
    assert ship == [] and stats.external == 1


def test_a_zipless_row_in_another_county_ships():
    a, x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan", "12-15-2026")])
    ship, _st, _v, _b, _s = _run([L(zip="", county="Hawkins")], a, x)
    assert len(ship) == 1


def test_another_state_is_not_loaded():
    a, x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan", "12-15-2026")])
    seen = external_seen.load("AL", auction_com_db=a, xome_db=x)
    assert seen.loaded["auction.com"] == 0 and seen.match(L(state="AL")) is None


def test_a_different_unit_is_not_collapsed():
    a, x = _dbs([("10 River Rd, Boston, MA 02101", "MA", "Suffolk", "12-15-2026")])
    ship, _st, _v, _b, _s = _run(
        [L(street="10 River Rd", unit="4", city="Boston", state="MA", zip="02101",
           county="Suffolk")], a, x, state="MA")
    assert len(ship) == 1


def test_suppressed_house_is_recorded_as_known_but_not_emitted():
    a, x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan", "12-15-2026")])
    _ship, _st, verdicts, book, _s = _run([L()], a, x)
    ledger_mod.commit(book, verdicts, run_date="2026-11-06")
    entry = next(iter(book.entries.values()))
    assert entry["emitted_run"] is None and "auction.com" in entry["external"]
    # Next run, with the other system silent, it is simply known.
    ship2, stats2, _ = ledger_mod.apply(book, [L()], today=TODAY, run_date="2026-11-07")
    assert ship2 == [] and stats2.known == 1


def test_a_missing_database_is_reported_not_fatal():
    a, _x = _dbs([("613 BELL RIDGE RD, KINGSPORT, TN 37665", "TN", "Sullivan", "12-15-2026")])
    seen = external_seen.load("TN", auction_com_db=a, xome_db=Path(tempfile.mkdtemp()) / "nope.db")
    assert seen.loaded["auction.com"] == 1 and "xome" not in seen.loaded
    assert any("xome" in p and "NOT" in p for p in seen.problems)
    assert seen.match(L()) is not None


def test_without_external_nothing_changes():
    book = ledger_mod.Ledger(Path(tempfile.mkdtemp()) / "ledger.json")
    ship, stats, _ = ledger_mod.apply(book, [L()], today=TODAY, run_date="2026-11-06")
    assert len(ship) == 1 and stats.external == 0


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
