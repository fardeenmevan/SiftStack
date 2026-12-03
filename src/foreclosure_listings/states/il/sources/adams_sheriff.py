"""Adams County Sheriff -- Illinois foreclosure sales.

One small table (Sale Date, Case #, Defendant, Address). The address is "422 York St, Quincy, IL"
with no ZIP. An empty table is a legitimate answer; the adapter proves the page was read by
requiring the table header to be there.
"""

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _simple, _tables

SPEC = next(s for s in SOURCES if s.key == "adams_sheriff")
URL = SPEC.common_url
EXPECTED_HEADER = ("sale date", "case #", "defendant", "address")
VALIDATORS = {"sale date": shape.is_date}


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, URL)]


def _read(doc):
    for table in BeautifulSoup(doc.text, "html.parser").find_all("table"):
        first = table.find("tr")
        head = [c.get_text(" ", strip=True) for c in first.find_all(["th", "td"])] if first else []
        if head and head[0].lower() == "sale date":
            return _tables.read_table(table)
    return None


def _to_listing(row, _href, sha, index):
    raw_date = row.get("sale date", "")
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, ("NO_SALE_DATE" if not raw_date else "UNPARSEABLE_DATE"), f"sale date {raw_date!r}"
    street, city, state, zipcode = normalize.split_address_block(row.get("address", ""))
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Adams", sale_date=sale_date,
        sale_date_raw=raw_date, street=street, unit=unit, city=city, state="IL", zip=zipcode,
        case_number=row.get("case #", ""), raw=dict(row),
    ), "", ""


def parse(docs, ctx) -> ParseOutcome:
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing)
