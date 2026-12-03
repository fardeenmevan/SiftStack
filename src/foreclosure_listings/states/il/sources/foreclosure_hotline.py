"""Foreclosure Hotline -- Illinois foreclosure sales.

The same ASP.NET site and column-major layout as Alabama (see
``states/al/sources/foreclosure_hotline.py`` for why the six columns must agree on
their line count before anything is paired up). Only the State dropdown value, the
county list and the state check differ, so the Alabama module's column reader and
option reader are reused as-is.
"""

import logging

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.al.sources import foreclosure_hotline as _al
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "foreclosure_hotline")
URL = _al.URL
STATE_VALUE = "IL"
COLUMNS = _al.COLUMNS
LINES_PER_RECORD = _al.LINES_PER_RECORD

VALIDATORS = {
    "sale date": shape.is_date,
    "county": is_county,
    "state": shape.is_state_code,
    "address": shape.looks_like_street,
}


def fetch(ctx):
    landing = transports.get_html(ctx, SPEC.key, URL, seq=0)
    states = _al._options(landing.text, "ddlState")
    if not any(v == STATE_VALUE for v, _ in states):
        raise SourceFetchError(
            f"the State dropdown no longer offers {STATE_VALUE}; it lists {[l for _v, l in states]}")
    form = transports.hidden_inputs(landing.text)
    if "__VIEWSTATE" not in form:
        raise SourceFetchError("no __VIEWSTATE on the landing page; the form has changed")
    form.update({"__EVENTTARGET": "ddlState", "__EVENTARGUMENT": "", "ddlState": STATE_VALUE})
    counties_doc = ctx.http.post(SPEC.key, URL, data=form, seq=1, kind="html")
    counties = [(v, l) for v, l in _al._options(counties_doc.text, "ddlCounty")
                if v and l and l != "-Select-"]
    if len(counties) < 50:
        raise SourceFetchError(
            f"the County dropdown lists only {len(counties)} Illinois counties; it has changed")
    # Illinois has no "All" option, so every county is queried from the same page state.
    # A county with no sales returns empty column cells, which is a valid answer.
    base = transports.hidden_inputs(counties_doc.text)
    docs = [landing, counties_doc]
    for n, (value, label) in enumerate(counties):
        form = dict(base)
        form.update({"__EVENTTARGET": "", "__EVENTARGUMENT": "", "ddlState": STATE_VALUE,
                     "ddlCounty": value, "btnSelect": "Select"})
        doc = ctx.http.post(SPEC.key, URL, data=form, seq=2 + n, kind="html")
        doc.request["result_page"] = 1
        doc.request["county_queried"] = label
        docs.append(doc)
    return docs


def _read_doc(doc, out):
    """Aligned row dicts for one county's result page, or None on a shape error."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(doc.text, "html.parser")
    columns, missing = {}, []
    for col in COLUMNS:
        lines = _al._column_lines(soup, col)
        if lines is None:
            missing.append(col)
        else:
            columns[col] = lines
    if missing:
        out.shape_errors.append(f"result column cell(s) gone: {missing}")
        return None
    widths = {c: len(v) for c, v in columns.items()}
    if len(set(widths.values())) != 1:
        out.shape_errors.append(
            f"{doc.request.get('county_queried')}: columns disagree on their line count: {widths}")
        return None
    width = next(iter(widths.values()))
    count, spare = divmod(width, LINES_PER_RECORD)
    if spare > 1:
        out.shape_errors.append(
            f"{doc.request.get('county_queried')}: {width} lines is not a multiple of "
            f"{LINES_PER_RECORD}; the layout changed")
        return None
    rows = []
    for i in range(count):
        base = i * LINES_PER_RECORD
        addr_lines = [x for x in columns["tdAddress"][base:base + LINES_PER_RECORD] if x]
        row = {
            "file number": columns["tdFileNum"][base], "sale date": columns["tdSaleDate"][base],
            "address": "\n".join(addr_lines), "county": columns["tdCounty"][base],
            "state": columns["tdState"][base], "opening bid": columns["tdBid"][base],
        }
        if any(row.values()):
            rows.append((i, row))
    return rows


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    results = [d for d in docs if d.request.get("result_page")]
    if not results:
        out.shape_errors.append("no results page was fetched")
        return out
    out.header_seen = list(COLUMNS)

    built = []
    for doc in results:
        rows = _read_doc(doc, out)
        if rows is None:
            return out
        built.extend((doc, i, row) for i, row in rows)
    out.rows_seen = out.declared_total = len(built)

    out.shape_errors.extend(shape.check_values([r for _d, _i, r in built], VALIDATORS))
    if out.shape_errors:
        return out

    seen = set()
    for doc, i, row in built:
        listing, code, detail = _to_listing(row, doc.sha256, i)
        if listing is None:
            adapters.reject(out, code, detail, sha=doc.sha256, index=i, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    return out


def _to_listing(row, sha, index):
    state = (row.get("state", "") or "").upper().strip()
    if state and state != "IL":
        return None, "WRONG_STATE", f"state column says {state!r}"
    raw_date = row.get("sale date", "")
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date is empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    street, city, blk_state, zipcode = normalize.split_address_block(row.get("address", ""))
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", f"no street in {row.get('address', '')!r}"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index,
        county=canonical(row.get("county", "")) or normalize.clean_text(row.get("county", "")),
        sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit, city=city,
        state=state or blk_state or "IL", zip=zipcode, case_number=row.get("file number", ""),
        opening_bid=normalize.parse_money(row.get("opening bid", "")), raw=dict(row),
    ), "", ""
