"""Halliday, Watkins & Mann -- Alabama trustee sale bids.

The simplest source in the pack and the reason it was built first: one static
HTML table, no JavaScript, no pagination, no gate. If the adapter contract is
wrong, it is cheapest to find out here.

It also carries the trap the whole shape layer exists for. The header row
declares **eight** columns, but every data row emits **seven** ``<td>`` --
the trailing Sale Status cell is omitted entirely rather than left empty. A
parser that zipped header against cells by position would be correct here by
luck and catastrophically wrong the day a column is inserted, so cells are
aligned by header *name* and the short row is permitted only because Sale
Status is declared optional-trailing.

The other thing to know: **this source publishes no state and no ZIP in the
address cell.** "1605 Sandstone Court, Montgomery" is the whole of it. The
State column supplies AL; the ZIP has to come from Smarty later. That is
expected, not an error, so a missing ZIP is never a reject at parse time.
"""

import logging

from foreclosure_listings import normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, Reject
from foreclosure_listings.states.al import SOURCES
from foreclosure_listings.states.al.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "halliday_watkins")

URL = "https://www.halliday-watkins.com/live/AL/bids.htm"

EXPECTED_HEADER = (
    "file number", "county", "state", "property address",
    "sale date", "sale time", "opening bid", "sale status",
)

# Sale Status is absent from every data row, not merely blank. Declaring it
# here is what allows a 7-cell row; anything else short is a SHAPE_MISMATCH.
OPTIONAL_TRAILING = frozenset({"sale status"})
CELL_COUNTS = frozenset({7, 8})

VALIDATORS = {
    "county": is_county,
    "state": shape.is_state_code,
    "property address": shape.looks_like_street,
    "sale date": shape.is_date,
    "sale time": shape.is_time,
    "opening bid": shape.is_money,
}


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    """One page, one request."""
    return [transports.get_html(ctx, SPEC.key, URL, seq=0, kind="html")]


# ── parse (pure) ───────────────────────────────────────────────────────


def _table_rows(html: str):
    """Locate the bids table and return ``(header_cells, data_rows)``.

    Identified by its header text rather than by position or class: the page
    is a bare table with no id, and "the first table on the page" is exactly
    the kind of assumption that breaks when a layout wrapper appears.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        first = [normalize.clean_text(c.get_text()) for c in
                 rows[0].find_all(["td", "th"], recursive=False)]
        if shape.normalize_header(first)[:1] == ("file number",):
            data = [
                [normalize.cell_text(c.get_text()) for c in
                 r.find_all(["td", "th"], recursive=False)]
                for r in rows[1:]
            ]
            return first, [d for d in data if any(x for x in d)]
    return [], []


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out

    doc = docs[0]
    header_cells, data = _table_rows(doc.text)
    if not header_cells:
        out.shape_errors.append(
            "could not find the bids table (no row starting with 'File Number')"
        )
        return out

    header = shape.normalize_header(header_cells)
    out.header_seen = list(header)
    out.rows_seen = len(data)

    aligned = []
    for i, cells in enumerate(data):
        row, err = shape.align_row(cells, header, OPTIONAL_TRAILING, CELL_COUNTS)
        if row is None:
            out.rejects.append(Reject(
                source=SPEC.key, reason_code="SHAPE_MISMATCH", detail=err,
                snapshot_sha=doc.sha256, row_index=i, raw={"cells": cells},
            ))
            continue
        aligned.append((i, row))

    # Both shape layers. Run over the rows that aligned, so a handful of
    # malformed rows cannot drag the value ratios around.
    out.shape_errors.extend(
        shape.check([r for _i, r in aligned], header, EXPECTED_HEADER, VALIDATORS)
    )
    if out.shape_errors:
        # Stop before building listings: once the table has moved, every value
        # read out of it is suspect, and a plausible-looking wrong row is worse
        # than no row.
        return out

    seen_keys = set()
    for i, row in aligned:
        listing, reject = _to_listing(row, doc.sha256, i)
        if reject is not None:
            out.rejects.append(reject)
            continue

        key = normalize.merge_key(
            listing.street, listing.unit, listing.zip, listing.sale_date
        )
        if key in seen_keys:
            out.rejects.append(Reject(
                source=SPEC.key, reason_code="DUP_WITHIN_SOURCE",
                detail=f"{listing.street} on {listing.sale_date}",
                snapshot_sha=doc.sha256, row_index=i, raw=dict(row),
            ))
            continue
        seen_keys.add(key)

        if listing.sale_date < ctx.window_start:
            out.filtered.append(listing)
        else:
            out.listings.append(listing)

    return out


def _to_listing(row: dict, sha: str, index: int):
    """Build one Listing. Returns ``(listing, None)`` or ``(None, reject)``."""

    def _reject(code, detail):
        return None, Reject(source=SPEC.key, reason_code=code, detail=detail,
                            snapshot_sha=sha, row_index=index, raw=dict(row))

    state = (row.get("state", "") or "").upper().strip()
    if state and state != "AL":
        return _reject("WRONG_STATE", f"state column says {state!r}")

    raw_date = row.get("sale date", "")
    if not raw_date.strip():
        return _reject("NO_SALE_DATE", "sale date cell is empty")
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return _reject("UNPARSEABLE_DATE", f"could not parse {raw_date!r}")

    street, city, blk_state, blk_zip = normalize.split_address_block(
        row.get("property address", "")
    )
    street, unit = normalize.extract_unit(street)
    if not street:
        return _reject("NO_STREET", f"no street in {row.get('property address', '')!r}")

    return Listing(
        source=SPEC.key,
        snapshot_sha=sha,
        row_index=index,
        county=canonical(row.get("county", "")) or normalize.clean_text(row.get("county", "")),
        sale_date=sale_date,
        sale_date_raw=raw_date,
        street=street,
        unit=unit,
        city=city,
        # The address cell never carries state or ZIP here; the State column
        # does, and the ZIP is Smarty's job downstream.
        state=state or blk_state or "AL",
        zip=blk_zip,
        case_number=normalize.clean_text(row.get("file number", "")),
        opening_bid=normalize.parse_money(row.get("opening bid", "")),
        sale_time=normalize.clean_text(row.get("sale time", "")),
        listing_url="",   # no per-listing page; Notes falls back to common_url
        raw=dict(row),
    ), None
