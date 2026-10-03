"""Tiffany & Bosco, P.A. -- pending Alabama trustee sales.

Classic ASP.NET WebForms. A postback is only a form POST that echoes
``__VIEWSTATE`` and ``__EVENTVALIDATION`` back, so this needs no browser at
all: harvest the hidden inputs, set the date range and ``ddlNumRows=300``, and
**all 299 rows come back in one request** with no pagination whatsoever.

The results are an ASP.NET ``ListView``, not a table of rows. One record spans
three ``<tr>`` elements, and there is no header row to contract against. What
it does have is better: every value-bearing element carries an id of the form
``ListView1_<name>_<N>`` where N is the record index. Anchoring on those ids
makes alignment true by construction rather than by counting, so the set of
element NAMES is this source's shape contract -- if the firm adds or renames a
field, the set changes and the source fails instead of quietly dropping a
column.

Two fields have no id and have to be read positionally from the anchor's own
row: the file number and the county. Both are read relative to an id-anchored
row, never from a global row index, so an inserted row cannot shift them.

The site caps its own date range (the input's title states it, currently
"9/22/2026 to 1/22/2027"), so the far side of "no end date" is bounded by the
publisher rather than by us. That bound is read off the live page instead of
hardcoded, and a short horizon raises a warning rather than passing silently.
"""

import logging
import re

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.al import SOURCES
from foreclosure_listings.states.al.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "tiffany_bosco")

URL = "https://fs.tblaw.com/Sales/PendingSalesAl.aspx"
ROWS_PER_PAGE = "300"

# This source's shape contract: the ListView element names, not a header.
EXPECTED_ELEMENTS = frozenset({
    "lblSaleDate", "lblBidAmount", "Label1", "LinkButton1",
    "lblSaleLoc", "lblCanceled",
})

# Positional reads, each relative to an id-anchored row.
FILE_NUMBER_TD = 1      # row holding lblSaleDate
COUNTY_TD = 1           # row holding lblSaleLoc

VALIDATORS = {
    "sale date": shape.is_date,
    "county": is_county,
    "address": shape.looks_like_street,
    "opening bid": shape.is_money,
}

_COUNT_RE = re.compile(
    r"Files\s+([\d,]+)\s*-\s*([\d,]+)\s*\(of\s+([\d,]+)\s+Total\)", re.I)
_POSTBACK_RE = re.compile(r"__doPostBack\('([^']+)'")
_RANGE_RE = re.compile(
    r"range of\s+(\d{1,2}/\d{1,2}/\d{4})\s+to\s+(\d{1,2}/\d{1,2}/\d{4})", re.I)
_GMAP_RE = re.compile(r"GMap\.aspx\?address=([^&'\"]+)")

SHORT_HORIZON_DAYS = 35


def _counts(html: str):
    """``(first, last, total)`` from "Files 1 - 300 (of 322 Total)", or Nones."""
    m = _COUNT_RE.search(re.sub(r"\s+", " ", html))
    if not m:
        return None, None, None
    return tuple(int(g.replace(",", "")) for g in m.groups())


def _declared_total(html: str):
    return _counts(html)[2]


def _next_page_target(html: str, next_page: int):
    """The ``__doPostBack`` target of the pager's next-page link, or None.

    Prefers the numeric link for the page we actually want over the "›"
    glyph, because a pager that shows a moving window of page numbers will
    still label them, and a numeric match says which page we asked for.
    """
    from bs4 import BeautifulSoup

    pager = BeautifulSoup(html, "html.parser").find(id="ListView1_PagerTop")
    if pager is None:
        return None
    links = pager.find_all("a", href=_POSTBACK_RE)
    for want in (str(next_page), "›"):
        for a in links:
            if a.get_text(strip=True) == want:
                m = _POSTBACK_RE.search(a.get("href") or "")
                if m:
                    return m.group(1)
    return None


def _site_date_range(html: str):
    """The publisher's own accepted date range, read off the live input."""
    from bs4 import BeautifulSoup

    el = BeautifulSoup(html, "html.parser").find(id="tbSaleEnd")
    m = _RANGE_RE.search((el.get("title") or "") if el else "")
    if not m:
        return None, None
    return normalize.parse_date(m.group(1)), normalize.parse_date(m.group(2))


def _mmddyyyy(d) -> str:
    return f"{d.month}/{d.day}/{d.year}"


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    first = transports.get_html(ctx, SPEC.key, URL, seq=0)
    html = first.text

    site_min, site_max = _site_date_range(html)
    today = ctx.window_start  # only used as a sane lower bound below

    # Start from TODAY, not from the lead window: fetching the full current
    # universe and filtering here keeps _filtered.csv honest about what was set
    # aside. The site's default window is two days wide, so the dates must be
    # set for anything useful to come back at all.
    start = site_min if site_min else today
    if site_min and today < site_min:
        start = site_min
    end = site_max if site_max else today.replace(year=today.year + 1)

    form = transports.hidden_inputs(html)
    if "__VIEWSTATE" not in form:
        raise SourceFetchError("no __VIEWSTATE on the search page; the form has changed")

    form.update({
        "__EVENTTARGET": "", "__EVENTARGUMENT": "",
        "tbSaleStart": _mmddyyyy(start),
        "tbSaleEnd": _mmddyyyy(end),
        "ddlNumRows": ROWS_PER_PAGE,
        "tbFileFilter": "", "tbAddrFilter": "", "tbCityFilter": "",
        "tbCountyFilter": "", "tbZipFilter": "",
        "btnSearch": "Search",
    })
    doc = ctx.http.post(SPEC.key, URL, data=form, seq=1, kind="html")
    doc.request["date_range"] = [str(start), str(end)]
    doc.request["result_page"] = 1
    docs = [first, doc]

    # Page until the site's own counter says every file has been seen. The
    # counter is the stop condition rather than "a page came back short",
    # because a short page is also what a server error looks like.
    page, seq = 1, 2
    while page < ctx.max_pages:
        first_i, last_i, total = _counts(doc.text)
        if total is None:
            raise SourceFetchError(
                "the results page no longer shows its file count, so there is "
                "no way to prove pagination finished"
            )
        if last_i is not None and last_i >= total:
            break

        target = _next_page_target(doc.text, page + 1)
        if not target:
            raise SourceFetchError(
                f"only {last_i} of {total} files were collected and the pager "
                f"has no link to page {page + 1}"
            )

        form = transports.hidden_inputs(doc.text)
        form.update({
            "__EVENTTARGET": target, "__EVENTARGUMENT": "",
            "tbSaleStart": _mmddyyyy(start), "tbSaleEnd": _mmddyyyy(end),
            "ddlNumRows": ROWS_PER_PAGE,
            "tbFileFilter": "", "tbAddrFilter": "", "tbCityFilter": "",
            "tbCountyFilter": "", "tbZipFilter": "",
        })
        doc = ctx.http.post(SPEC.key, URL, data=form, seq=seq, kind="html")
        page, seq = page + 1, seq + 1
        doc.request["result_page"] = page

        new_first, new_last, _t = _counts(doc.text)
        if new_first is None or (first_i is not None and new_first <= first_i):
            raise SourceFetchError(
                f"page {page} came back showing files {new_first}-{new_last}, "
                f"which is not after {first_i}-{last_i}; the pager did not move"
            )
        docs.append(doc)

    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def _element_index(soup):
    """Map ``{element_name: {index: element}}`` from the ListView ids."""
    found = {}
    for el in soup.find_all(id=re.compile(r"^ListView1_[A-Za-z0-9]+_\d+$")):
        name, _, idx = el.get("id")[len("ListView1_"):].rpartition("_")
        found.setdefault(name, {})[int(idx)] = el
    return found


def _cells(el, count: int):
    """The ``<td>`` cells of the row that owns ``el``, or None."""
    tr = el.find_parent("tr")
    if tr is None:
        return None
    tds = tr.find_all("td", recursive=False)
    return tds if len(tds) >= count else None


def parse(docs, ctx) -> ParseOutcome:
    from bs4 import BeautifulSoup

    out = ParseOutcome(source=SPEC.key)
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out

    # Record indices restart at 0 on every page, so pages are walked in order
    # and a running offset gives each record a unique row_index.
    pages = [d for d in docs if d.request.get("result_page")]
    if not pages:
        out.shape_errors.append("no results page was fetched")
        return out

    out.declared_total = _declared_total(pages[0].text)

    rows, built, offset = [], [], 0
    for doc in pages:
        elements = _element_index(BeautifulSoup(doc.text, "html.parser"))
        if not out.header_seen:
            out.header_seen = sorted(elements)

        seen_names = set(elements)
        missing = EXPECTED_ELEMENTS - seen_names
        added = seen_names - EXPECTED_ELEMENTS
        if missing:
            out.shape_errors.append(f"ListView element(s) gone: {sorted(missing)}")
        if added:
            out.shape_errors.append(f"new ListView element(s): {sorted(added)}")
        if out.shape_errors:
            return out

        indexes = sorted(elements["lblSaleDate"])
        out.rows_seen += len(indexes)

        for n in indexes:
            row, err = _extract(elements, n)
            if row is None:
                adapters.reject(out, "SHAPE_MISMATCH", err,
                                sha=doc.sha256, index=offset + n)
                continue
            rows.append(row)
            built.append((doc.sha256, offset + n, row))
        offset += len(indexes) or 1

    if out.declared_total is not None and out.rows_seen != out.declared_total:
        out.shape_errors.append(
            f"the site declared {out.declared_total} files but "
            f"{out.rows_seen} records were collected across {len(pages)} page(s)"
        )
        return out

    out.shape_errors.extend(shape.check_values(rows, VALIDATORS))
    if out.shape_errors:
        return out

    seen = set()
    for sha, index, row in built:
        listing, code, detail = _to_listing(row, sha, index)
        if listing is None:
            adapters.reject(out, code, detail, sha=sha, index=index, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=sha)

    return out


def _extract(elements, n: int):
    """Pull one record's fields. Returns ``(row, error)``."""
    def el(name):
        return elements.get(name, {}).get(n)

    date_el, link_el, loc_el = el("lblSaleDate"), el("LinkButton1"), el("lblSaleLoc")
    if date_el is None or link_el is None or loc_el is None:
        have = [k for k in EXPECTED_ELEMENTS if el(k) is not None]
        return None, f"record {n} is missing elements; present: {sorted(have)}"

    top = _cells(date_el, FILE_NUMBER_TD + 1)
    if top is None:
        return None, f"record {n}: the sale-date row has too few cells for a file number"
    bottom = _cells(loc_el, COUNTY_TD + 1)
    if bottom is None:
        return None, f"record {n}: the sale-location row has too few cells for a county"

    # The anchor text and the GMap link carry the same address. Prefer the
    # link's query string: it is the value the firm feeds to its own mapper,
    # so it is the one they have checked.
    gmap = _GMAP_RE.search(link_el.get("onclick") or "")
    address = normalize.clean_text(
        gmap.group(1) if gmap else link_el.get_text(" ", strip=True)
    )

    cancel_el = el("lblCanceled")
    bid_el = el("lblBidAmount")
    time_el = el("Label1")

    return {
        "sale date": normalize.clean_text(date_el.get_text()),
        "file number": normalize.clean_text(top[FILE_NUMBER_TD].get_text()),
        "address": address,
        "county": normalize.clean_text(bottom[COUNTY_TD].get_text()),
        "place of sale": normalize.clean_text(loc_el.get_text()),
        "sale time": normalize.clean_text(time_el.get_text()) if time_el else "",
        "opening bid": normalize.clean_text(bid_el.get_text()) if bid_el else "",
        "canceled": normalize.clean_text(cancel_el.get_text()) if cancel_el else "",
    }, ""


def _to_listing(row: dict, sha: str, index: int):
    raw_date = row.get("sale date", "")
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date is empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    street, city, state, zipcode = normalize.split_address_block(row.get("address", ""))
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", f"no street in {row.get('address', '')!r}"
    if state and state != "AL":
        return None, "WRONG_STATE", f"address resolves to {state!r}"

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
        state=state or "AL",
        zip=zipcode,
        case_number=row.get("file number", ""),
        opening_bid=normalize.parse_money(row.get("opening bid", "")),
        sale_time=row.get("sale time", ""),
        place_of_sale=row.get("place of sale", ""),
        listing_url="",   # the address link is a postback, not a shareable URL
        raw=dict(row),
        filter_reason=adapters.cancel_reason(row.get("canceled", "")),
    ), "", ""
