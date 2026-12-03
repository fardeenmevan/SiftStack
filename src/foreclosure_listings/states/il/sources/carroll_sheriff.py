"""Carroll County Sheriff -- Illinois foreclosure sales.

A table of Date, Case #, "Name / Address", Status. The cell reads
"4 Hill St. Savanna / PHH Mortgage vs. Rodney Lamar": the address (street and city, no comma, no
ZIP) comes first, then " / ", then the parties. Status "Continued to 02/17/26" is the date the
sale will really run. Blank padding rows are skipped. The county page was last edited in early
2026, so on 2026-12-03 every row is in the past and the source ships nothing (``may_be_empty``).
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _simple, _tables, addr

SPEC = next(s for s in SOURCES if s.key == "carroll_sheriff")
URL = SPEC.common_url
EXPECTED_HEADER = ("date", "case #", "name address", "status")
VALIDATORS = {"date": shape.is_date}
_CONT_RE = re.compile(r"continued to (\d{1,2}/\d{1,2}/\d{2,4})", re.I)


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, URL)]


def _read(doc):
    for table in BeautifulSoup(doc.text, "html.parser").find_all("table"):
        first = table.find("tr")
        head = [c.get_text(" ", strip=True) for c in first.find_all(["th", "td"])] if first else []
        if head and head[0].lower() == "date" and len(head) == 4:
            return _tables.read_table(table)
    return None


def _to_listing(row, _href, sha, index):
    status = row.get("status", "")
    cont = _CONT_RE.search(status)
    raw_date = cont.group(1) if cont else row.get("date", "")
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    address, _, parties = row.get("name address", "").partition(" / ")
    street, city, zipcode, flag = addr.split_street_city(address)
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    listing = Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Carroll",
        sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit, city=city,
        state="IL", zip=zipcode, case_number=row.get("case #", ""),
        raw=dict(row), warnings=[flag] if flag else [],
    )
    if "cancel" in status.lower():
        listing.filter_reason = f"the county lists this sale as {status}"
    return listing, "", ""


def parse(docs, ctx) -> ParseOutcome:
    # Blank padding rows (all four cells empty) are not records.
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing,
                         row_filter=lambda cells: any(cells))
