"""Sumter County Clerk foreclosure sales.

One static page of cards at ``/courts/foreclosures/foreclosure-sales/``. Verified
2026-11-29: 41 cards from 07/2026 forward (34 ``scheduled``, 7 ``cancelled``);
each card is labelled ``Status``, ``Sale Date`` (MM/DD/YYYY), ``Case Number``,
``Judgement Amount``, ``Parties`` ("PLAINTIFF -VS- DEFENDANT") and ``Address``.
38 carry an address and 3 do not (cancelled sales); a card with no address is
FILTERED, never guessed.

Addresses are "42 ROBIN RD, WILDWOOD, FL 34785" except two with no commas
("1258 NILES COURT THE VILLAGES FL  32162", "9252 CR 647S BUSHNELL FL  33513"),
which are split on a known Sumter city. An address whose city cannot be found is
kept with an empty city so the pipeline holds it for review instead of shipping a
street with the wrong city.

The page states the sale time and place once in its intro ("... auctioned at
10:00am at the Sumter County Courthouse ..."); both are read from it rather than
hardcoded so a change shows up in the Notes line's data.

``read_cards`` is shared with ``sumter_tax_deeds``, which is the same CMS template.
"""

import logging
import re

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.fl import SOURCES
from foreclosure_listings.states.fl.counties import INDEX

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "sumter")
URL = SPEC.common_url
COUNTY = INDEX.canonical("Sumter")

REQUIRED = {"Status", "Sale Date", "Case Number", "Parties"}

# Cities in and around Sumter County, longest first so "LAKE PANASOFFKEE" beats "LAKE".
SUMTER_CITIES = sorted([
    "THE VILLAGES", "THE VLGS", "WILDWOOD", "BUSHNELL", "WEBSTER", "COLEMAN", "SUMTERVILLE", "LAKE PANASOFFKEE",
    "CENTER HILL", "OXFORD", "LAKE PANASOFKEE", "OCALA", "LEESBURG", "BELLEVIEW", "FRUITLAND PARK",
    "LADY LAKE", "DADE CITY", "LAKE CITY",
], key=len, reverse=True)

_CITY_ALIAS = {"THE VLGS": "THE VILLAGES"}      # the county's own abbreviation

_COMMA_RE = re.compile(r"^(?P<street>.+?),\s*(?P<city>[^,]+?),?\s*FL\.?\s*(?P<zip>\d{5})", re.I)
_NOCOMMA_RE = re.compile(r"^(?P<rest>.+?)\s+FL\.?\s+(?P<zip>\d{5})", re.I)


def _no_comma_before_city(t: str):
    m = _NOCOMMA_RE.match(t)
    if not m:
        return None
    rest = m.group("rest").strip(" ,")
    for city in SUMTER_CITIES:
        if rest.upper().endswith(" " + city):
            return rest[: -len(city)].strip(" ,"), _CITY_ALIAS.get(city, city), m.group("zip")
    return None


def split_address(text: str):
    """``(street, city, zip)`` from a Sumter address string; city is "" if it cannot be told.

    Three shapes: "STREET, CITY, FL ZIP" (two commas), "STREET CITY FL ZIP" (none) and
    "STREET THE VILLAGES, FL ZIP" (ONE comma, after the city). The one-comma form must be
    tried against the known-city list FIRST, or the comma before the state is read as the
    street/city divider and the city stays glued to the street.
    """
    t = normalize.clean_text(text)
    if not t:
        return "", "", ""
    if t.count(",") <= 1:
        got = _no_comma_before_city(t)
        if got:
            return got
    m = _COMMA_RE.match(t)
    if m:
        city = m.group("city").strip()
        return m.group("street").strip(" ,"), _CITY_ALIAS.get(city.upper(), city), m.group("zip")
    m = _NOCOMMA_RE.match(t)
    if m:
        return m.group("rest").strip(" ,"), "", m.group("zip")
    return t, "", ""


def read_cards(html: str):
    """``(cards, labels_seen)``: one ``{label: text}`` dict per card, in page order. Pure.

    A card is the grid container holding ``table-label`` blocks. The Address value
    is an ``<a>`` (a Google search link) rather than a ``<strong>``.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    cards, order = {}, []
    for label in soup.find_all("label", class_="table-label"):
        block = label.parent
        container = block.parent if block is not None else None
        if container is None:
            continue
        val = block.find("strong") or block.find("a")
        text = normalize.clean_text(val.get_text(" ")) if val is not None else ""
        cid = id(container)
        if cid not in cards:
            cards[cid] = {}
            order.append(cid)
        cards[cid][normalize.clean_text(label.get_text(" "))] = text
    result = [cards[c] for c in order]
    seen = sorted({k for c in result for k in c})
    return result, seen


def intro_time_and_place(html: str):
    """``(time, place)`` from the page intro, with the place falling back to the courthouse."""
    from bs4 import BeautifulSoup

    text = normalize.clean_text(BeautifulSoup(html or "", "html.parser").get_text(" "))
    tm = re.search(r"auctioned at\s+(\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)", text, re.I)
    when = re.sub(r"\s+", " ", tm.group(1)).upper().replace(".", "") if tm else ""
    pm = re.search(r"auctioned at\s+[\d:apm. ]+at the\s+(.+?)(?:\s+Status|\s+Sale Date|$)", text, re.I)
    place = normalize.clean_text(pm.group(1))[:120] if pm else "Sumter County Courthouse"
    return when, place


def fetch(ctx):
    doc = ctx.http.get(SPEC.key, URL, seq=0)
    doc.request["role"] = "page"
    return [doc]


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    page = next((d for d in docs if d.request.get("role") == "page"), None)
    if page is None:
        out.shape_errors.append("no page was fetched")
        return out
    cards, labels = read_cards(page.text)
    out.header_seen = labels
    if not cards:
        out.shape_errors.append("the page has no sale cards; the layout changed")
        return out
    for i, c in enumerate(cards):
        absent = REQUIRED - set(c)
        if absent:
            out.shape_errors.append(f"card {i + 1} lost its {sorted(absent)} label(s)")
            return out
    when, place = intro_time_and_place(page.text)

    out.rows_seen = len(cards)
    seen = set()
    for i, c in enumerate(cards):
        sale = normalize.parse_date(c["Sale Date"])
        if sale is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"case {c['Case Number']}: {c['Sale Date']!r}",
                            sha=page.sha256, index=i, raw=c)
            continue
        street, city, zip5 = split_address(c.get("Address", ""))
        listing = Listing(
            source=SPEC.key, snapshot_sha=page.sha256, row_index=i, county=COUNTY, sale_date=sale,
            sale_date_raw=c["Sale Date"], state="FL", case_number=c["Case Number"],
            sale_time=when, place_of_sale=place, listing_url=URL,
            raw={"status": c["Status"], "parties": c["Parties"], "judgment": c.get("Judgement Amount", ""),
                 "address_raw": c.get("Address", "")},
        )
        status = c["Status"].strip().lower()
        if status != "scheduled":
            listing.filter_reason = f"the sale is {status}; not marketed"
            out.filtered.append(listing)
            continue
        if not street or not re.match(r"^\d", street):
            listing.filter_reason = "no address published for this sale"
            out.filtered.append(listing)
            continue
        if street.upper() == street:
            street = street.title()
        street, extra = normalize.extract_unit(street)
        listing.street, listing.unit = street, extra
        listing.city = city.title() if city.isupper() else city
        listing.zip = zip5
        adapters.emit(out, listing, ctx, seen, sha=page.sha256)

    cancelled = sum(1 for l in out.filtered if "cancel" in l.filter_reason)
    if cancelled:
        out.notes.append(f"{cancelled} sale(s) are cancelled and were not marketed")
    return out
