"""Sumter County Clerk tax deed sales.

The page (``/public-records/tax-deeds/tax-deed-sales/``) is a Vue shell: the
sales are not table rows but a JSON array in the ``:taxdeeds`` attribute of a
``<tax-deed-sales>`` component. Seen 2026-11-29 (after the browser view of the
page showed what a plain read of the cards had missed): 10 sales, all
``scheduled`` for 2027-01-07, each with

    cert, file, parcel ("J23-075", "G29A334"), owner ("DODD, KEITH A"),
    opening_bid, cert_holder, status, iso_sale_date, link, notes

**No street address is published**, only the parcel and the owner. So every
listing is emitted street-less with its parcel and ``needs_apn_lookup``, and the
pipeline's SiftMap parcel step turns the parcel into an address (and drops land,
which is what a "Green Village of Ocala Corp" parcel number often is). A parcel
SiftMap does not hold is dropped with that reason, never guessed.

The sale time and place come from the free-text ``notes`` ("DATE: JANUARY 7, 2027,
AT 11:00 A.M. LOCATION: SUMTER COUNTY OFFICIAL RECORD OFFICE LOCATED AT 316 E
ANDERSON AVE BUSHNELL FL 33513"), not from hardcoded values.

**Operator-confirmed addresses.** SiftMap holds no record for many Sumter parcels
(alphanumeric ones like ``G29A334``). An operator can look those up by hand and put
them in ``_state/sumter/manual_parcels.csv`` (``parcel, street, city, zip``). The file
is carried into the run as a snapshot document, so ``--replay`` reproduces it, and a
matched parcel ships with that street (SiftMap's step then checks it by parcel and,
when SiftMap has no such parcel, keeps the county/operator address).

**Strictness about "empty".** A missing ``<tax-deed-sales :taxdeeds=...>`` component
is a SHAPE ERROR, not an empty month: this page was first mis-read as "no sales"
because its layout had never been seen, and an invisible false-empty is the worse
failure. An empty month is expected to render ``:taxdeeds="[]"``.
"""

import html as _html
import json
import logging
import re
from pathlib import Path

from foreclosure_listings import adapters, normalize, notes
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.fl import SOURCES
from foreclosure_listings.states.fl.counties import INDEX

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "sumter_tax_deeds")
URL = SPEC.common_url
COUNTY = INDEX.canonical("Sumter")

REQUIRED = ("cert", "parcel", "iso_sale_date", "status", "owner")

_ATTR_RE = re.compile(r'<tax-deed-sales[^>]*?:taxdeeds="(.*?)"(?=\s+[:@\w-]+=|\s*/?>)', re.S)
_TIME_RE = re.compile(r"\bAT\s+(\d{1,2}(?::\d{2})?\s*[AP]\.?M\.?)", re.I)
_PLACE_RE = re.compile(r"LOCATION:\s*(.+?)(?:\.|\r|\n|THE HIGH BIDDER|$)", re.I | re.S)


def read_sales(html_text: str):
    """The sales array from the page, or ``None`` when the component is not there. Pure."""
    m = _ATTR_RE.search(html_text or "")
    if not m:
        return None
    try:
        return json.loads(_html.unescape(m.group(1)))
    except ValueError:
        return None


def time_and_place(notes_text: str):
    t = _TIME_RE.search(notes_text or "")
    when = re.sub(r"[\s.]", "", t.group(1)).upper().replace("AM", " AM").replace("PM", " PM").strip() if t else ""
    p = _PLACE_RE.search(notes_text or "")
    place = normalize.clean_text(p.group(1)).title()[:140] if p else "Sumter County Clerk"
    return when, place


MANUAL_NAME = "manual_parcels.csv"


def _norm_parcel(text: str) -> str:
    return "".join(c for c in (text or "").upper() if c.isalnum())


def load_manual(raw: bytes) -> dict:
    """``{normalized parcel: row}`` from ``manual_parcels.csv`` bytes. Rows without a street are skipped."""
    import csv
    import io
    rows = {}
    for r in csv.DictReader(io.StringIO((raw or b"").decode("utf-8-sig"))):
        if _norm_parcel(r.get("parcel")) and (r.get("street") or "").strip():
            rows[_norm_parcel(r["parcel"])] = r
    return rows


def fetch(ctx):
    from foreclosure_listings import snapshots, writers

    doc = ctx.http.get(SPEC.key, URL, seq=0)
    doc.request["role"] = "page"
    docs = [doc]
    path = Path(writers.STATE_ROOT) / "sumter" / MANUAL_NAME
    if path.exists():
        m = snapshots.make_doc(SPEC.key, "text", f"file://{MANUAL_NAME}", path.read_bytes(), seq=1,
                               transport="http")
        m.request["role"] = "manual"
        docs.append(m)
    return docs


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    page = next((d for d in docs if d.request.get("role") == "page"), None)
    if page is None:
        out.shape_errors.append("no page was fetched")
        return out
    sales = read_sales(page.text)
    if sales is None:
        out.shape_errors.append("the <tax-deed-sales :taxdeeds=...> component is not on the page; "
                                "the layout changed (an empty month renders an empty array)")
        return out
    out.header_seen = sorted(sales[0].keys()) if sales else []
    if sales:
        absent = [k for k in REQUIRED if k not in sales[0]]
        if absent:
            out.shape_errors.append(f"the tax deed records lost their {absent} field(s)")
            return out

    manual_doc = next((d for d in docs if d.request.get("role") == "manual"), None)
    manual = load_manual(manual_doc.body) if manual_doc is not None else {}

    out.rows_seen = len(sales)
    seen = set()
    for i, s in enumerate(sales):
        sale = normalize.parse_date(s.get("iso_sale_date", "")) or normalize.parse_date(s.get("formatted_sale_date", ""))
        parcel = (s.get("parcel") or "").strip()
        if sale is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"cert {s.get('cert')}: {s.get('iso_sale_date')!r}",
                            sha=page.sha256, index=i, raw={"cert": s.get("cert")})
            continue
        when, place = time_and_place(s.get("notes", ""))
        owner = normalize.clean_text(_html.unescape(s.get("owner", "")))
        listing = Listing(
            source=SPEC.key, snapshot_sha=page.sha256, row_index=i, county=COUNTY, sale_date=sale,
            sale_date_raw=s.get("sale_date", ""), state="FL",
            case_number=f"File {s.get('file')} Cert {s.get('cert')}".strip(),
            opening_bid=normalize.parse_money(str(s.get("opening_bid") or "")),
            sale_time=when, place_of_sale=place, listing_url=s.get("link") or URL,
            sale_type=notes.TAX_DEED_SALE_TYPE,
            raw={"parcel_id": parcel, "owner": owner, "cert_holder": s.get("cert_holder", ""),
                 "status": s.get("status", ""), "file": s.get("file", ""), "cert": s.get("cert", "")},
        )
        status = (s.get("status") or "").strip().lower()
        if status != "scheduled":
            listing.filter_reason = f"the sale is {status or 'unknown'}; not marketed"
            out.filtered.append(listing)
            continue
        key = ("td", parcel, sale)
        if key in seen:
            adapters.reject(out, "DUP_WITHIN_SOURCE", f"parcel {parcel} on {sale} appears twice",
                            sha=page.sha256, index=i, raw=listing.raw)
            continue
        seen.add(key)
        if not re.search(r"\d", parcel):
            listing.filter_reason = "no parcel number and no street address published"
            out.filtered.append(listing)
            continue
        if sale < ctx.window_start:
            out.filtered.append(listing)
            continue
        m = manual.get(_norm_parcel(parcel))
        if m is not None:
            street, extra = normalize.extract_unit(normalize.standardize_street(normalize.clean_text(m["street"])))
            listing.street, listing.unit = street, extra
            city = normalize.clean_text(m.get("city", ""))
            listing.city = city.title() if city.isupper() else city
            listing.zip = (m.get("zip") or "").strip()[:5]
            listing.raw["matched_by"] = "operator-confirmed (manual_parcels.csv)"
            adapters.emit(out, listing, ctx, seen=set(), sha=page.sha256)
            continue
        listing.raw["needs_apn_lookup"] = True
        out.listings.append(listing)       # street-less: resolved through SiftMap, like Citrus tax deeds

    out.notes.append("no street address is published; addresses come from the parcel via SiftMap")
    return out
