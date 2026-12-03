"""Will County Sheriff, Illinois -- foreclosure sales.

A Joomla Fabrik list (``#list_5_com_fabrik_5``). The default page size is 25; asking
for ``limit5=100`` returns 100 rows and ``limitstart5`` moves through the rest. The
page states "Page N of M", which is the stop condition and is asserted at the end:
the number of rows read must be what those pages hold. The list has no state, ZIP or
county column (it is Will County's own sheriff), and a "No records" placeholder row
sits above the data and is skipped.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il import _tables

SPEC = next(s for s in SOURCES if s.key == "will_sheriff")
URL = SPEC.common_url
SITE = "https://willcosheriff.org"
TABLE_ID = "list_5_com_fabrik_5"
PAGE_SIZE = 100

EXPECTED_HEADER = ("case number", "common street address", "city", "date of sale",
                   "opening bid amount", "", "")
VALIDATORS = {"date of sale": shape.is_date, "common street address": shape.looks_like_street}

_PAGES_RE = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)", re.I)


def fetch(ctx):
    docs, total_pages, page = [], 1, 0
    while page < total_pages:
        if page >= ctx.max_pages:
            raise SourceFetchError(f"more than {ctx.max_pages} pages; refusing to keep paging")
        doc = ctx.http.get(SPEC.key, URL, seq=page,
                           params={"limit5": PAGE_SIZE, "limitstart5": page * PAGE_SIZE})
        m = _PAGES_RE.search(doc.text)
        if not m:
            raise SourceFetchError("the Fabrik list no longer states 'Page N of M'")
        total_pages = int(m.group(2))
        doc.request["result_page"] = page + 1
        docs.append(doc)
        page += 1
    return docs


def _read(doc):
    table = BeautifulSoup(doc.text, "html.parser").find("table", id=TABLE_ID)
    return None if table is None else _tables.read_table(table)


def _to_listing(row, href, sha, index):
    raw_date = row.get("date of sale", "")
    sale_date = normalize.parse_date(raw_date)
    if not raw_date:
        return None, "NO_SALE_DATE", "date of sale is empty"
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    street, unit = normalize.extract_unit(row.get("common street address", ""))
    if not street:
        return None, "NO_STREET", "street is empty"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Will",
        sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit,
        city=row.get("city", ""), state="IL", zip="",
        case_number=row.get("case number", ""),
        opening_bid=normalize.parse_money(row.get("opening bid amount", "")),
        listing_url=(SITE + href) if href.startswith("/") else href, raw=dict(row),
    ), "", ""


def parse(docs, ctx) -> ParseOutcome:
    # The "No records" placeholder row has a single cell.
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing,
                         row_filter=lambda cells: len(cells) > 1)
