"""Aldridge Pite, LLP -- Alabama sale day listings.

**Why this one needs a browser, when six of eight do not.** Two independent
walls, either of which alone would be enough:

1. The site sits behind **Sucuri CloudProxy**, which answers a plain fetch with
   HTTP 307 and a JavaScript challenge that has to run to set a
   ``sucuri_cloudproxy_uuid_*`` cookie. Verified 2026-09-22.
2. The listing table is built client-side by Posts Table Pro (DataTables). Even
   past the challenge there is no ``<table>`` in the HTML at all.

The "I agree" disclaimer everyone notices first is the least of it, and is
handled simply by clicking it.

**Getting every row matters more here than anywhere else.** DataTables paints
25 rows at a time, so reading the DOM naively yields 25 of 107 and looks
entirely healthy. The fix is to drive DataTables' own API to draw every row,
and then to carry its ``recordsTotal`` into the snapshot as a data attribute so
``parse`` can assert it got all of them. Without that assertion this source
would quietly lose three quarters of Alabama.

**The date column is labelled "DATE LISTED" but holds the SALE date.** Every
value observed is in the future, which a listing date cannot be. That reading
is asserted rather than assumed: if most of the column falls in the past, the
meaning has changed and the source fails instead of publishing wrong auction
dates to sellers.
"""

import logging

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import (
    Listing,
    ParseOutcome,
    SourceBlocked,
    SourceFetchError,
)
from foreclosure_listings.states.al import SOURCES
from foreclosure_listings.states.al.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "aldridge_pite")

URL = ("https://aldridgepite.com/sale-day-listings-selection/"
       "foreclosure-listings-alabama/")
TABLE_SELECTOR = "table.posts-data-table"
TOTAL_ATTR = "data-ptp-total"

EXPECTED_HEADER = (
    "file number", "address", "city", "state", "zip",
    "county", "date listed", "current bid",
)

VALIDATORS = {
    "address": shape.looks_like_street,
    "city": shape.is_word_name,
    "state": shape.is_state_code,
    "zip": shape.is_zip5,
    "county": is_county,
    "date listed": shape.is_date,
}

# If more of the date column is in the past than this, "DATE LISTED" no longer
# means the sale date and every Notes line built from it would be wrong.
MAX_PAST_DATE_RATIO = 0.5

# Draw every row, then record DataTables' own count on the table element so the
# parser can prove it read all of them.
_SHOW_ALL_JS = """() => {
  const t = document.querySelector('table.posts-data-table');
  if (!t) return 0;
  if (!(window.jQuery && jQuery.fn.DataTable
        && jQuery.fn.DataTable.isDataTable(t))) return -1;
  const api = jQuery(t).DataTable();
  api.page.len(-1).draw();
  t.setAttribute('data-ptp-total', String(api.rows().count()));
  return api.rows().count();
}"""


# ── fetch ──────────────────────────────────────────────────────────────


def _steps(page):
    agree = page.locator("a:has-text('I agree')").first
    if agree.count():
        agree.click()
        page.wait_for_load_state("domcontentloaded")

    try:
        page.wait_for_selector(f"{TABLE_SELECTOR} tbody tr", timeout=45000)
    except Exception as exc:
        body = (page.inner_text("body") or "")[:400]
        raise SourceBlocked(
            f"the listing table never appeared; the page showed: {body!r}"
        ) from exc

    total = page.evaluate(_SHOW_ALL_JS)
    if total == -1:
        # Without the DataTables API only the painted page can be read, and
        # shipping a quarter of the state while reporting success is precisely
        # the failure this pipeline exists to prevent.
        raise SourceFetchError(
            "the listing table is no longer a DataTable, so there is no way to "
            "draw every row or to prove how many there should be"
        )
    page.wait_for_timeout(1200)
    return page.content()


def fetch(ctx):
    if ctx.playwright is None:
        raise SourceFetchError(
            "this source needs a browser (Sucuri JS challenge + a client-side "
            "table) and no Playwright transport is configured"
        )
    return [ctx.playwright.render(SPEC.key, URL, _steps, seq=0)]


# ── parse (pure) ───────────────────────────────────────────────────────


def _table(html: str):
    from bs4 import BeautifulSoup

    table = BeautifulSoup(html, "html.parser").select_one(TABLE_SELECTOR)
    if table is None:
        return None, [], [], None

    declared = table.get(TOTAL_ATTR)
    declared = int(declared) if (declared or "").isdigit() else None

    head_row = table.find("thead")
    head_row = head_row.find("tr") if head_row else table.find("tr")
    head = [normalize.clean_text(c.get_text(" ", strip=True))
            for c in head_row.find_all(["td", "th"], recursive=False)] if head_row else []

    body = table.find("tbody")
    trs = body.find_all("tr", recursive=False) if body else []
    data = [
        [normalize.cell_text(c.get_text(" ", strip=True))
         for c in tr.find_all(["td", "th"], recursive=False)]
        for tr in trs
    ]
    return table, head, [d for d in data if any(d)], declared


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out

    doc = docs[0]
    table, head, data, declared = _table(doc.text)
    if table is None:
        out.shape_errors.append(f"no {TABLE_SELECTOR} in the rendered page")
        return out

    header = shape.normalize_header(head)
    out.header_seen = list(header)
    out.rows_seen = len(data)
    out.declared_total = declared

    if declared is not None and len(data) != declared:
        out.shape_errors.append(
            f"DataTables reports {declared} rows but only {len(data)} were "
            f"rendered; the table was not fully drawn"
        )
        return out

    aligned = []
    for i, cells in enumerate(data):
        row, err = shape.align_row(cells, header)
        if row is None:
            adapters.reject(out, "SHAPE_MISMATCH", err,
                            sha=doc.sha256, index=i, raw={"cells": cells})
            continue
        aligned.append((i, row))

    rows = [r for _i, r in aligned]
    out.shape_errors.extend(shape.check(rows, header, EXPECTED_HEADER, VALIDATORS))
    if out.shape_errors:
        return out

    # The column is labelled DATE LISTED; every value should still be a future
    # sale date. A column that has gone mostly historical means something else.
    dates = [normalize.parse_date(r.get("date listed", "")) for r in rows]
    dates = [d for d in dates if d]
    if dates:
        past = sum(1 for d in dates if d < ctx.window_start)
        if past / len(dates) > MAX_PAST_DATE_RATIO:
            out.shape_errors.append(
                f"{past} of {len(dates)} 'date listed' values are in the past, "
                f"so the column no longer holds the sale date"
            )
            return out

    seen = set()
    for index, row in aligned:
        listing, code, detail = _to_listing(row, doc.sha256, index)
        if listing is None:
            adapters.reject(out, code, detail, sha=doc.sha256, index=index, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=doc.sha256)

    return out


def _to_listing(row: dict, sha: str, index: int):
    state = (row.get("state", "") or "").upper().strip()
    if state and state != "AL":
        return None, "WRONG_STATE", f"state column says {state!r}"

    raw_date = row.get("date listed", "")
    if not raw_date:
        return None, "NO_SALE_DATE", "date column is empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    street, unit = normalize.extract_unit(normalize.clean_text(row.get("address", "")))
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
        city=normalize.clean_text(row.get("city", "")),
        state=state or "AL",
        zip=normalize.zip5(row.get("zip", "")),
        case_number=normalize.clean_text(row.get("file number", "")),
        # "View on Auction.com" is a venue, not a figure; parse_money drops it
        # rather than letting text into a money column.
        opening_bid=normalize.parse_money(row.get("current bid", "")),
        listing_url="",
        raw=dict(row),
    ), "", ""
