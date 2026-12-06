"""Bid4Assets sheriff-sale calendars (one storefront page per county).

Generalised from the Florida Citrus / Okaloosa adapters by copying, not editing
them. Everything used is public (calendar page and ``/auction/index/<id>`` pages,
no login, no registration). Verified live 2026-12-06 on the 15 Pennsylvania
storefronts.

How a county is read:

* ``GET /<slug>/calendar`` is a shell that carries the storefront's encoded
  ``LandingPageId`` in its script. It is read from the page, never hardcoded, so
  a rotation fails loudly instead of emptying the source.
* ``POST /sheriffsales/landingpagesearch`` with that id returns the WHOLE list in
  one call (Philadelphia: 969 rows) as a Kendo-grid JSON ``"Data":[...]`` array
  together with its own ``"total":N``. The total is the completeness assertion.
  There is no paging.
* Each row carries ``AuctionID``, ``CourtCase``, ``ActualCloseTime`` (the sale
  date), ``AuctionStatusString``, ``Address``, ``Apn``, ``County`` and the
  parties. ``Address`` is a free-text field the county typed, so its shape varies
  by county: sometimes the full ``STREET, CITY, PA ZIP``, sometimes
  ``STREET CITY PA ZIP`` with no comma, sometimes the street alone. The
  auction's own page (``/auction/index/<id>``) shows a platform-normalised
  Location (street line + ``CITY, PA ZIP``) and is fetched ONLY for the rows
  whose list address cannot be split into street, city and ZIP on its own. That
  keeps Philadelphia at 3 requests instead of 733.
* **Statuses.** ``Preview`` is a scheduled sale. ``Stayed``, ``Postponed``,
  ``Sold``, ``Sold to Plaintiff`` and ``Sold for Costs`` are read perfectly well
  and not marketed, so they are FILTERED with their status as the reason, never
  rejected (the reject rate is the shape alarm).
* A county with no live auctions (Cameron on 2026-12-06) returns ``"total":0``.
  That is only accepted as an honest empty month when the spec says
  ``may_be_empty`` AND the page was demonstrably read (landing id found, grid
  present, declared total 0).
"""

import copy
import json
import logging
import re
from datetime import datetime

from foreclosure_listings import adapters, normalize
from foreclosure_listings.firms.realauction import split_trailing_unit
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError

logger = logging.getLogger(__name__)

SITE = "https://www.bid4assets.com"
LIST_URL = f"{SITE}/sheriffsales/landingpagesearch"

LIVE_STATUSES = {"preview", "active", "open", "scheduled", "upcoming"}

REQUIRED_FIELDS = ("AuctionID", "CourtCase", "ActualCloseTime", "AuctionStatusString", "Address")

_LANDING_ID_RE = re.compile(r"LandingPageId=([A-Za-z0-9%_\-]+)")
# "..., PA 17340", "... PA  15522", and the typo "PR" seen on one Armstrong row.
# The state token is any two letters ("PR", "OA" are typos seen live); a non-PA token is warned about.
_TAIL_RE = re.compile(r"^(?P<head>.*?)[,\s]+(?P<st>[A-Za-z]{2})\.?[,\s]+(?P<zip>\d{5})(?:-\d{4})?\s*$")
_CITY_LINE_RE = re.compile(
    r"^[,\s]*(?P<city>.*?)[,\s]*,\s*(?P<st>[A-Za-z]{2})\.?(?:[,\s]+(?P<zip>\d{5})(?:-\d{4})?)?\s*$")
_RANGE_RE = re.compile(r"^(\d+)\s*&\s*(\d+)\s+")
_DESIGNATOR_RE = re.compile(r"^(?:#\S*|[A-Za-z]?\d+[A-Za-z]?)$")
_AKA_RE = re.compile(r"\s+(?:a/k/a|a\.k\.a\.?|aka|f/k/a)\s+", re.I)
_UNIT_PREFIX_RE = re.compile(r"^(?:unit|apt\.?|apartment|suite|ste\.?|#)\s*([A-Za-z0-9\-]+)\s+(.+)$", re.I)
_PARCEL_SPLIT_RE = re.compile(r"\s*(?:;|\s+/\s*|\s*/\s+|\sAND\s|\s&\s)\s*", re.I)
_PLACEHOLDER_PARCELS = {"unknown", "n/a", "na", "none", "tbd", "-"}


# ── pure helpers (callable from fetch) ─────────────────────────────────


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


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def split_list_address(addr: str, fixed_city: str = "") -> dict:
    """Split the grid's free-text ``Address``. Pure.

    ``{"street", "city", "zip", "tail"}``; ``tail`` is True when a ``PA <zip>``
    ending was found. ``city`` is empty when the county wrote no comma between
    street and city ("502 Rockavon Road Narberth PA 19072"); the caller then
    leans on the auction page's street line to find the boundary.
    """
    a = _squash(addr)
    m = _TAIL_RE.match(a)
    if not m:
        return {"street": a, "city": "", "zip": "", "tail": False}
    head = m.group("head").strip().strip(",").strip()
    zip5 = m.group("zip")
    out = {"street": head, "city": "", "zip": zip5, "tail": True,
           "typo_state": m.group("st").upper() != "PA", "state_token": m.group("st").upper()}
    if fixed_city and head.upper().endswith(" " + fixed_city.upper()):
        out["street"] = head[: -len(fixed_city)].strip(" ,")
        out["city"] = fixed_city
    elif "," in head:
        street, city = head.rsplit(",", 1)
        out["street"], out["city"] = street.strip(" ,"), city.strip(" ,")
    return out


def list_parts(addr: str, fixed_city: str = "") -> list:
    """One ``split_list_address`` dict per property named in the grid ``Address``. Pure.

    A sale can name several houses ("A PHILADELPHIA PA 19132 & B PHILADELPHIA PA 19132 & C ...").
    Chester instead repeats ONE house under two spellings ("247 SEVEN SPRINGS LANE & 247 SEVEN
    SPRINGS LANE, DOWNINGTOWN PA"): when every part starts with the same house number it is one
    property and the first spelling is kept. A part without its own city/ZIP inherits the last
    part's, because the county writes the tail once.
    """
    a = _squash(addr)
    rm = _RANGE_RE.match(a)
    if rm:                                   # "121& 123 Bouch Rd" is one duplex address
        a = f"{rm.group(1)}-{rm.group(2)} " + a[rm.end():]
    pieces = [x for x in (t.strip() for t in re.split(r"\s+&\s+", a)) if x]
    if len(pieces) <= 1:
        return [split_list_address(a, fixed_city)]
    parts = [split_list_address(x, fixed_city) for x in pieces]
    first_nums = {(x.split() or [""])[0].upper() for x in pieces}
    tail = next((q for q in reversed(parts) if q["tail"] and q["city"]), None) \
        or next((q for q in reversed(parts) if q["tail"]), None)
    for q in parts:
        if tail is not None and not q["tail"]:
            q["zip"], q["tail"] = tail["zip"], True
            q["city"] = q["city"] or tail["city"]
    if len(first_nums) == 1 and all(re.match(r"^\d", x) for x in pieces):
        return [parts[0]]
    return parts


def needs_detail(row: dict, fixed_city: str = "") -> bool:
    """True when the list address alone cannot give street + city + ZIP for every property."""
    return any(not (p["street"] and p["city"] and p["zip"])
               for p in list_parts(row.get("Address") or "", fixed_city))


def read_detail(html: str) -> dict:
    """``{"lines": [...]}`` of the auction page's Location block. Pure."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for strong in soup.find_all("strong"):
        if strong.get_text(strip=True).rstrip(":").lower() == "location":
            td = strong.find_parent("td")
            cell = td.find_next_sibling("td") if td is not None else None
            if cell is not None:
                lines = [_squash(x) for x in cell.get_text("\n").split("\n")]
                return {"lines": [x for x in lines if x]}
    return {"lines": []}


def clean_parcel(apn: str):
    """``(first_parcel, all_parcels)``; placeholders such as "Unknown" are empty."""
    t = _squash(apn)
    if not t or t.lower() in _PLACEHOLDER_PARCELS:
        return "", []
    parts = [p for p in _PARCEL_SPLIT_RE.split(t) if p]
    return (parts[0] if parts else ""), parts


def pick_street(street: str):
    """``(street, aka)``: drop an a/k/a clause, rescuing the aka when the primary has no number."""
    parts = _AKA_RE.split(_squash(street))
    primary, akas = parts[0], parts[1:]
    if akas and not re.match(r"^\d", primary) and re.match(r"^\d", akas[0]):
        return akas[0], primary
    return primary, (akas[0] if akas else "")


def _title_city(city: str) -> str:
    c = _squash(city)
    return c.title() if c.isupper() else c


def _clean_city(city: str) -> str:
    c = _squash(city).strip(" ,")
    return _AKA_RE.split(c)[0].strip(" ,") if c else c


def _split_unit_tail(rest: str):
    """``(unit, city)`` from what follows the street when a unit sits in front of the city.

    "Unit 13 North Wales" -> ("13", "North Wales"); "Bldg 3, #108 Norristown" -> ("108", "Norristown");
    "Condo L 5F Aka Unit L5F Blue Bell AKA Pellyn" -> ("L5F", "Blue Bell"). The city starts after the
    LAST token that carries a digit (a unit id), which no Pennsylvania place name does.
    """
    toks = [t for t in re.split(r"[\s,]+", _squash(rest)) if t]
    if toks and toks[0].lower() in ("aka", "a/k/a", "a.k.a", "f/k/a"):
        return "", ""          # an alias street runs into the city; the boundary is not knowable
    last = -1
    for i, t in enumerate(toks):
        if _DESIGNATOR_RE.match(t):
            last = i
    if last < 0:
        return "", _squash(rest)
    return toks[last].lstrip("#").upper(), " ".join(toks[last + 1:])


def resolve_address(part: dict, detail_lines) -> dict:
    """Combine one split list address with (optionally) the auction page. Pure.

    ``part`` is a ``split_list_address`` dict. Returns
    ``{"street", "unit", "city", "zip", "aka", "warnings", "page_street"}``.
    """
    warnings = []
    street, city, zip5 = part["street"], part["city"], part["zip"]
    if part.get("typo_state"):
        warnings.append(f"the list address writes the state as {part.get('state_token')}; read as PA")
    unit = ""

    lines = detail_lines or []
    d_street = lines[0] if lines else ""
    d_city_line = lines[-1] if len(lines) >= 2 else ""

    if street and not city and zip5 and d_street:
        # No comma in the county's text: the page's street line marks the boundary.
        if street.lower().startswith(d_street.lower()) and len(street) > len(d_street):
            rest = street[len(d_street):].strip(" ,")
            street = street[:len(d_street)]
            unit, city = _split_unit_tail(rest)
        elif street.lower() != d_street.lower():
            warnings.append("the list street and the auction page street disagree")
    if (not city or not zip5) and d_city_line:
        # Remove the characters the page's 24-column street line pushed onto its city line.
        leftover = ""
        if d_street and street.lower().startswith(d_street.lower()) and len(street) > len(d_street):
            leftover = street[len(d_street):].strip()
        cl = d_city_line
        if leftover and cl.lower().startswith(leftover.lower()):
            cl = cl[len(leftover):].strip()
        cm = _CITY_LINE_RE.match(cl)
        if cm:
            u, c = _split_unit_tail(cm.group("city")) if re.search(r"\d", cm.group("city")) \
                else ("", cm.group("city").strip(" ,"))
            unit = unit or u
            city = city or c
            zip5 = zip5 or (cm.group("zip") or "")
    if not street and d_street:
        street = d_street

    if city and re.search(r"\d", city):               # "#108 Norristown" after a comma
        u, city = _split_unit_tail(city)
        unit = unit or u
    street, aka = pick_street(street)
    # A county sometimes writes "STREET CITY 19355 AKA ..." with no state: peel the city and ZIP off.
    if zip5 and street.endswith(zip5):
        street = street[: -len(zip5)].strip(" ,")
        if city and street.lower().endswith(" " + city.lower()):
            street = street[: -len(city)].strip(" ,")
    street, extra_unit = normalize.extract_unit(street)
    street, trailing = split_trailing_unit(street)
    return {"street": street, "unit": unit or trailing or extra_unit, "city": _clean_city(city),
            "zip": zip5, "aka": aka, "warnings": warnings,
            "page_street": d_street}


# ── the firm ───────────────────────────────────────────────────────────


class Bid4Assets:
    """One county's Bid4Assets sheriff-sale storefront, bound to a spec."""

    def __init__(self, spec, counties, *, slug: str, county: str, state: str,
                 fixed_city: str = "", sale_time_default: str = "12:00 PM ET"):
        self.spec = spec
        self.counties = counties
        self.slug = slug
        self.state = state
        self.county = counties.canonical(county) or county
        self.county_label = county                # what the grid's County field should say
        self.fixed_city = fixed_city
        self.calendar_url = f"{SITE}/{slug}/calendar"
        self.sale_time_default = sale_time_default

    @classmethod
    def for_county(cls, spec, counties, cfg: dict):
        return cls(spec, counties, slug=cfg["slug"], county=cfg["county"], state=cfg.get("state", "PA"),
                   fixed_city=cfg.get("fixed_city", ""))

    # fetch ─────────────────────────────────────────────────────────────

    def fetch(self, ctx):
        key = self.spec.key
        docs = []
        cal = ctx.http.get(key, self.calendar_url, seq=0)
        cal.request["role"] = "calendar"
        docs.append(cal)
        lid = landing_id(cal.text)
        if not lid:
            raise SourceFetchError(f"no LandingPageId on {self.calendar_url}; the storefront changed")

        lst = ctx.http.post(
            key, LIST_URL, seq=1,
            data=f"LandingPageId={lid}&Keyword=&AuctionId=&ParcelNumber=&CourtCase=",
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": self.calendar_url,
                     "Content-Type": "application/x-www-form-urlencoded"},
        )
        rows, total = read_list(lst.text)
        if total is not None and len(rows) < total:
            raise SourceFetchError(f"the grid declared {total} auctions but carried {len(rows)}")
        lst.request["role"] = "list"
        docs.append(lst)

        for n, row in enumerate(rows, start=2):
            if not is_live(row) or not needs_detail(row, self.fixed_city):
                continue
            d = ctx.http.get(key, detail_url(row["AuctionID"]), seq=n)
            d.request.update({"role": "detail", "auction_id": str(row["AuctionID"])})
            docs.append(d)
        return docs

    # parse (pure) ──────────────────────────────────────────────────────

    def _finish(self, listing, part, lines, out, ctx, seen, sha):
        adr = resolve_address(part, lines)
        listing.warnings.extend(adr["warnings"])
        if adr["aka"]:
            listing.raw["aka"] = adr["aka"]
        street = adr["street"]
        pstreet = adr["page_street"]
        if street and pstreet and (street.split() or [""])[0].upper() != (pstreet.split() or [""])[0].upper() \
                and not street.lower().startswith(pstreet.lower()[:12]):
            listing.raw["review_reason"] = (f"the list address ({street!r}) and the auction page "
                                            f"({pstreet!r}) name different streets; check the case")
        if street and (not re.match(r"^\d", street) or re.match(r"^0+\s", street)):
            listing.raw["street_without_number"] = street
            street = ""
        listing.street, listing.unit = street, adr["unit"]
        listing.city = _title_city(adr["city"])
        listing.zip = adr["zip"]
        parcel = listing.raw.get("parcel_id", "")
        if not listing.street:
            if re.search(r"\d", parcel):
                listing.raw["needs_apn_lookup"] = True
                adapters.emit(out, listing, ctx, seen, sha=sha)
            else:
                listing.filter_reason = "no street address and no parcel number to look up"
                out.filtered.append(listing)
            return
        if not listing.city or not listing.zip:
            listing.warnings.append("city or ZIP not published; left to SiftMap/Smarty")
        adapters.emit(out, listing, ctx, seen, sha=sha)

    def parse(self, docs, ctx) -> ParseOutcome:
        spec = self.spec
        out = ParseOutcome(source=spec.key)
        cal_doc = next((d for d in docs if d.request.get("role") == "calendar"), None)
        list_doc = next((d for d in docs if d.request.get("role") == "list"), None)
        if list_doc is None or cal_doc is None:
            out.shape_errors.append("no listing document was fetched")
            return out
        if not landing_id(cal_doc.text):
            out.shape_errors.append("the calendar page carries no LandingPageId; the storefront changed")
            return out
        try:
            rows, total = read_list(list_doc.text)
        except SourceFetchError as exc:
            out.shape_errors.append(str(exc))
            return out
        if total is None:
            out.shape_errors.append("the grid declared no total, so completeness cannot be asserted")
            return out
        if len(rows) != total:
            out.shape_errors.append(f"the grid declared {total} auctions but carried {len(rows)}")
            return out
        out.declared_total = total
        out.rows_seen = len(rows)
        out.header_seen = sorted(rows[0].keys()) if rows else []

        if not rows:
            out.notes.append("no auctions on the storefront (the page was read: grid present, total 0)")
            return out

        missing = [k for k in REQUIRED_FIELDS if k not in rows[0]]
        if missing:
            out.shape_errors.append(f"the auction grid lost its {missing} field(s)")
            return out
        wrong = sorted({str(r.get("County") or "") for r in rows
                        if self.counties.canonical(str(r.get("County") or "")) != self.county})
        if wrong:
            out.shape_errors.append(
                f"the storefront carries auctions for {wrong}, expected only {self.county}; "
                "the page or its landing id points at another county")
            return out
        addr_ok = sum(1 for r in rows if _squash(r.get("Address")))
        if addr_ok < 0.8 * len(rows):
            out.shape_errors.append(
                f"only {addr_ok} of {len(rows)} rows carry an Address; the grid changed shape")
            return out

        details = {d.request.get("auction_id"): d for d in docs if d.request.get("role") == "detail"}
        seen = set()
        stale = 0
        for index, row in enumerate(rows):
            aid = str(row["AuctionID"])
            sale = (normalize.parse_date((row.get("ActualCloseTime") or "")[:10])
                    or _iso_date(row.get("ActualCloseTime")))
            if sale is None:
                adapters.reject(out, "UNPARSEABLE_DATE", f"auction {aid}: {row.get('ActualCloseTime')!r}",
                                sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
                continue

            parcel, parcels_all = clean_parcel(row.get("Apn") or "")
            listing = Listing(
                source=spec.key, snapshot_sha=list_doc.sha256, row_index=index, county=self.county,
                sale_date=sale, sale_date_raw=row.get("ActualCloseTime", ""), state=self.state,
                case_number=_squash(row.get("CourtCase")),
                opening_bid=normalize.parse_money(str(row.get("DebtAmount") or "")),
                sale_time=(f"{_squash(row.get('CloseTimeAsString'))} ET"
                           if _squash(row.get("CloseTimeAsString")) else self.sale_time_default),
                place_of_sale="Online auction at bid4assets.com",
                listing_url=detail_url(aid),
                raw={"auction_id": aid, "status": row.get("AuctionStatusString", ""),
                     "plaintiff": _squash(row.get("Plaintiff")), "defendant": _squash(row.get("Defendant")),
                     "list_address": _squash(row.get("Address")), "township": _squash(row.get("Township")),
                     "parcel_id": parcel, "parcels_all": parcels_all},
            )

            if not is_live(row):
                status = _squash(row.get("AuctionStatusString")) or "unknown"
                listing.filter_reason = f"the auction is {status.lower()}; not marketed"
                out.filtered.append(listing)       # a decision, never offered to the deduper
                if status.lower() not in ("stayed", "postponed"):
                    stale += 1
                continue

            lines = []
            if needs_detail(row, self.fixed_city):
                detail_doc = details.get(aid)
                if detail_doc is None:
                    adapters.reject(out, "SHAPE_MISMATCH", f"auction {aid}: its page was not fetched",
                                    sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
                    continue
                lines = read_detail(detail_doc.text)["lines"]
                if not lines:
                    adapters.reject(out, "SHAPE_MISMATCH",
                                    f"auction {aid}: the page has no Location block",
                                    sha=list_doc.sha256, index=index, raw={"AuctionID": aid})
                    continue
            parts = list_parts(row.get("Address") or "", self.fixed_city)
            # The page describes one property; only a single-house sale may lean on it.
            part_lines = lines if len(parts) == 1 else []
            if len(parts) > 1:
                out.rows_seen += len(parts) - 1          # each house is its own row in the accounting
                listing.raw["multi_property"] = len(parts)
            # Parcels pair with houses only when the counts agree; otherwise none is guessed.
            pair = len(parcels_all) == len(parts)
            for n, part in enumerate(parts):
                lst = listing if n == 0 else copy.deepcopy(listing)
                if len(parts) > 1:
                    lst.raw = dict(lst.raw, part=n + 1)
                    lst.raw["parcel_id"] = parcels_all[n] if pair else ""
                self._finish(lst, part, part_lines, out, ctx, seen, list_doc.sha256)

        pending = sum(1 for l in out.filtered if "stayed" in l.filter_reason or "postponed" in l.filter_reason)
        if pending:
            out.notes.append(f"{pending} auction(s) are stayed or postponed and were not marketed")
        if stale:
            out.notes.append(f"{stale} auction(s) already sold or closed")
        return out


def _iso_date(text):
    try:
        return datetime.fromisoformat((text or "")[:19]).date()
    except ValueError:
        return None
