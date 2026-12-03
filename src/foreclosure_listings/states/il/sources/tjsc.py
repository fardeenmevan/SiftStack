"""The Judicial Sales Corporation -- Illinois foreclosure sales.

One static page, one table (``#basic-datatables``), every upcoming sale in it:
595 rows on 2026-12-03 with address, city, county and ZIP already split into their
own columns, so this is the cleanest Illinois source. A sale whose "Sold To" cell
is filled has already happened and is filtered with that reason.
"""

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il import _tables
from foreclosure_listings.states.il.counties import canonical, is_county

SPEC = next(s for s in SOURCES if s.key == "tjsc")
URL = SPEC.common_url
TABLE_ID = "basic-datatables"

EXPECTED_HEADER = (
    "sale date", "sale time", "file number", "case number", "firm name", "address",
    "city", "county", "zip code", "opening bid", "required down", "sale amount",
    "continuance", "sold to",
)

VALIDATORS = {
    "sale date": shape.is_date,
    "county": is_county,
    "zip code": shape.is_zip5,
    "address": shape.looks_like_street,
}


def fetch(ctx):
    doc = transports.get_html(ctx, SPEC.key, URL, seq=0)
    doc.request["result_page"] = 1
    return [doc]


def _read(doc):
    table = BeautifulSoup(doc.text, "html.parser").find("table", id=TABLE_ID)
    return None if table is None else _tables.read_table(table)


def _to_listing(row, _href, sha, index):
    raw_date = row.get("sale date", "")
    sale_date = normalize.parse_date(raw_date)
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date is empty"
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    street, unit = normalize.extract_unit(row.get("address", ""))
    if not street:
        return None, "NO_STREET", "address is empty"

    warnings = []
    if row.get("continuance"):
        warnings.append(f"continuance noted: {row['continuance']}")
    listing = Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index,
        county=canonical(row.get("county", "")), sale_date=sale_date, sale_date_raw=raw_date,
        sale_time=row.get("sale time", ""), street=street, unit=unit,
        city=row.get("city", ""), state="IL", zip=normalize.zip5(row.get("zip code", "")),
        case_number=row.get("case number", ""),
        opening_bid=normalize.parse_money(row.get("opening bid", "")),
        raw=dict(row), warnings=warnings,
    )
    if row.get("sold to"):
        listing.filter_reason = f"already sold to {row['sold to']}"
    return listing, "", ""


def parse(docs, ctx) -> ParseOutcome:
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing)
