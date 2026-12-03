"""Kane County Sheriff -- Illinois foreclosure sales, from one PDF table.

Columns: Sale Yr, Sales Date, Chancery#, Sheriff's#, Property Address, Judgment Amt. The PDF
extracts one column at a time, so rows are rebuilt by y position (``_pdf.rows``). The address
cell is "333 GRANT PL Aurora": street and city with no comma and no ZIP. A line that starts like
a row (a date) but does not match the full pattern is rejected, not skipped.
"""

import re

from foreclosure_listings import normalize
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _pdf, _simple, addr

SPEC = next(s for s in SOURCES if s.key == "kane_sheriff")
URL = SPEC.common_url

_ROW_RE = re.compile(
    r"^(?:\d{4}\s+)?(\d{1,2}/\d{1,2}/\d{4})\s+(\S+)\s+(\S+)\s+(.+?)\s+([\d,]+\.\d{2})$")
_STARTS_LIKE_ROW = re.compile(r"^(?:\d{4}\s+)?\d{1,2}/\d{1,2}/\d{4}\b")


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, URL, kind="pdf")]


def parse(docs, ctx) -> ParseOutcome:
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out = ParseOutcome(source=SPEC.key)
        out.shape_errors.append("no PDF was fetched")
        return out
    lines = _pdf.rows(doc.body)
    head = " ".join(lines[:15])
    if "Property Address" not in head or "Sales Date" not in head:
        out = ParseOutcome(source=SPEC.key)
        out.shape_errors.append("the Kane list header (Sales Date / Property Address) is gone")
        return out
    items = []
    for n, line in enumerate(lines):
        if not _STARTS_LIKE_ROW.match(line):
            continue
        m = _ROW_RE.match(line)
        if not m:
            items.append((n, None, f"row does not match the Kane layout: {line[:80]!r}"))
            continue
        items.append((n, {"sale date": m.group(1), "chancery": m.group(2),
                          "sheriff": m.group(3), "address": m.group(4), "judgment": m.group(5)}))
    return _simple.finish(SPEC, doc, ctx, items, _to_listing,
                          header=("sale date", "chancery", "sheriff", "address", "judgment"))


def _to_listing(row, sha, index):
    sale_date = normalize.parse_date(row["sale date"])
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {row['sale date']!r}"
    street, city, zipcode, flag = addr.split_street_city(row["address"])
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Kane", sale_date=sale_date,
        sale_date_raw=row["sale date"], street=street, unit=unit, city=city, state="IL",
        zip=zipcode, case_number=row["chancery"], raw=dict(row),
        warnings=[flag] if flag else [],
    ), "", ""
