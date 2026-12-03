"""Ogle County Sheriff -- Illinois foreclosure sales.

A table of Date, Number, "Name/Address". The cell reads
"U.S. Bank National Assocation v. Cox, 105 E. Diamond Street, Byron, IL 61010  CONTINUED": the
parties, then the full address, then an optional status word. The address starts at the first
", <digits>" after the " v. ". CANCELLED is filtered. CONTINUED carries no new date, so the sale
cannot be scheduled from this page and is filtered too. The URL names the year
(``sheriff_sales_2026.php``) and has to be changed each January.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _simple, _tables

SPEC = next(s for s in SOURCES if s.key == "ogle_sheriff")
URL = SPEC.common_url
EXPECTED_HEADER = ("date", "number", "name address")
VALIDATORS = {"date": shape.is_date}

_STATUS_RE = re.compile(r"\s+(CONTINUED|CANCELLED|CANCELED|POSTPONED)\s*$", re.I)
_ADDR_RE = re.compile(r"\sv\.?\s.*?,\s*(\d[^,]*,\s*[A-Za-z .'-]+,\s*IL\s*\d{5})", re.I)


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, URL)]


def _read(doc):
    for table in BeautifulSoup(doc.text, "html.parser").find_all("table"):
        head = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if head and head[0].lower() == "date" and "Number" in head:
            return _tables.read_table(table)
    return None


def _to_listing(row, _href, sha, index):
    raw_date = row.get("date", "")
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    cell = row.get("name address", "")
    sm = _STATUS_RE.search(cell)
    status = sm.group(1).upper() if sm else ""
    cell = _STATUS_RE.sub("", cell)
    am = _ADDR_RE.search(cell)
    if not am:
        return None, "NO_STREET", f"no address found in {cell[:80]!r}"
    street, city, state, zipcode = normalize.split_address_block(am.group(1))
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    listing = Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Ogle", sale_date=sale_date,
        sale_date_raw=raw_date, street=street, unit=unit, city=city, state="IL", zip=zipcode,
        case_number=row.get("number", ""), raw=dict(row),
    )
    if status in ("CANCELLED", "CANCELED"):
        listing.filter_reason = "the county lists this sale as cancelled"
    elif status in ("CONTINUED", "POSTPONED"):
        listing.filter_reason = f"the county lists this sale as {status.lower()} with no new date"
    return listing, "", ""


def parse(docs, ctx) -> ParseOutcome:
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing)
