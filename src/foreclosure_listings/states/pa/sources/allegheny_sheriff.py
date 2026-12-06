"""Allegheny County Sheriff (Pittsburgh) -- the monthly CountySuite sale-list PDF.

The page's static HTML has no rows; its 'Sale Listings' link is one PDF printed from CountySuite
Sheriff (Teleosoft): 92 pages, one card per CASE, one TRACT per property. In reading order a card is

    Sale / Case Number header, then values: status, tract count, cost+tax bid, sale no., case no.,
    sale type, X marks, labels (Plaintiff(s) ... Parcel/Tax ID:), the parties, and then for each tract
    municipality / parcel / street line(s) / "CITY, PA ZIP", then "Comments: ...".

Anchors that make the parse robust: the case number (``GD-14-020860``), the parcel (``556-G-276``), the
"CITY, PA ZIP" line that ends every tract, and the declared tract count, which must equal the parcels
found or the whole card is rejected rather than half-read. Each tract is one row.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.il import _pdf
from foreclosure_listings.states.pa import SOURCES, _pdf_lines
from foreclosure_listings.states.pa.counties import canonical

SPEC = next(s for s in SOURCES if s.key == "allegheny_sheriff")
URL = SPEC.common_url

_NOISE = re.compile(r"^(Page \d+ of \d+|\(c\) CountySuite.*|Printed:.*)$")
_DATE_OF_SALE = re.compile(r"^Date of Sale:\s*(.+)$")
_CASE = re.compile(r"^[A-Z]{2,3}-\d{2}-\d{4,}$")
_PARCEL = re.compile(r"^\d+-[A-Za-z]{1,2}-[\dA-Za-z-]+$")
_CITY_ZIP = re.compile(r"^(.+?),\s*PA\s+(\d{5})(?:-\d{4})?$", re.I)
_BID = re.compile(r"^\$[\d,]+(?:\.\d\d)?$")
_STATUS = re.compile(r"^(Active|Postponed.*|Stayed.*|STAYED.*|Cancel+ed.*|Sold.*|Continued.*|Withdrawn.*|Money Made)$", re.I)
# The site's firewall closes the connection on the transport's default Chrome/120 User-Agent
# (same behaviour as DeKalb IL); a Chrome/130 string is served.
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"}
_LAND = re.compile(r"\b(vacant|lot|lots|land)\b", re.I)

_DEAD_PREFIXES = ("postponed", "stayed", "cancel", "sold", "continued", "withdrawn", "money made")


def fetch(ctx):
    page = ctx.http.get(SPEC.key, URL, seq=0, headers=HEADERS)
    soup = BeautifulSoup(page.text, "html.parser")
    href = ""
    for a in soup.find_all("a", href=True):
        if "sale list" in a.get_text(" ", strip=True).lower() and ".pdf" in a["href"].lower():
            href = a["href"]
            break
    if not href:
        raise SourceFetchError("the Allegheny page has no 'Sale Listings' PDF link")
    return [page, _pdf_lines.get_pdf(ctx, SPEC.key, _pdf_lines.link(URL, href), 1, headers=HEADERS)]


def _cards(text: str):
    """``[(date_of_sale_text, [lines])]``, one per card, page furniture removed."""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    cards, cur, dos = [], None, ""
    i = 0
    while i < len(lines):
        l = lines[i]
        m = _DATE_OF_SALE.match(l)
        if m:
            dos = m.group(1)
        elif _NOISE.match(l):
            pass
        elif l == "Sale" and i + 1 < len(lines) and lines[i + 1] == "Case Number":
            cur = (dos, [])
            cards.append(cur)
            i += 1                       # skip the "Case Number" header too
        elif cur is not None:
            cur[1].append(l)
        i += 1
    return cards


def _tract_street(lines):
    """``(street, remark)`` from the street lines of one tract.

    A stray attorney or firm line can sit between the parcel and the street, so the street starts at
    the first line with a house number (else at the first line). Later lines are kept only when the
    street is still mid-remark (" - 25TH" + "WARD", " - VACANT" + "LAND"); a trailing "P.C." is not.
    " - ..." suffixes are split off as the remark.
    """
    start = next((i for i, l in enumerate(lines) if re.match(r"^\d", l)), 0)
    parts = lines[start:start + 1]
    for l in lines[start + 1:]:
        if " - " in parts[0] or parts[-1].rstrip().endswith("-"):
            parts.append(l)
    joined = " ".join(parts)
    head, _, rest = joined.partition(" - ")
    return head.strip(), rest.strip()


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out.shape_errors.append("no PDF was fetched")
        return out

    cards = _cards(_pdf.text(doc.body))
    if not cards:
        out.shape_errors.append("no sale cards were found in the Allegheny PDF (layout changed?)")
        return out
    out.header_seen = ["sale", "case number", "sale type", "status", "tracts", "cost & tax bid"]

    seen = set()
    index = 0
    for dos_text, lines in cards:
        sale_date = normalize.parse_date(re.sub(r"^[A-Za-z]+,\s*", "", dos_text))
        case = next((l for l in lines[:25] if _CASE.match(l)), "")
        sale_type = next((l for l in lines[:25] if l.startswith("Real Estate Sale")), "")
        status = next((l for l in lines[:16] if _STATUS.match(l)), "")
        declared = next((int(l) for l in lines[:18] if re.fullmatch(r"\d{1,2}", l)), None)
        bid = next((l for l in lines[:18] if _BID.match(l)), "")

        try:
            p = lines.index("Parcel/Tax ID:")
        except ValueError:
            out.rows_seen += 1
            adapters.reject(out, "SHAPE_MISMATCH", f"card {case or '?'} lacks the Parcel/Tax ID marker",
                            sha=doc.sha256, index=index, raw={"lines": lines[:30]})
            index += 1
            continue

        # The last card on a page can end without a "Comments:" line.
        c = next((k for k, l in enumerate(lines) if l.startswith("Comments:")), len(lines))
        seg = lines[p + 1:c]
        parcels = [k for k, l in enumerate(seg) if _PARCEL.match(l)]
        if not (case and sale_date and status and declared is not None) or len(parcels) != declared:
            out.rows_seen += 1
            adapters.reject(
                out, "SHAPE_MISMATCH",
                f"card {case or '?'}: case={case!r} date={sale_date} status={status!r} "
                f"declared tracts={declared} parcels found={len(parcels)}",
                sha=doc.sha256, index=index, raw={"lines": lines[:40]})
            index += 1
            continue

        low = status.lower()
        reason = ""
        if low != "active":
            if not low.startswith(_DEAD_PREFIXES):
                out.rows_seen += 1
                adapters.reject(out, "SHAPE_MISMATCH", f"card {case}: unrecognised status {status!r}",
                                sha=doc.sha256, index=index, raw={"lines": lines[:30]})
                index += 1
                continue
            reason = f"the sheriff lists this sale as {status}"

        for n, k in enumerate(parcels):
            end = next((j for j in range(k + 1, len(seg)) if _CITY_ZIP.match(seg[j])), None)
            index += 1
            out.rows_seen += 1
            if end is None or k == 0:
                adapters.reject(out, "SHAPE_MISMATCH", f"case {case} tract {n + 1}: no 'CITY, PA ZIP' line",
                                sha=doc.sha256, index=index, raw={"case": case, "seg": seg})
                continue
            street, remark = _tract_street(seg[k + 1:end])
            city, zipcode = _CITY_ZIP.match(seg[end]).group(1).strip(), _CITY_ZIP.match(seg[end]).group(2)
            municipality, parcel = seg[k - 1], seg[k]
            row_reason = reason
            if not row_reason:
                if _LAND.search(street) or _LAND.search(remark):
                    row_reason = "vacant land tract (no dwelling to market)"
                elif not re.match(r"^\d", street):
                    row_reason = "no house number in the tract address"
            street, unit = normalize.extract_unit(street)
            if not street:
                adapters.reject(out, "NO_STREET", f"case {case} tract {n + 1}", sha=doc.sha256, index=index,
                                raw={"case": case})
                continue
            warnings = []
            if "tax lien" in sale_type.lower() and not row_reason:
                # Fardeen 2026-12-06: not a mortgage foreclosure, so not shipped in the foreclosure file.
                row_reason = "tax-lien sale (sci fa sur tax lien), not a mortgage foreclosure"
            listing = Listing(
                source=SPEC.key, snapshot_sha=doc.sha256, row_index=index, county=canonical("Allegheny"),
                sale_date=sale_date, sale_date_raw=dos_text, street=street, unit=unit, city=city,
                state="PA", zip=zipcode, case_number=case, opening_bid=normalize.parse_money(bid),
                sale_time="", listing_url="",
                raw={"case": case, "status": status, "sale_type": sale_type, "municipality": municipality,
                     "parcel_id": parcel, "tract": f"{n + 1} of {declared}", "remark": remark},
                warnings=warnings, filter_reason=row_reason,
            )
            if row_reason and not re.match(r"^\d", street):
                # Street-less tracts (vacant land) share a street name, so the within-source duplicate
                # check would read them as one property; they are decisions, not duplicates.
                out.filtered.append(listing)
                continue
            adapters.emit(out, listing, ctx, seen, sha=doc.sha256)

    out.declared_total = out.rows_seen
    return out
