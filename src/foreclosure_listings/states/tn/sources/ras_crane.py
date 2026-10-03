"""RAS (Robertson, Anschutz, Schneid, Crane & Partners) -- Tennessee sales.

ASP.NET WebForms with a Telerik RadGrid. Three things stand between a client
and the rows, and none of them needs a browser.

**The TLS handshake.** The IIS server negotiates only static-RSA TLS 1.2
cipher suites (it settled on AES256-GCM-SHA384). Python's default SSL context
offers only forward-secret suites, so ``requests`` is reset mid-handshake with
WinError 10054 while curl, using Windows' own TLS stack, gets straight in --
which looks exactly like an IP block and is not one. ``_mount_tls`` adds the
two RSA suites back for this host only; certificate verification is unchanged.

**A disclaimer page.** ``/TN-Sales`` redirects to ``/TN-Disclaimer``, whose
"View Sales" button is a ``__doPostBack`` gated on a checkbox. The disclaimer
is a no-warranty, not-legal-advice notice and says nothing about automated
access. One postback accepts it and returns page one of the grid.

**Paging.** The grid shows 15 rows a page with a slider pager. A RadGrid
command postback (``FireCommand:<grid>;PageSize;N``) returns every row in one
response -- 84 on 2026-10-03 -- and the parser asserts that count against the
grid's own "Item 1 to 15 of N" line from page one, so a short response fails
the source rather than shipping a partial list.

The firm publishes one row per file, but has been seen listing the same file
twice as an identical row; the shared deduper records that as a within-source
duplicate.
"""

import logging
import re

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "ras_crane")

HOST = "https://rascranesalesinfo.com/"
URL = f"{HOST}TN-Sales"
GRID = "ctl00$MainContent$radActivateSales"
GRID_ID = "ctl00_MainContent_radActivateSales_ctl00"

# The static-RSA suites this server insists on, appended to OpenSSL's defaults
# rather than replacing them, so a server upgrade still negotiates the best.
LEGACY_CIPHERS = "DEFAULT:AES256-GCM-SHA384:AES128-GCM-SHA256"

EXPECTED_HEADER = ("file number", "sale scheduled date", "county",
                   "property address", "bid amount", "sale crier")

VALIDATORS = {
    "sale scheduled date": shape.is_date,
    "county": is_county,
    "property address": shape.looks_like_street,
}

_TOTAL_RE = re.compile(
    r"Item\s*<strong>\d+</strong>\s*to\s*<strong>\d+</strong>\s*of\s*<strong>(\d+)</strong>",
    re.I)


def _declared_total(html: str):
    """The grid's own row count from its pager line, or None. Pure."""
    m = _TOTAL_RE.search(html)
    return int(m.group(1)) if m else None


def _mount_tls(session) -> None:
    import ssl

    from requests.adapters import HTTPAdapter

    def _context():
        ctx = ssl.create_default_context()
        ctx.set_ciphers(LEGACY_CIPHERS)
        return ctx

    class _LegacyCiphers(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            kwargs["ssl_context"] = _context()
            return super().init_poolmanager(*args, **kwargs)

        def proxy_manager_for(self, proxy, **kwargs):
            kwargs["ssl_context"] = _context()
            return super().proxy_manager_for(proxy, **kwargs)

    session.mount(HOST, _LegacyCiphers())


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    key = SPEC.key
    _mount_tls(ctx.http.session)

    disclaimer = ctx.http.get(key, URL, seq=0)
    if "cbDisclaimerAgreement" not in disclaimer.text and GRID_ID not in disclaimer.text:
        raise SourceFetchError("TN-Sales served neither the disclaimer nor the grid")

    page_one = disclaimer
    if GRID_ID not in disclaimer.text:
        form = transports.hidden_inputs(disclaimer.text)
        form.update({"__EVENTTARGET": "ctl00$MainContent$btnOk",
                     "__EVENTARGUMENT": "", "cbDisclaimerAgreement": "on"})
        page_one = ctx.http.post(key, disclaimer.url, data=form, seq=1)
    if GRID_ID not in page_one.text:
        raise SourceFetchError("accepting the disclaimer did not reveal the sales grid")

    total = _declared_total(page_one.text)
    if total is None:
        raise SourceFetchError("page one carries no 'of N' count, so there is no way "
                               "to prove the pull is complete")
    page_one.request["declared_total"] = total

    form = transports.hidden_inputs(page_one.text)
    form.update({"__EVENTTARGET": GRID,
                 "__EVENTARGUMENT": f"FireCommand:{GRID}$ctl00;PageSize;{max(total, 15)}"})
    everything = ctx.http.post(key, URL, data=form, seq=2)
    everything.request["result_page"] = 1
    everything.request["declared_total"] = total
    return [disclaimer, page_one, everything] if page_one is not disclaimer else [page_one, everything]


# ── parse (pure) ───────────────────────────────────────────────────────


def _grid(html: str):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    head_table = soup.find("table", id=f"{GRID_ID}_Header")
    body_table = soup.find("table", id=GRID_ID)
    if head_table is None or body_table is None:
        return None, []
    head = [normalize.clean_text(th.get_text(" ", strip=True))
            for th in head_table.find_all("th")]
    body = body_table.find("tbody")
    data = []
    for tr in (body.find_all("tr", recursive=False) if body else []):
        if not set(tr.get("class") or []) & {"rgRow", "rgAltRow"}:
            continue   # "no records" row, or any non-data row the grid adds
        data.append([normalize.clean_text(td.get_text(" ", strip=True))
                     for td in tr.find_all("td", recursive=False)])
    return head, data


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out.shape_errors.append("no full-grid response was fetched")
        return out

    head, data = _grid(doc.text)
    if head is None:
        out.shape_errors.append("the response carries no sales grid")
        return out
    header = shape.normalize_header(head)
    out.header_seen = list(header)
    out.declared_total = doc.request.get("declared_total")

    if out.declared_total is not None and len(data) != out.declared_total:
        out.shape_errors.append(
            f"the grid declared {out.declared_total} rows but the full-page response "
            f"carried {len(data)}; the PageSize command did not take")
        return out

    aligned = []
    for i, cells in enumerate(data):
        out.rows_seen += 1
        row, err = shape.align_row(cells, header)
        if row is None:
            adapters.reject(out, "SHAPE_MISMATCH", err, sha=doc.sha256, index=i,
                            raw={"cells": cells})
            continue
        aligned.append((i, row))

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
    raw_date = row.get("sale scheduled date", "")
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date cell is empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    address = row.get("property address", "")
    street, city, state, zipcode = normalize.split_address_block(address)
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", f"no street in {address!r}"
    if state and state != SPEC.state:
        return None, "WRONG_STATE", f"address resolves to {state!r}"

    crier = row.get("sale crier", "")
    warnings = [f"sale crier: {crier}"] if crier else []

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
        case_number=row.get("file number", ""),
        opening_bid=normalize.parse_money(row.get("bid amount", "")),
        listing_url="",
        raw=dict(row),
        warnings=warnings,
    ), "", ""
