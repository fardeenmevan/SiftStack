"""Internet Postings (Attorney's Title Group) -- AR/TN non-judicial sale listings.

ASP.NET WebForms, no browser needed. The listings sit behind a Terms of Service
page whose checkbox is disabled until the text is scrolled; that is purely
client-side, and the server only sees two postbacks:

1. ``__EVENTTARGET=ctl00$PageContent$cbAcceptTerms`` with the box ticked, which
   re-renders the page with the "View Property Listings" button enabled;
2. that button, which returns the full grid.

The terms are a bidding disclaimer (no warranties of title, cash at the sale,
sales may be postponed). They say nothing about automated access, and reading
the listings is exactly what the page is for.

The grid then shows Arkansas and Tennessee together (458 rows on 2026-10-03).
Filtering in the parser would make every Arkansas row a reject and wreck the
reject rate, which is a shape alarm, so the State dropdown is posted with the
Search button and the server returns only Tennessee: 200 rows, one page, no
pager. A non-TN row after that is a genuine anomaly and is rejected as one.

Each row's "View" link opens ``Document.ashx`` through ``window.open`` with
session-bound ids, so it is not a usable per-listing URL; Notes falls back to
the site.
"""

import logging
import re

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "internet_postings")

URL = "https://internetpostings.com/"
GRID_ID = "PageContent_gvItems"
P = "ctl00$PageContent$"

EXPECTED_HEADER = ("", "address", "city", "county", "state", "zip",
                   "original sale date", "new sale date")

VALIDATORS = {
    "address": shape.looks_like_street,
    "county": is_county,
    "state": shape.is_state_code,
    "zip": shape.is_zip5,
    "original sale date": shape.is_date,
}

_NO_DATE = {"", "--", "-"}


def _has_grid(html: str) -> bool:
    return f'id="{GRID_ID}"' in html


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    key = SPEC.key
    first = ctx.http.get(key, URL, seq=0)

    form = transports.hidden_inputs(first.text)
    form.update({"__EVENTTARGET": f"{P}cbAcceptTerms", f"{P}cbAcceptTerms": "on"})
    ticked = ctx.http.post(key, URL, data=form, seq=1)

    form = transports.hidden_inputs(ticked.text)
    form.update({f"{P}cbAcceptTerms": "on",
                 f"{P}btnAcceptTerms": "View Property Listings"})
    listings = ctx.http.post(key, URL, data=form, seq=2)
    if not _has_grid(listings.text):
        raise SourceFetchError("accepting the terms did not reveal the listings grid; "
                               "the terms flow has changed")

    form = transports.hidden_inputs(listings.text)
    form.update({f"{P}ddlState": ctx.state, f"{P}ddlCounty": "",
                 f"{P}txtRangeBegin": "", f"{P}txtRangeEnd": "",
                 f"{P}btnSearch": "Search"})
    filtered = ctx.http.post(key, URL, data=form, seq=3)
    if not _has_grid(filtered.text):
        raise SourceFetchError("the State search returned no listings grid")
    filtered.request["result_page"] = 1
    return [first, ticked, listings, filtered]


# ── parse (pure) ───────────────────────────────────────────────────────


def _grid(html: str):
    from bs4 import BeautifulSoup

    grid = BeautifulSoup(html, "html.parser").find("table", id=GRID_ID)
    if grid is None:
        return None, []
    rows = grid.find_all("tr")
    if not rows:
        return [], []
    head = [normalize.clean_text(c.get_text(" ", strip=True))
            for c in rows[0].find_all(["th", "td"], recursive=False)]
    data = [[normalize.clean_text(c.get_text(" ", strip=True))
             for c in r.find_all("td", recursive=False)] for r in rows[1:]]
    return head, [d for d in data if any(d)]


def _date_and_time(text: str):
    """``"10/5/2026 10:00 AM"`` -> ``(date, "10:00 AM")``."""
    t = normalize.clean_text(text)
    if t in _NO_DATE:
        return None, ""
    m = re.search(r"\d{1,2}:\d{2}\s*[AP]M", t, re.I)
    return normalize.parse_date(t), (m.group(0).upper() if m else "")


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out.shape_errors.append("no filtered listings page was fetched")
        return out

    head, data = _grid(doc.text)
    if head is None:
        out.shape_errors.append(f"no table#{GRID_ID} on the listings page")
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
    state = row.get("state", "").upper()
    if state and state != SPEC.state:
        return None, "WRONG_STATE", f"state column says {state!r}"

    original, original_time = _date_and_time(row.get("original sale date", ""))
    moved, moved_time = _date_and_time(row.get("new sale date", ""))
    raw_date = row.get("new sale date", "") if moved else row.get("original sale date", "")
    if normalize.clean_text(raw_date) in _NO_DATE:
        return None, "NO_SALE_DATE", "no sale date in either column"
    sale_date = moved or original
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    street, unit = normalize.extract_unit(row.get("address", ""))
    if not street:
        return None, "NO_STREET", "address cell is empty"

    warnings = [f"postponed from {row.get('original sale date')}"] if moved else []

    return Listing(
        source=SPEC.key,
        snapshot_sha=sha,
        row_index=index,
        county=canonical(row.get("county", "")) or row.get("county", ""),
        sale_date=sale_date,
        sale_date_raw=raw_date,
        street=street,
        unit=unit,
        city=row.get("city", ""),
        state=state or SPEC.state,
        zip=normalize.zip5(row.get("zip", "")),
        sale_time=moved_time or original_time,
        listing_url="",
        raw=dict(row),
        warnings=warnings,
    ), "", ""
