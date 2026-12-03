"""Houses the Auction-Pipeline (auction.com + Xome + ROUP) has already delivered.

Fardeen runs a second system, ``C:\\Work\\Auction-Pipeline``, that scrapes
auction.com and Xome into its own skip-trace file. Many of the houses this
pipeline finds on law-firm sites are listed there too, often days earlier:
measured 2026-11-06, 1,224 of 3,026 AL/TN/MA ledger properties also sat in one
of those scrapers with the SAME sale date, and in 747 of them the other system
had it first. Every one of those was a second paid skip trace on one owner.

ROUP (roup.com, the county-sheriff auction platform, Illinois above all) was added 2026-12-04 and
is read the same way from ``C:/Work/roup_daily_scraper``. This module reads the scrapers' dedupe databases READ-ONLY and answers one
question: has this house, with this sale date, already gone out through the
other system? The connection is one-way on purpose (Fardeen, 2026-11-06): the
Auction-Pipeline is untouched and does not learn what this pipeline shipped.

Matching follows this ledger's own rules so the two systems agree on what a
"new lead" is:

* **Same sale date only.** A house the other system had with a different date
  is a reschedule, which ships as a new lead here (2026-10-14 rule), so it
  is not suppressed.
* **Street + ZIP**, or street + state + county when a row has no ZIP.
* **A unit must match too.** Only an exact street-plus-unit match suppresses,
  so two condos in one building are never collapsed. A miss here ships the
  row, which is the safe direction.

"Seen" in those databases means the scraper RETURNED the row, not that the
Auction-Pipeline shipped it; a row its cleaner dropped is still suppressed
here. Accepted trade-off, chosen with the operator.

A missing or unreadable database never fails the run. It loads as empty and
the run summary says so out loud, because a silent miss would quietly bring
the duplicates back.
"""

import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from foreclosure_listings import normalize

logger = logging.getLogger(__name__)

AUCTION_COM_DB = Path(os.getenv(
    "AUCTION_COM_TRACKER_DB",
    r"C:\Work\Auction-com-Daily-Scrapper\auction-tracker.db"))
XOME_DB = Path(os.getenv(
    "XOME_TRACKER_DB",
    r"C:\Work\Xome-com-Daily-Scrapper\xome_tracker.db"))
ROUP_DB = Path(os.getenv(
    "ROUP_TRACKER_DB",
    r"C:\Work\roup_daily_scraper\roup_tracker.db"))

_ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\s*$")


def _mdy(value) -> date | None:
    try:
        return datetime.strptime((value or "").strip(), "%m-%d-%Y").date()
    except ValueError:
        return None


def _county(value) -> str:
    text = normalize.clean_text(value or "").upper()
    text = re.sub(r"\s+COUNTY$", "", text)
    return re.sub(r"[^A-Z0-9]", "", text)


def _street_key(street: str, unit: str = "") -> str:
    line = f"{street} {unit}".strip() if unit else (street or "")
    return normalize.normalize_street(line)


@dataclass
class Hit:
    source: str
    first_seen: str
    url: str = ""


@dataclass
class ExternalSeen:
    by_zip: dict = field(default_factory=dict)      # (street, zip5, date) -> Hit
    by_county: dict = field(default_factory=dict)   # (street, ST, county, date) -> Hit
    loaded: dict = field(default_factory=dict)      # source -> rows read
    problems: list = field(default_factory=list)    # human-readable, for the summary

    def _add(self, hit, street, zip_, state, county, sale):
        if not street or not sale:
            return
        z = normalize.zip5(zip_)
        if z:
            self.by_zip.setdefault((street, z, sale), hit)
        c = _county(county)
        if state and c:
            self.by_county.setdefault((street, state.upper(), c, sale), hit)

    def match(self, listing) -> Hit | None:
        """The other system's record of this exact house and sale date."""
        sale = listing.sale_date
        if not sale:
            return None
        street = _street_key(listing.street, listing.unit)
        if not street:
            return None
        z = normalize.zip5(listing.zip)
        if z:
            return self.by_zip.get((street, z, sale))
        c = _county(listing.county)
        if not (listing.state and c):
            return None
        return self.by_county.get((street, listing.state.upper(), c, sale))


def _connect(path: Path):
    # mode=ro: this pipeline must never write to another project's database.
    uri = "file:" + Path(path).resolve().as_posix() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _load_auction_com(seen: ExternalSeen, state: str, path: Path) -> None:
    con = _connect(path)
    try:
        rows = con.execute(
            "SELECT full_address, property_state, property_county, auction_date, "
            "first_seen_utc, listing_page_path FROM seen_listings "
            "WHERE upper(property_state) = ?", (state.upper(),)).fetchall()
    finally:
        con.close()
    n = 0
    for addr, st, county, sale, first, path_ in rows:
        # "613 BELL RIDGE RD, KINGSPORT, TN 37665"
        parts = [p.strip() for p in (addr or "").split(",")]
        if not parts or not parts[0]:
            continue
        m = _ZIP_RE.search(parts[-1]) if len(parts) > 1 else None
        hit = Hit("auction.com", (first or "")[:10],
                  f"auction.com{path_}" if path_ else "")
        seen._add(hit, _street_key(parts[0]), m.group(1) if m else "",
                  st, county, _mdy(sale))
        n += 1
    seen.loaded["auction.com"] = n


def _load_xome(seen: ExternalSeen, state: str, path: Path) -> None:
    con = _connect(path)
    try:
        rows = con.execute("SELECT row_json, first_seen, auction_date FROM seen").fetchall()
    finally:
        con.close()
    n = 0
    for raw, first, sale in rows:
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        if (r.get("Property State") or "").upper() != state.upper():
            continue
        hit = Hit("xome", (first or "")[:10], r.get("Property URL") or "")
        seen._add(hit, _street_key(r.get("Property Address") or ""),
                  r.get("Property Zip") or "", r.get("Property State"),
                  r.get("Property County"), _mdy(sale or r.get("Auction Date")))
        n += 1
    seen.loaded["xome"] = n


def _load_roup(seen: ExternalSeen, state: str, path: Path) -> None:
    """ROUP's ``seen`` table: one row per listing + auction date, the row as JSON.

    Same column names as Xome's rows ("Property Address", "Property Zip", "Property County",
    "Auction Date" as MM-DD-YYYY), so the matching rules are the same. An EMPTY table is reported
    as a problem, not read as "nothing to remove": the tracker has not run yet, and every
    duplicate it would have caught is still being shipped.
    """
    con = _connect(path)
    try:
        total = con.execute("SELECT count(*) FROM seen").fetchone()[0]
        rows = con.execute("SELECT row_json, first_seen, auction_date FROM seen").fetchall()
    finally:
        con.close()
    n = 0
    for raw, first, sale in rows:
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        if (r.get("Property State") or "").upper() != state.upper():
            continue
        hit = Hit("roup", (first or "")[:10], r.get("Property URL") or "")
        seen._add(hit, _street_key(r.get("Property Address") or ""),
                  r.get("Property Zip") or "", r.get("Property State"),
                  r.get("Property County"), _mdy(sale or r.get("Auction Date")))
        n += 1
    seen.loaded["roup"] = n
    if total == 0:
        seen.problems.append(
            f"roup database at {path} has no rows yet (the tracker has not run); "
            "its duplicates are NOT being removed")


def load(state: str, *, auction_com_db: Path = None, xome_db: Path = None,
         roup_db: Path = None) -> ExternalSeen:
    seen = ExternalSeen()
    for name, loader, path in (
        ("auction.com", _load_auction_com, Path(auction_com_db or AUCTION_COM_DB)),
        ("xome", _load_xome, Path(xome_db or XOME_DB)),
        ("roup", _load_roup, Path(roup_db or ROUP_DB)),
    ):
        if not path.exists():
            msg = f"{name} database not found at {path}; its duplicates are NOT being removed"
            logger.warning(msg)
            seen.problems.append(msg)
            continue
        try:
            loader(seen, state, path)
            logger.info("external: %d %s row(s) for %s from %s",
                        seen.loaded.get(name, 0), name, state, path)
        except sqlite3.Error as exc:
            msg = f"{name} database unreadable ({exc}); its duplicates are NOT being removed"
            logger.warning(msg)
            seen.problems.append(msg)
    return seen
