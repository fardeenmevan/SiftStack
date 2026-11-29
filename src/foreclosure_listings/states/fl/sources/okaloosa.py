"""Okaloosa County Clerk foreclosures, sold on Bid4Assets (``/OkaloosaFL/calendar``).

Same platform as ``citrus_bid4assets`` and the transport/list helpers are reused
from it (``landing_id``, ``read_list``, ``is_live``, ``detail_url``). What differs
is the **address**, which is the whole reason this is its own module. Verified
2026-11-29 (21 auctions, 17 Preview + 4 Stayed):

* the grid's ``Address`` is a party-name title for some auctions ("LAKEVIEW LOAN
  SERVICING LLC vs. GARRETT ..."), a street with a notice's boilerplate glued on
  ("100 Gulf Shore Drive, #104, Destin, FL 32541 Any person claiming an interest
  in the surplus ..."), or a bare street with no city. It cannot be trusted;
* each live auction's own page (public) has a ``Location`` block that is right
  most of the time but has its own quirks: trailing commas ("2869 SHOFFNER AVE,"),
  the city glued onto the street line ("100 Gulf Shore Drive, #104, Destin, FL")
  with a junk second line ("#104, FL 32541"), and the literal "FL" on an auction
  that publishes no address at all;
* **no parcel number is published**, so SiftMap can only be checked by address.

``read_location`` is the cleaner. An auction whose Location has no street that
starts with a house number is FILTERED as "no address published" (its title is a
case caption and its legal description is the only locator): a stayed or
address-less sale must never be guessed into a skip-trace row.

**Operator-confirmed addresses.** An auction that publishes no address can be looked up by
hand (its legal description names the subdivision or road) and put in
``_state/okaloosa/manual_matches.csv`` (``case_number, street, city, zip, parcel``). The
file is carried into the run as a snapshot document so ``--replay`` reproduces it. Case
numbers are compared ignoring punctuation and case, because Okaloosa writes the same
kind of number two ways ("2025-CA-003314-F" and "2025CA001340F").

Statuses: ``Preview`` is a scheduled sale; ``Stayed``/postponed/cancelled are
read perfectly well and not marketed, so they are filtered with the status as
the reason, not rejected.
"""

import csv
import io
import json
import logging
import re
from pathlib import Path

from foreclosure_listings import adapters, normalize
from foreclosure_listings.firms.realauction import split_trailing_unit
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.fl import SOURCES
from foreclosure_listings.states.fl.counties import INDEX
from foreclosure_listings.states.fl.sources import citrus_bid4assets as b4a

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "okaloosa")

CALENDAR = f"{b4a.SITE}/OkaloosaFL/calendar"
COUNTY = INDEX.canonical("Okaloosa")

_CITY_TAIL_RE = re.compile(r",\s*([A-Za-z][A-Za-z .'\-]+?),?\s*FL\.?\s*$", re.I)
_CITY_ZIP_RE = re.compile(r"^([A-Za-z][A-Za-z .'\-]+?),?\s*FL\.?\s+(\d{5})", re.I)


def _is_street(text: str) -> bool:
    """A real street line: a house number, then a word, and nothing that reads like a case caption.

    "21st MORTGAGE CORPORATION vs. PATTERSON ..." starts with digits and is NOT a street; the
    first live run shipped exactly that, so a house number alone is not evidence.
    """
    t = (text or "").strip()
    if len(t) > 70 or re.search(r"\bvs\.?\b|\bet al\b", t, re.I):
        return False
    return bool(re.match(r"^\d+(?:-\d+)?[A-Za-z]?\s+[A-Za-z0-9]", t)) and not re.match(r"^\d+(?:st|nd|rd|th)\s+[A-Za-z]+\s+(?:corp|llc|inc|bank|mortgage|trust)", t, re.I)


def read_location(html: str) -> dict:
    """``{"street", "unit", "city", "zip", "parcel", "why"}`` from an auction page. Pure.

    ``street`` is empty (and ``why`` says so) when the page publishes no usable
    street address.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    lines = []
    for strong in soup.find_all("strong"):
        if strong.get_text(strip=True).rstrip(":").lower() == "location":
            cell = strong.find_parent("td")
            cell = cell.find_next_sibling("td") if cell is not None else None
            if cell is not None:
                lines = [normalize.clean_text(x) for x in cell.get_text("\n").split("\n")]
                lines = [x for x in lines if x]
            break
    text = normalize.clean_text(soup.get_text(" "))
    pm = re.search(r"Parcel ID\s+(.+?)\s+Legal Description", text)
    out = {"street": "", "unit": "", "city": "", "zip": "", "parcel": (pm.group(1).strip() if pm else ""),
           "why": ""}
    if not lines:
        out["why"] = "the auction page has no Location block"
        return out

    first = lines[0]
    joined = " ".join(lines)
    zm = re.search(r"\bFL\.?\s+(\d{5})", joined, re.I)
    out["zip"] = zm.group(1) if zm else ""

    street = first
    cm = _CITY_TAIL_RE.search(first)
    if cm and not cm.group(1).lstrip().startswith("#"):
        out["city"] = cm.group(1).strip()
        street = first[:cm.start()]
    elif len(lines) > 1:
        lm = _CITY_ZIP_RE.match(lines[-1])
        if lm:
            out["city"] = lm.group(1).strip()
    street = re.sub(r",\s*#", " #", street).strip(" ,")
    street = re.sub(r"\s*,\s*,+", ",", street).strip(" ,")
    if not _is_street(street):
        out["why"] = "no address published (the notice carries a case caption and a legal description only)"
        return out
    if street.upper() == street:
        street = street.title()
    street, unit = split_trailing_unit(street)
    street, extra = normalize.extract_unit(street)
    out["street"], out["unit"] = street, (unit or extra)
    return out


# ── manual addresses ───────────────────────────────────────────────────

MANUAL_NAME = "manual_matches.csv"


def _norm_case(text: str) -> str:
    return "".join(c for c in (text or "").upper() if c.isalnum())


def load_manual(raw: bytes) -> dict:
    """``{normalized case number: row}``; rows without a street are skipped."""
    rows = {}
    for r in csv.DictReader(io.StringIO((raw or b"").decode("utf-8-sig"))):
        if _norm_case(r.get("case_number")) and (r.get("street") or "").strip():
            rows[_norm_case(r["case_number"])] = r
    return rows


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    from foreclosure_listings import snapshots, writers

    key = SPEC.key
    docs = []
    cal = ctx.http.get(key, CALENDAR, seq=0)
    cal.request["role"] = "calendar"
    docs.append(cal)
    lid = b4a.landing_id(cal.text)
    if not lid:
        raise SourceFetchError("no LandingPageId on the Okaloosa calendar page; the site changed")

    lst = ctx.http.post(
        key, b4a.LIST_URL, seq=1,
        data=f"LandingPageId={lid}&Keyword=&AuctionId=&ParcelNumber=&CourtCase=",
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": CALENDAR,
                 "Content-Type": "application/x-www-form-urlencoded"},
    )
    rows, total = b4a.read_list(lst.text)
    if total is not None and len(rows) < total:
        raise SourceFetchError(f"the grid declared {total} auctions but carried {len(rows)}")
    lst.request["role"] = "list"
    docs.append(lst)

    for n, row in enumerate(rows, start=2):
        if not b4a.is_live(row):
            continue
        sale = normalize.parse_date((row.get("ActualCloseTime") or "")[:10]) or b4a._iso_date(row.get("ActualCloseTime"))
        if sale is None or sale < ctx.window_start:
            continue                      # outside the lead window: no page fetch needed
        d = ctx.http.get(key, b4a.detail_url(row["AuctionID"]), seq=n)
        d.request.update({"role": "detail", "auction_id": str(row["AuctionID"])})
        docs.append(d)
    mpath = Path(writers.STATE_ROOT) / "okaloosa" / MANUAL_NAME
    if mpath.exists():
        m = snapshots.make_doc(key, "text", f"file://{MANUAL_NAME}", mpath.read_bytes(),
                               seq=len(rows) + 3, transport="http")
        m.request["role"] = "manual"
        docs.append(m)
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    list_doc = next((d for d in docs if d.request.get("role") == "list"), None)
    if list_doc is None:
        out.shape_errors.append("no listing document was fetched")
        return out
    try:
        rows, total = b4a.read_list(list_doc.text)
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
    manual_doc = next((d for d in docs if d.request.get("role") == "manual"), None)
    manual = load_manual(manual_doc.body) if manual_doc is not None else {}
    seen = set()
    for index, row in enumerate(rows):
        aid = str(row["AuctionID"])
        sale = normalize.parse_date((row.get("ActualCloseTime") or "")[:10]) or b4a._iso_date(row.get("ActualCloseTime"))
        if sale is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"auction {aid}: {row.get('ActualCloseTime')!r}",
                            sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
            continue
        tz = (row.get("TimeZoneSuffix") or "").strip()
        listing = Listing(
            source=SPEC.key, snapshot_sha=list_doc.sha256, row_index=index, county=COUNTY,
            sale_date=sale, sale_date_raw=row.get("ActualCloseTime", ""), state="FL",
            case_number=(row.get("CourtCase") or "").strip(),
            opening_bid=normalize.parse_money(str(row.get("DebtAmount") or "")),
            sale_time=(row["ActualCloseTime"][11:16] + (f" {tz}" if tz else "")),
            place_of_sale="Online auction at bid4assets.com",
            listing_url=b4a.detail_url(aid),
            raw={"auction_id": aid, "status": row.get("AuctionStatusString", ""),
                 "plaintiff": row.get("Plaintiff") or "", "defendant": row.get("Defendant") or "",
                 "grid_address": (row.get("Address") or "")[:200]},
        )

        if not b4a.is_live(row):
            status = (row.get("AuctionStatusString") or "unknown").strip()
            listing.filter_reason = f"the auction is {status.lower()}; not marketed"
            out.filtered.append(listing)
            continue
        if sale < ctx.window_start:
            listing.filter_reason = "sale is before the lead window"
            out.filtered.append(listing)
            continue

        detail_doc = details.get(aid)
        if detail_doc is None:
            adapters.reject(out, "SHAPE_MISMATCH", f"auction {aid}: its page was not fetched",
                            sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
            continue
        loc = read_location(detail_doc.text)
        listing.raw["parcel_id"] = loc["parcel"]
        m = manual.get(_norm_case(listing.case_number)) if not loc["street"] else None
        if m is not None:
            street, extra = normalize.extract_unit(normalize.standardize_street(normalize.clean_text(m["street"])))
            loc.update(street=street, unit=extra, city=normalize.clean_text(m.get("city", "")),
                       zip=(m.get("zip") or "").strip()[:5])
            if (m.get("parcel") or "").strip():
                listing.raw["parcel_id"] = m["parcel"].strip()
            listing.raw["matched_by"] = "operator-confirmed (manual_matches.csv)"
        if not loc["street"]:
            listing.filter_reason = loc["why"]
            out.filtered.append(listing)
            continue
        listing.street, listing.unit = loc["street"], loc["unit"]
        listing.city = loc["city"].title() if loc["city"].isupper() else loc["city"]
        listing.zip = loc["zip"]
        adapters.emit(out, listing, ctx, seen, sha=list_doc.sha256)

    stayed = sum(1 for l in out.filtered if "stayed" in l.filter_reason or "postponed" in l.filter_reason)
    if stayed:
        out.notes.append(f"{stayed} auction(s) are stayed or postponed and were not marketed")
    return out
