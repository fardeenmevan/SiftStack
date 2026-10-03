"""Anchor Posting -- Tennessee foreclosure search.

WordPress with a wpDataTables table configured ``serverSide: false``, which
means every row is already in the HTML and the JavaScript only sorts and pages
what is there. One GET, no pagination, no browser. 26 rows verified
2026-10-03.

The table's own markup is visually hidden until its script runs, but the rows
are real ``<tr>`` elements inside ``table#table_1``; the loader skeleton that
shares the ``<tbody>`` is made of ``<div>``s and is not mistaken for data.

Address quirk: the cell reads ``"100 Example Dr., Burns, TN  37029"`` with
TWO spaces before the ZIP. ``split_address_block`` treats a run of spaces as a
line break (Brock & Scott needs that), which here would put the whole line in
the street and leave the city empty. So this cell is whitespace-collapsed
before it is split.
"""

import logging

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "anchor_posting")

URL = SPEC.common_url
TABLE_ID = "table_1"

EXPECTED_HEADER = (
    "reference no", "county", "sale date", "sale time", "address",
    "postponed sale date",
)

VALIDATORS = {
    "county": is_county,
    "sale date": shape.is_date,
    "sale time": shape.is_time,
    "address": shape.looks_like_street,
    "postponed sale date": shape.is_date,
}


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    return [transports.get_html(ctx, SPEC.key, URL, seq=0)]


# ── parse (pure) ───────────────────────────────────────────────────────


def _table(html: str):
    from bs4 import BeautifulSoup

    table = BeautifulSoup(html, "html.parser").find("table", id=TABLE_ID)
    if table is None:
        return None, []
    thead = table.find("thead")
    head = [normalize.clean_text(th.get_text(" ", strip=True))
            for th in (thead.find_all("th") if thead else [])]
    body = table.find("tbody")
    data = []
    for tr in (body.find_all("tr") if body else []):
        cells = [normalize.clean_text(td.get_text(" ", strip=True))
                 for td in tr.find_all("td", recursive=False)]
        if any(cells):
            data.append(cells)
    return head, data


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out
    doc = docs[0]

    head, data = _table(doc.text)
    if head is None:
        out.shape_errors.append(f"no table#{TABLE_ID} on {doc.url}")
        return out
    header = shape.normalize_header(head)
    out.header_seen = list(header)

    aligned = []
    for i, cells in enumerate(data):
        out.rows_seen += 1
        row, err = shape.align_row(cells, header)
        if row is None:
            adapters.reject(out, "SHAPE_MISMATCH", err, sha=doc.sha256, index=i,
                            raw={"cells": cells})
            continue
        aligned.append((i, row))

    out.declared_total = len(data)
    out.shape_errors.extend(
        shape.check([r for _i, r in aligned], header, EXPECTED_HEADER, VALIDATORS))
    if out.shape_errors:
        return out

    seen = set()
    for i, row in aligned:
        listing, code, detail = _to_listing(row, doc.sha256, i)
        if listing is None:
            adapters.reject(out, code, detail, sha=doc.sha256, index=i, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    return out


def _to_listing(row: dict, sha: str, index: int):
    original_raw = row.get("sale date", "")
    moved_raw = row.get("postponed sale date", "")
    raw_date = moved_raw or original_raw
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date cell is empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    address = normalize.clean_text(row.get("address", ""))
    street, city, state, zipcode = normalize.split_address_block(address)
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", f"no street in {address!r}"
    if state and state != SPEC.state:
        return None, "WRONG_STATE", f"address resolves to {state!r}"

    warnings = [f"postponed from {original_raw}"] if moved_raw else []

    return Listing(
        source=SPEC.key,
        snapshot_sha=sha,
        row_index=index,
        county=canonical(row.get("county", "")) or row.get("county", ""),
        sale_date=sale_date,
        sale_date_raw=raw_date,
        street=street,
        unit=unit,
        city=city,
        state=state or SPEC.state,
        zip=zipcode,
        case_number=row.get("reference no", ""),
        sale_time=row.get("sale time", ""),
        listing_url="",
        raw=dict(row),
        warnings=warnings,
    ), "", ""
