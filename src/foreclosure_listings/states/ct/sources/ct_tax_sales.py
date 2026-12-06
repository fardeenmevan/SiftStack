"""Connecticut municipal tax sales, from https://cttaxsales.com/upcoming-tax-sales/.

One static WordPress page. Each municipality is a block:

    MUNICIPALITY: Town of Suffield
    AUCTION DATE: 2:00 p.m. on December 10, 2026
    LOCATION: Suffield Town Hall, 83 Mountain Road, Suffield CT
    <linked address>, <linked address> ...      (each link is that property's notice PDF)

Under Connecticut law a tax sale is a public auction run by the municipality's
tax collector and ends in a tax collector's deed, so these ship as
"Tax Deed Sale". A block can also read "AUCTION HAS BEEN CANCELLED DUE TO
BANKRUPTCY", "PROPERTIES TBA" or carry the date "TBA"; those become FILTERED
rows with that reason so they are visible, never silently dropped.

The same dedupe rule as everywhere: ``Listing.county`` is the property's town.
Vacant land (house number 0, or an acreage-only description) is filtered.
robots.txt allows the page (``Disallow: /*?`` only) and asks for a 3 second
crawl delay, which the HTTP transport's pacing already exceeds.
"""

import re
from datetime import date

from foreclosure_listings import adapters, normalize, transports
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.ct import SOURCES, towns

SPEC = next(s for s in SOURCES if s.key == "ct_tax_sales")
URL = "https://cttaxsales.com/upcoming-tax-sales/"

_MUNI = re.compile(r"MUNICIPALITY:\s*(.+)", re.I)
_DATE = re.compile(r"AUCTION DATE:\s*(.+)", re.I)
_LOC = re.compile(r"LOCATION:\s*(.+)", re.I)
_NAMED_DATE = re.compile(r"([A-Z][a-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})")
_TIME = re.compile(r"(\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?)", re.I)
_CANCEL = re.compile(r"cancel+ed|postponed|withdrawn", re.I)
_TBA = re.compile(r"\bTBA\b", re.I)


def fetch(ctx):
    return [transports.get_html(ctx, SPEC.key, URL, seq=0)]


# ── pure helpers ───────────────────────────────────────────────────────


def _lines(p):
    """Items under one <p>: ``(text, href)`` for each link, ``(text, "")`` for loose text lines."""
    from bs4 import NavigableString, Tag

    items, buf = [], []

    def flush():
        t = normalize.clean_text(" ".join(buf))
        if t:
            items.append((t, ""))
        buf.clear()

    for ch in p.children:
        if isinstance(ch, Tag) and ch.name == "a":
            flush()
            t = normalize.clean_text(ch.get_text(" ", strip=True))
            if t:
                items.append((t, ch.get("href", "")))
        elif isinstance(ch, Tag) and ch.name == "br":
            flush()
        elif isinstance(ch, NavigableString):
            buf.append(str(ch))
        elif isinstance(ch, Tag):
            buf.append(ch.get_text(" ", strip=True))
    flush()
    return items


def split_entry(text: str, muni_town: str = "") -> list:
    """One link's text -> ``[{street, unit, town, flags}]``, one per property named in it."""
    t = normalize.clean_text(text)
    t = re.sub(r"\ba/?k/?a\b[^,]*", "", t, flags=re.I).strip(" ,")
    flags = []
    if re.match(r"(?i)mobile\s+home", t):
        flags.append("mobile home")
    t = re.sub(r"(?i)^mobile\s+home\s+(?:at|on)\s+", "", t)
    t = re.sub(r"[,\s]*\bCT\b\.?\s*$", "", t, flags=re.I).strip(" ,")
    segs = re.split(r"(?:,\s*(?:and\s+)?|\s+and\s+)(?=\d)", t)
    out = []
    last_town = ""
    for seg in reversed(segs):
        seg = seg.strip(" ,")
        unit = ""
        parts = [p.strip() for p in seg.split(",") if p.strip()]
        town = ""
        if len(parts) >= 2 and not re.match(r"(?i)^(unit|apt|suite|ste|#|trailer|lot|building|bldg)\b", parts[-1]):
            town = parts[-1]
            parts = parts[:-1]
        extras = [p for p in parts[1:] if re.match(r"(?i)^(unit|apt|suite|ste|#|trailer|lot|building|bldg)\b", p)]
        street = parts[0] if parts else ""
        if extras:
            unit = ", ".join(extras)
        if not town:
            town = last_town or muni_town
        else:
            last_town = town
        street = re.sub(r"^(\d+[A-Za-z]?)\s+on\s+", r"\1 ", street)
        out.append({"street": street, "unit": unit, "town": town, "flags": list(flags)})
    out.reverse()
    return out


def _auction(line: str):
    """``(date|None, time, tba)`` from the text after "AUCTION DATE:"."""
    if _TBA.search(line) and not _NAMED_DATE.search(line):
        return None, "", True
    m = _NAMED_DATE.search(line)
    d = None
    if m:
        d = normalize.parse_date(f"{m.group(1)} {m.group(2)}, {m.group(3)}")
    tm = _TIME.search(line)
    return d, (tm.group(1).strip() if tm else ""), False


def _muni_town(name: str) -> str:
    n = re.sub(r"(?i)^(town|city|borough)\s+of\s+", "", name.strip())
    m = re.search(r"\(([^)]+)\)", n)
    if m:                                    # "Woodlake Tax District (Woodbury)"
        return towns.resolve(m.group(1))[0]
    if "," in n:                             # "Candlewood Lake Estates, New Milford Tax District"
        tail = re.sub(r"(?i)\s*tax\s+district\s*$", "", n.split(",")[-1]).strip()
        return towns.resolve(tail)[0]
    return towns.resolve(n)[0]


def blocks(html: str):
    """Yield one dict per municipality: name, auction line, location, entries, notes."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one(".entry-content") or soup.find("main") or soup.body or soup
    cur = None
    for p in root.find_all("p"):
        text = p.get_text("\n")
        if _MUNI.search(text):
            if cur:
                yield cur
            cur = {"municipality": "", "auction": "", "location": "", "entries": [], "notes": []}
            for ln in (normalize.clean_text(x) for x in text.split("\n")):
                for rx, key in ((_MUNI, "municipality"), (_DATE, "auction"), (_LOC, "location")):
                    mm = rx.search(ln)
                    if mm:
                        cur[key] = mm.group(1).strip()
            continue
        if cur is None:
            continue
        for t, href in _lines(p):
            if href or re.match(r"^\d", t) or re.match(r"(?i)^mobile\s+home", t):
                cur["entries"].append((t, href))
            elif _CANCEL.search(t) or _TBA.search(t) or re.search(r"(?i)propert", t):
                cur["notes"].append(t)
    if cur:
        yield cur


# ── parse (pure) ───────────────────────────────────────────────────────


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    out.header_seen = ["MUNICIPALITY", "AUCTION DATE", "LOCATION"]
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out
    doc = docs[0]
    bl = list(blocks(doc.text))
    if not bl:
        out.shape_errors.append(
            "no 'MUNICIPALITY:' blocks found on the page; the layout changed (or the page is empty, "
            "which it never is: it also lists TBA auctions)")
        return out
    bad = [b["municipality"] or "?" for b in bl if not b["auction"] or not b["location"]]
    if bad:
        out.shape_errors.append(f"blocks missing AUCTION DATE or LOCATION: {bad[:5]}")
        return out
    links = [h for b in bl for _t, h in b["entries"] if h]
    off = [h for h in links if "cttaxsales.com" not in h]
    if links and len(off) > len(links) * 0.2:
        out.shape_errors.append(f"{len(off)} of {len(links)} property links leave cttaxsales.com")
        return out

    seen = set()
    for bi, b in enumerate(bl):
        sale_date, sale_time, tba = _auction(b["auction"])
        muni_town = _muni_town(b["municipality"])
        block_note = " ".join(b["notes"])
        cancelled = bool(_CANCEL.search(block_note) or _CANCEL.search(b["auction"]))
        placeholders = []
        if not b["entries"]:
            reason = ("the auction has been cancelled: " + block_note[:80]) if cancelled else (
                "no properties listed yet (" + (block_note or "none") + ")")
            placeholders.append(reason)
        for text, href in b["entries"]:
            for prop in split_entry(text, muni_town):
                out.rows_seen += 1
                town, how = towns.resolve(prop["town"])
                L = Listing(
                    source=SPEC.key, snapshot_sha=doc.sha256, row_index=out.rows_seen,
                    county=town, sale_date=sale_date, sale_date_raw=b["auction"],
                    street=prop["street"], unit=prop["unit"], city=town, state="CT",
                    sale_time=sale_time, place_of_sale=b["location"],
                    listing_url=href, sale_type="Tax Deed Sale",
                    raw={"municipality": b["municipality"], "entry": text,
                         "town_as_published": prop["town"], "town_how": how,
                         "county_is_town": True,
                         "alias_city": (prop["town"] if (prop["town"] or "").strip().lower() != (town or "").lower() else ""),
                         "flags": prop["flags"]},
                )
                if how == "unknown" and town:
                    L.warnings.append(f"town {town!r} is not a known Connecticut town or village")
                if prop["flags"]:
                    L.warnings.extend(prop["flags"])
                if cancelled:
                    L.filter_reason = "the auction has been cancelled: " + (block_note or b["auction"])[:80]
                elif tba or sale_date is None:
                    L.filter_reason = "auction date not set yet (TBA)"
                elif not re.match(r"^\d", prop["street"]) or re.search(r"(?i)\bacres?\b", prop["street"]):
                    L.filter_reason = "no street address (acreage or parcel description only)"
                elif re.match(r"^0\b", prop["street"]):
                    L.filter_reason = "vacant land (house number 0)"
                elif not town:
                    L.filter_reason = "no town could be read for this address"
                adapters.emit(out, L, ctx, seen, sha=doc.sha256)
        for reason in placeholders:
            out.rows_seen += 1
            L = Listing(source=SPEC.key, snapshot_sha=doc.sha256, row_index=out.rows_seen,
                        county=muni_town, sale_date=sale_date, sale_date_raw=b["auction"],
                        street="", unit=f"[{b['municipality']}]", city=muni_town, state="CT",
                        place_of_sale=b["location"], sale_type="Tax Deed Sale",
                        raw={"municipality": b["municipality"]})
            L.filter_reason = reason
            adapters.emit(out, L, ctx, seen, sha=doc.sha256)
    return out
