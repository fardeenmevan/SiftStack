"""McHenry County Sheriff -- Illinois foreclosure sales, from one PDF with a stable URL.

Columns: Type, Sale Date, Case #, Case Name, Common Address, Judgement Amount. On 2026-12-03 the
list is EMPTY (header and a "Last Updated" line only). The adapter proves the header row is
present, so an empty list passes (``may_be_empty``) and a layout change fails.
"""

import re

from foreclosure_listings import normalize
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _pdf, _simple

SPEC = next(s for s in SOURCES if s.key == "mchenry_sheriff")
URL = SPEC.common_url

# Type, date, case number, then the case name and address as one run, then the amount.
_ROW_RE = re.compile(
    r"^(\S+)\s+(\d{1,2}/\d{1,2}/\d{4})\s+(\S+)\s+(.+?),\s*([^,]*\d[^,]*,\s*[A-Za-z .]+,?\s*IL\s*\d{5})\s+\$?([\d,.]+)$")
_STARTS_LIKE_ROW = re.compile(r"^\S+\s+\d{1,2}/\d{1,2}/\d{4}\b")


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, URL, kind="pdf")]


def parse(docs, ctx) -> ParseOutcome:
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out = ParseOutcome(source=SPEC.key)
        out.shape_errors.append("no PDF was fetched")
        return out
    lines = _pdf.rows(doc.body)
    joined = " ".join(lines)
    if "Current Foreclosure List" not in joined or "Sale Date" not in joined:
        out = ParseOutcome(source=SPEC.key)
        out.shape_errors.append("the McHenry list header (Current Foreclosure List / Sale Date) is gone")
        return out
    items = []
    for n, line in enumerate(lines):
        if not _STARTS_LIKE_ROW.match(line):
            continue
        m = _ROW_RE.match(line)
        if not m:
            items.append((n, None, f"row does not match the McHenry layout: {line[:80]!r}"))
            continue
        items.append((n, {"type": m.group(1), "sale date": m.group(2), "case": m.group(3),
                          "case name": m.group(4), "address": m.group(5), "amount": m.group(6)}))
    return _simple.finish(SPEC, doc, ctx, items, _to_listing,
                          header=("type", "sale date", "case", "case name", "address", "amount"))


def _to_listing(row, sha, index):
    sale_date = normalize.parse_date(row["sale date"])
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {row['sale date']!r}"
    street, city, state, zipcode = normalize.split_address_block(row["address"])
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="McHenry",
        sale_date=sale_date, sale_date_raw=row["sale date"], street=street, unit=unit,
        city=city, state="IL", zip=zipcode, case_number=row["case"], raw=dict(row),
    ), "", ""
