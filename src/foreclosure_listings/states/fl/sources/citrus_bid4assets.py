"""Citrus County Clerk foreclosures, sold on Bid4Assets (Citrus has no RealForeclose).

Citrus sells its TAX DEEDS on RealTaxDeed (the ``citrus`` source) but its
foreclosures on Bid4Assets, a different platform: ``/CitrusFLForeclosures``.
Everything needed is public. Verified live 2026-11-28; no login is used (the
account in ``.env`` is not needed for any of this).

How it works:

* The calendar page (``/CitrusFLForeclosures/calendar``) is a shell. It carries
  the storefront's encoded landing-page id in its script
  (``LandingPageId=...%3d%3d``), which is read from the page rather than
  hardcoded so a rotation cannot silently empty the source.
* ``POST /sheriffsales/landingpagesearch`` with that id returns an HTML fragment
  whose Kendo grid holds the WHOLE list as JSON (``"Data":[...]``) and its own
  count (``"total":37``). The count is the completeness assertion.
* Each row has the auction id, sale time, case number, status, and an ``Address``
  that is only sometimes complete: "4335 S TOM AVE" (no city or ZIP),
  ", DUNNELLON, FL 34434" (city only; the parcel is in the title) or a full
  line. So every live auction's own page (``/auction/index/{id}``, also public)
  is fetched for its ``Location`` (street, city, ZIP) and ``Parcel ID``.
* **Statuses**: ``Preview`` is a scheduled sale. ``Stayed`` (and postponed or
  cancelled) is read perfectly well and not marketed, so it is FILTERED with its
  status as the reason, not rejected.

Sale date is the ``ActualCloseTime`` date. The per-listing URL is the auction's
own public page. A parcel with no street is resolved through SiftMap like the
RealAuction counties.
"""

import json
import logging
import re
from datetime import datetime

from foreclosure_listings import adapters, normalize
from foreclosure_listings.firms.realauction import split_trailing_unit
from foreclosure_listings.models import (
    Listing, ParseOutcome, SourceFetchError,
)
from foreclosure_listings.states.fl import SOURCES
from foreclosure_listings.states.fl.counties import INDEX

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "citrus_bid4assets")

SITE = "https://www.bid4assets.com"
CALENDAR = f"{SITE}/CitrusFLForeclosures/calendar"
LIST_URL = f"{SITE}/sheriffsales/landingpagesearch"
COUNTY = INDEX.canonical("Citrus")

# Statuses that mean "this sale is going ahead".
LIVE_STATUSES = {"preview", "active", "open", "scheduled", "upcoming"}

_LANDING_ID_RE = re.compile(r"LandingPageId=([A-Za-z0-9%_\-]+)")
_CITY_ZIP_RE = re.compile(r"^(?P<city>.*?),?\s*(?:FL|Florida)\s+(?P<zip>\d{5})(?:-\d{4})?$", re.I)


# ── pure helpers, callable from fetch ──────────────────────────────────


def landing_id(calendar_html: str) -> str:
    m = _LANDING_ID_RE.search(calendar_html or "")
    return m.group(1) if m else ""


def read_list(html: str):
    """``(rows, declared_total)`` from the landing-page search fragment. Pure.

    Raises ``SourceFetchError`` when the grid is not there, so a changed page
    fails the fetch instead of reading as "no auctions".
    """
    i = (html or "").find('"Data":[')
    if i < 0:
        raise SourceFetchError("the landing-page search carried no Data array")
    try:
        rows, _end = json.JSONDecoder().raw_decode(html[i + len('"Data":'):])
    except ValueError as exc:
        raise SourceFetchError(f"the Data array was not valid JSON: {exc}") from exc
    m = re.search(r'"total":(\d+)', html)
    return rows, (int(m.group(1)) if m else None)


def is_live(row: dict) -> bool:
    return (str(row.get("AuctionStatusString") or "").strip().lower() in LIVE_STATUSES
            and not row.get("IsStayed") and not row.get("IsPostponed"))


def detail_url(auction_id) -> str:
    return f"{SITE}/auction/index/{auction_id}"


def read_detail(html: str) -> dict:
    """``{"street", "city", "zip", "parcel"}`` from an auction page. Pure."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    street = city_line = ""
    for strong in soup.find_all("strong"):
        if strong.get_text(strip=True).rstrip(":").lower() == "location":
            cell = strong.find_parent("td").find_next_sibling("td")
            if cell is not None:
                lines = [normalize.clean_text(x) for x in cell.get_text("\n").split("\n")]
                lines = [x for x in lines if x]
                if len(lines) >= 2:
                    street, city_line = lines[0], lines[-1]
                elif lines:
                    # a lone line is the city line on a parcel-only auction
                    if _CITY_ZIP_RE.match(lines[0]):
                        city_line = lines[0]
                    else:
                        street = lines[0]
            break
    m = _CITY_ZIP_RE.match(city_line) if city_line else None
    text = normalize.clean_text(soup.get_text(" "))
    pm = re.search(r"Parcel ID\s+(.+?)\s+Legal Description", text)
    return {"street": street, "city": m.group("city").strip() if m else "",
            "zip": m.group("zip") if m else "", "parcel": pm.group(1).strip() if pm else ""}


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    key = SPEC.key
    docs = []
    cal = ctx.http.get(key, CALENDAR, seq=0)
    cal.request["role"] = "calendar"
    docs.append(cal)
    lid = landing_id(cal.text)
    if not lid:
        raise SourceFetchError("no LandingPageId on the Citrus calendar page; the site changed")

    lst = ctx.http.post(
        key, LIST_URL, seq=1,
        data=f"LandingPageId={lid}&Keyword=&AuctionId=&ParcelNumber=&CourtCase=",
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": CALENDAR,
                 "Content-Type": "application/x-www-form-urlencoded"},
    )
    rows, total = read_list(lst.text)
    if total is not None and len(rows) < total:
        raise SourceFetchError(f"the grid declared {total} auctions but carried {len(rows)}")
    lst.request["role"] = "list"
    docs.append(lst)

    for n, row in enumerate(rows, start=2):
        if not is_live(row):
            continue
        d = ctx.http.get(key, detail_url(row["AuctionID"]), seq=n)
        d.request.update({"role": "detail", "auction_id": str(row["AuctionID"])})
        docs.append(d)
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    list_doc = next((d for d in docs if d.request.get("role") == "list"), None)
    if list_doc is None:
        out.shape_errors.append("no listing document was fetched")
        return out
    try:
        rows, total = read_list(list_doc.text)
    except SourceFetchError as exc:
        out.shape_errors.append(str(exc))
        return out
    if total is not None and len(rows) < total:
        out.shape_errors.append(f"the grid declared {total} auctions but carried {len(rows)}")
        return out
    out.declared_total = total
    out.rows_seen = len(rows)
    out.header_seen = sorted(rows[0].keys()) if rows else []

    missing = [k for k in ("AuctionID", "CourtCase", "ActualCloseTime", "AuctionStatusString")
               if rows and k not in rows[0]]
    if missing:
        out.shape_errors.append(f"the auction grid lost its {missing} field(s)")
        return out

    details = {d.request.get("auction_id"): d for d in docs if d.request.get("role") == "detail"}
    seen = set()
    for index, row in enumerate(rows):
        aid = str(row["AuctionID"])
        sale = normalize.parse_date((row.get("ActualCloseTime") or "")[:10]) \
            or _iso_date(row.get("ActualCloseTime"))
        if sale is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"auction {aid}: {row.get('ActualCloseTime')!r}",
                            sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
            continue

        listing = Listing(
            source=SPEC.key, snapshot_sha=list_doc.sha256, row_index=index, county=COUNTY,
            sale_date=sale, sale_date_raw=row.get("ActualCloseTime", ""), state="FL",
            case_number=(row.get("CourtCase") or "").strip(),
            opening_bid=normalize.parse_money(str(row.get("DebtAmount") or "")),
            sale_time="10:00 AM ET", place_of_sale="Online auction at bid4assets.com",
            listing_url=detail_url(aid),
            raw={"auction_id": aid, "status": row.get("AuctionStatusString", ""),
                 "plaintiff": row.get("Plaintiff", ""), "list_address": row.get("Address", ""),
                 "apn": row.get("Apn", "")},
        )

        if not is_live(row):
            status = (row.get("AuctionStatusString") or "unknown").strip()
            listing.filter_reason = f"the auction is {status.lower()}; not marketed"
            out.filtered.append(listing)
            continue

        detail_doc = details.get(aid)
        if detail_doc is None:
            adapters.reject(out, "SHAPE_MISMATCH", f"auction {aid}: its page was not fetched",
                            sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
            continue
        det = read_detail(detail_doc.text)
        parcel = det["parcel"] or (row.get("Apn") or "").strip()
        listing.raw["parcel_id"] = parcel

        street_raw = det["street"]
        no_number = bool(street_raw) and (not re.match(r"^\d", street_raw)
                                          or re.match(r"^0+\s", street_raw))
        if no_number:
            listing.raw["street_without_number"] = street_raw
            street_raw = ""
        street, unit = split_trailing_unit(street_raw)
        street, extra = normalize.extract_unit(street)
        listing.street, listing.unit = street, unit or extra
        listing.city = det["city"].title() if det["city"].isupper() else det["city"]
        listing.zip = det["zip"]

        if not listing.street:
            if re.search(r"\d", parcel):
                listing.raw["needs_apn_lookup"] = True
                out.listings.append(listing)          # resolved downstream through SiftMap
            else:
                listing.filter_reason = "no street address and no parcel number to look up"
                out.filtered.append(listing)
            continue
        adapters.emit(out, listing, ctx, seen, sha=list_doc.sha256)

    pending = sum(1 for l in out.filtered if "stayed" in l.filter_reason or "postponed" in l.filter_reason)
    if pending:
        out.notes.append(f"{pending} auction(s) are stayed or postponed and were not marketed")
    return out


def _iso_date(text):
    try:
        return datetime.fromisoformat((text or "")[:19]).date()
    except ValueError:
        return None
