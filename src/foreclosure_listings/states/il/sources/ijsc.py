"""Intercounty Judicial Sales Corporation -- Illinois foreclosure sales.

A WordPress page with one footable table (``#footable_*``) that holds every row:
571 on 2026-12-03, no pagination. The address is a single string ("125 Graymoor Ln.,
Olympia Fields, IL 60461") and the City column is empty.

The Status column decides what a row is: Cancelled, To Plaintiff and Third Party mean
the sale is off or already done, so they are filtered with that reason. When a sale is
Continued, the Continued Date column holds the date it will actually run.
"""

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il import _tables
from foreclosure_listings.states.il.counties import canonical, is_county

SPEC = next(s for s in SOURCES if s.key == "ijsc")
URL = SPEC.common_url

EXPECTED_HEADER = (
    "sale date", "continued date", "sale time", "county", "case number", "file number",
    "firm name", "property address", "city", "property zip", "status", "bid amount",
    "successful bidder", "practice area", "alt sale time",
)

VALIDATORS = {
    "sale date": shape.is_date,
    "county": is_county,
    "property address": shape.looks_like_street,
}

DEAD_STATUSES = {
    "cancelled": "cancelled", "canceled": "cancelled",
    "to plaintiff": "already sold to the plaintiff",
    "third party": "already sold to a third party",
}


def fetch(ctx):
    doc = transports.get_html(ctx, SPEC.key, URL, seq=0)
    doc.request["result_page"] = 1
    return [doc]


def _read(doc):
    soup = BeautifulSoup(doc.text, "html.parser")
    table = soup.find("table", id=lambda i: bool(i) and i.startswith("footable"))
    return None if table is None else _tables.read_table(table)


def _to_listing(row, _href, sha, index):
    status = row.get("status", "")
    moved = row.get("continued date", "")
    raw_date = moved or row.get("sale date", "")
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date is empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    street, city, state, zipcode = normalize.split_address_block(row.get("property address", ""))
    warnings = []
    if state.upper() in ("LL", "1L"):
        warnings.append(f"state typed {state!r}, read as IL")
        state = "IL"
    if state and state != "IL":
        return None, "WRONG_STATE", f"address says {state!r}"
    street, unit = normalize.extract_unit(street)
    no_address = not street

    
    if moved:
        warnings.append(f"continued from {row.get('sale date', '')}")
    listing = Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index,
        county=canonical(row.get("county", "")), sale_date=sale_date, sale_date_raw=raw_date,
        sale_time=row.get("sale time", ""), street=street, unit=unit,
        city=city or row.get("city", ""), state="IL",
        zip=normalize.zip5(zipcode or row.get("property zip", "")),
        case_number=row.get("case number", ""),
        opening_bid=normalize.parse_money(row.get("bid amount", "")),
        raw=dict(row), warnings=warnings,
    )
    reason = DEAD_STATUSES.get(status.lower())
    if no_address:
        # UCC and other personal-property sales carry no address at all. Read fine, nothing to ship.
        listing.filter_reason = "the selling officer published no property address for this sale"
        # Never shipped; a placeholder keeps these rows from colliding as duplicates of each other.
        listing.street = f"(no address) row {index} {row.get('case number', '')}"
    elif reason:
        listing.filter_reason = f"the selling officer lists this sale as {status}: {reason}"
    return listing, "", ""


def parse(docs, ctx) -> ParseOutcome:
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing)
