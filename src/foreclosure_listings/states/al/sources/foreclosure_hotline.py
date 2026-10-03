"""Foreclosure Hotline -- Alabama foreclosure sales.

ASP.NET, and a plain GET returns no rows at all: the State dropdown must be
posted back first, which is what populates the County dropdown, and only then
does the Select button return results. Three POSTs, no browser.

**The data is column-major, and that is the trap this adapter is built
around.** There is no table of rows. There are six ``<td>`` cells, one per
column, each containing every value for that column stacked up and separated
by ``<br>`` tags:

    <td id="tdFileNum">25-07354AL<br><br><br>26-08345AL<br><br><br>...</td>
    <td id="tdAddress">308 Early Harvest Court<br>Harvest AL 35749<br><br>...</td>

Records are matched up by *vertical position*, so anything that changes one
column's line count relative to the others silently pairs a file number with
somebody else's address. That is not hypothetical: splitting on runs of two or
more ``<br>`` makes the Opening Bid column come back with 53 entries against
130 records, because most sales have no bid and adjacent blank separators
collapse into one. Zipping those two lists would have mis-attributed a bid to
every single row.

The fix is to split on a **single** ``<br>``, which makes every record exactly
three line-slots wide in every column (verified live 2026-09-22: all six
columns return 391 lines for 130 records), and then to refuse to parse at all
unless every column agrees on its line count. Alignment is asserted, never
assumed.
"""

import logging
import re

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.al import SOURCES
from foreclosure_listings.states.al.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "foreclosure_hotline")

URL = "https://www.foreclosurehotline.net/Foreclosure.aspx"
STATE_VALUE = "AL"
ALL_COUNTIES_LABEL = "**All**"

# The six column cells, by id. This set is the shape contract: a column added,
# removed or renamed changes it and fails the source.
COLUMNS = ("tdFileNum", "tdSaleDate", "tdAddress", "tdCounty", "tdState", "tdBid")

# Line-slots each record occupies in every column. The address uses two of
# them (street, then "City ST ZIP") and every other column uses the first.
LINES_PER_RECORD = 3

VALIDATORS = {
    "sale date": shape.is_date,
    "county": is_county,
    "state": shape.is_state_code,
    "address": shape.looks_like_street,
}

_BR_RE = re.compile(r"<br\s*/?>", re.I)


# ── fetch ──────────────────────────────────────────────────────────────


def _options(html: str, select_id: str):
    from bs4 import BeautifulSoup

    sel = BeautifulSoup(html, "html.parser").find(id=select_id)
    if sel is None:
        return []
    return [(o.get("value"), o.get_text(strip=True)) for o in sel.find_all("option")]


def fetch(ctx):
    landing = transports.get_html(ctx, SPEC.key, URL, seq=0)

    states = _options(landing.text, "ddlState")
    if not any(v == STATE_VALUE for v, _ in states):
        raise SourceFetchError(
            f"the State dropdown no longer offers {STATE_VALUE}; it lists "
            f"{[l for _v, l in states]}"
        )

    # Selecting a state is a postback: it is what fills the County dropdown.
    form = transports.hidden_inputs(landing.text)
    if "__VIEWSTATE" not in form:
        raise SourceFetchError("no __VIEWSTATE on the landing page; the form has changed")
    form.update({"__EVENTTARGET": "ddlState", "__EVENTARGUMENT": "",
                 "ddlState": STATE_VALUE})
    counties_doc = ctx.http.post(SPEC.key, URL, data=form, seq=1, kind="html")

    counties = _options(counties_doc.text, "ddlCounty")
    all_value = next((v for v, label in counties if label == ALL_COUNTIES_LABEL), None)
    if all_value is None:
        # Falling back to one county at a time would silently return a fraction
        # of the state, which is worse than stopping.
        raise SourceFetchError(
            f"the County dropdown has no {ALL_COUNTIES_LABEL!r} option; it "
            f"offers {[l for _v, l in counties][:6]}"
        )

    form = transports.hidden_inputs(counties_doc.text)
    form.update({"__EVENTTARGET": "", "__EVENTARGUMENT": "",
                 "ddlState": STATE_VALUE, "ddlCounty": all_value,
                 "btnSelect": "Select"})
    results = ctx.http.post(SPEC.key, URL, data=form, seq=2, kind="html")
    results.request["result_page"] = 1
    return [landing, counties_doc, results]


# ── parse (pure) ───────────────────────────────────────────────────────


def _column_lines(soup, column_id: str):
    """Every line-slot in one column cell, blanks preserved.

    Blanks are the whole point. A record with no opening bid still occupies
    its slots, and dropping them is what breaks the alignment between columns.
    """
    from bs4 import BeautifulSoup

    td = soup.find(id=column_id)
    if td is None:
        return None
    return [
        BeautifulSoup(chunk, "html.parser").get_text(" ", strip=True)
        for chunk in _BR_RE.split(td.decode_contents())
    ]


def parse(docs, ctx) -> ParseOutcome:
    from bs4 import BeautifulSoup

    out = ParseOutcome(source=SPEC.key)
    results = next((d for d in docs if d.request.get("result_page")), None)
    if results is None:
        out.shape_errors.append("no results page was fetched")
        return out

    soup = BeautifulSoup(results.text, "html.parser")
    columns, missing = {}, []
    for col in COLUMNS:
        lines = _column_lines(soup, col)
        if lines is None:
            missing.append(col)
        else:
            columns[col] = lines
    out.header_seen = list(COLUMNS)

    if missing:
        out.shape_errors.append(f"result column cell(s) gone: {missing}")
        return out

    # The alignment assertion. Every column must agree, exactly.
    widths = {col: len(lines) for col, lines in columns.items()}
    if len(set(widths.values())) != 1:
        out.shape_errors.append(
            "columns disagree on their line count, so records cannot be lined "
            f"up by position: {widths}"
        )
        return out

    width = next(iter(widths.values()))
    # A trailing separator leaves one spare line; anything else means the
    # per-record slot height has changed and every row below would shift.
    count, spare = divmod(width, LINES_PER_RECORD)
    if spare > 1:
        out.shape_errors.append(
            f"each column has {width} lines, which is not {LINES_PER_RECORD} "
            f"per record ({spare} left over); the row layout has changed"
        )
        return out

    out.rows_seen = count
    out.declared_total = count

    rows, built = [], []
    for i in range(count):
        base = i * LINES_PER_RECORD
        addr_lines = [x for x in columns["tdAddress"][base:base + LINES_PER_RECORD] if x]
        row = {
            "file number": columns["tdFileNum"][base],
            "sale date": columns["tdSaleDate"][base],
            "address": "\n".join(addr_lines),
            "county": columns["tdCounty"][base],
            "state": columns["tdState"][base],
            "opening bid": columns["tdBid"][base],
        }
        if not any(row.values()):
            # A wholly blank slot is trailing padding, not a record.
            out.rows_seen -= 1
            out.declared_total -= 1
            continue
        rows.append(row)
        built.append((i, row))

    out.shape_errors.extend(shape.check_values(rows, VALIDATORS))
    if out.shape_errors:
        return out

    seen = set()
    for i, row in built:
        listing, code, detail = _to_listing(row, results.sha256, i)
        if listing is None:
            adapters.reject(out, code, detail, sha=results.sha256, index=i, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=results.sha256)

    return out


def _to_listing(row: dict, sha: str, index: int):
    state = (row.get("state", "") or "").upper().strip()
    if state and state != "AL":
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
        source=SPEC.key,
        snapshot_sha=sha,
        row_index=index,
        county=canonical(row.get("county", "")) or normalize.clean_text(row.get("county", "")),
        sale_date=sale_date,
        sale_date_raw=raw_date,
        street=street,
        unit=unit,
        city=city,
        state=state or blk_state or "AL",
        zip=zipcode,
        case_number=row.get("file number", ""),
        # The bid cell often holds an "Auction.com" link rather than a figure.
        # parse_money returns nothing for that, which is correct: it is a venue,
        # not an amount, and putting it in a money column would be a lie.
        opening_bid=normalize.parse_money(row.get("opening bid", "")),
        listing_url="",
        raw=dict(row),
    ), "", ""
