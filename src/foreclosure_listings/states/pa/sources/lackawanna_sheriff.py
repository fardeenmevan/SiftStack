"""Lackawanna County Sheriff (Scranton) -- one free-text PDF per sale.

The page links "Sheriff Sale - Nov. 6, 2026" style PDFs (and, for some sales, a .docx, which is
skipped). A sale list is posted about three weeks before each sale (Feb, Mar, Jun, Jul, Oct, Nov), so
between sales the newest posted list is already in the past. The adapter always reads the newest list
(a past list still proves the layout parses; it is then filtered by the date window) plus every list
dated on or after the run date.

Each list is "SALE 1", "SALE 2", ... blocks written by whichever law firm filed the writ, so there is
no fixed layout. The address is found by a ladder:

  1. text after "being:", "being <number>", "known as", "street address of:", "Real Estate:"
     up to "PA <zip>" (the common case, 10 of 16 entries on 2026-12-06),
  2. the same without a ZIP ("1501 Forest Acres Drive, Clarks Summit, PA."),
  3. a street with no city at all ("being: 2131 Moosic Lake Road. 75 ft X 225 ft"), where the city is
     taken from the municipality the entry names ("situate in Jefferson Township"), marked as such.

An entry none of these reads is rejected, never guessed.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _pdf_lines
from foreclosure_listings.states.pa.counties import canonical

SPEC = next(s for s in SOURCES if s.key == "lackawanna_sheriff")
URL = SPEC.common_url

_LINK = re.compile(r"^Sheriff Sale\s*[-–]\s*(.+)$", re.I)
_LINK_DATE = re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})[.,]?\s+(\d{4})")
_SALE_HEAD = re.compile(r"^SALE\s+(\d+)\s*$", re.I)
_SALE_ON = re.compile(r"\bON\s+[A-Z]+,\s*([A-Z]+\s+\d{1,2},\s*\d{4})", re.I)
_MARKER = re.compile(
    r"(?:street address of:?|commonly known as:?|known as:?|being:|being(?=\s+\d)|Real Estate:|premises:)\s*", re.I)
_WITH_ZIP = re.compile(r"^(.+?),?\s*(?:PA|Pa|Pennsylvania)\.?,?\s*(\d{5})(?:-\d{4})?")
_NO_ZIP = re.compile(r"^(\d[^;]*?,\s*[A-Za-z .'-]+?),?\s*(?:PA|Pa)\b\.?")
_STREET_ONLY = re.compile(r"^(\d[\w .'/-]*?)\.\s")
_MUNI = re.compile(r"situate[d]?\s+(?:in|lying in)\s+(?:the\s+)?(.+?),\s*(?:County of\s+)?Lackawanna", re.I)
_MUNI_LABEL = re.compile(r"Municipality:\s*(.+?)\s+Lackawanna", re.I)
_PARCEL = re.compile(
    r"(?:Tax ID#|Property ID#|Parcel#|Assessed Map#|Assessment Map/Parcel/Plate#|Assessment Map|"
    r"Assessment Map#)\s*:?\s*([\d][\d.\- ]*[\d])", re.I)
# Case numbers as the firms write them: 664-Civil-2026, 2026-CV-00210, 26-CV-196, 26 CV 3159, 2026-01798.
_WRIT = re.compile(
    r"(?<![\w-])(\d{1,5}-Civil-\d{4}|\d{4}-CV-\d+|\d{2}-CV-\d+|\d{2} CV \d+|\d{4}-\d{3,6}|\d{2}-\d{3,5})(?![\w-])")
_DEAD = re.compile(r"\b(cancel+ed|withdrawn|stayed|postponed|continued)\b", re.I)
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _link_date(text: str):
    m = _LINK_DATE.search(text)
    if not m or m.group(1)[:3].lower() not in _MONTHS:
        return None
    import datetime
    try:
        return datetime.date(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    except ValueError:
        return None


def fetch(ctx):
    page = ctx.http.get(SPEC.key, URL, seq=0)
    soup = BeautifulSoup(page.text, "html.parser")
    lists = {}
    for a in soup.find_all("a", href=True):
        m = _LINK.match(a.get_text(" ", strip=True))
        if m and ".pdf" in a["href"].lower():
            d = _link_date(m.group(1))
            if d:
                lists.setdefault(d, _pdf_lines.link(_pdf_lines.base_of(soup, URL), a["href"]))
    if not lists:
        raise SourceFetchError("the Lackawanna page links no 'Sheriff Sale - <date>' PDF")
    newest = max(lists)
    wanted = sorted(d for d in lists if d >= ctx.window_start or d == newest)
    page.request["result_page"] = 0
    return [page] + [_pdf_lines.get_pdf(ctx, SPEC.key, lists[d], i) for i, d in enumerate(wanted, start=1)]


def _sales(lines):
    blocks, cur = [], None
    for l in lines:
        m = _SALE_HEAD.match(l)
        if m:
            cur = [int(m.group(1)), []]
            blocks.append(cur)
        elif cur is not None and l != "\f":
            cur[1].append(l)
    return [(n, " ".join(" ".join(ls).split())) for n, ls in blocks]


def _municipality_city(text: str) -> str:
    m = _MUNI_LABEL.search(text)
    if m:
        c = re.sub(r"^.*\bCity of\s+", "", m.group(1)).strip()
        return c
    m = _MUNI.search(text)
    if m:
        c = re.sub(r"^(?:City|Borough|Township) of\s+", "", m.group(1).strip(), flags=re.I)
        return c
    return ""


def _address(text: str):
    """``(street, city, zip, how)`` or ``None``."""
    muni = _municipality_city(text)
    for mk in _MARKER.finditer(text):
        tail = text[mk.end():mk.end() + 170]
        if not re.match(r"\d", tail):
            continue
        m = _WITH_ZIP.match(tail)
        if m:
            seg, zipcode, how = m.group(1), m.group(2), "zip"
        else:
            m = _NO_ZIP.match(tail)
            if m:
                seg, zipcode, how = m.group(1), "", "no zip"
            else:
                m = _STREET_ONLY.match(tail)
                if not m:
                    continue
                seg, zipcode, how = m.group(1), "", "street only"
        seg = seg.strip(" ,")
        if "," in seg:
            parts = [p.strip() for p in seg.split(",")]
            street, city = ", ".join(parts[:-1]), parts[-1]
        elif re.search(r"\.\s+\S", seg):
            street, city = seg.rsplit(". ", 1)
        elif muni and seg.lower().endswith(muni.lower()):
            street, city = seg[:-len(muni)], muni
        else:
            street, city, how = seg, muni, how + ", city from the municipality"
        if how == "street only" and not city:
            continue
        return street.strip(" ,."), city.strip(" ,."), zipcode, how
    return None


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pdfs = [d for d in docs if d.request.get("result_page") == 1]
    if not pdfs:
        out.shape_errors.append("no sale-list PDF was fetched")
        return out
    out.header_seen = ["SALE n", "By virtue of a Writ of Execution", "address", "Assessed value", "Attorney",
                       "Sheriff to collect"]
    seen = set()
    index = 0
    for doc in pdfs:
        lines = _pdf_lines.lines(doc.body)
        head = " ".join(lines[:30])
        m = _SALE_ON.search(head)
        sale_date = normalize.parse_date(m.group(1)) if m else None
        sales = _sales(lines)
        nums = [n for n, _t in sales]
        if sale_date is None or not sales or nums != list(range(1, len(nums) + 1)):
            out.shape_errors.append(
                f"{doc.url}: sale date {sale_date}, SALE numbers {nums[:6]} are not an unbroken run "
                f"(layout changed or a sale was missed)")
            return out
        for n, text in sales:
            out.rows_seen += 1
            index += 1
            writ = _WRIT.search(text[:260])
            found = _address(text)
            if not found:
                adapters.reject(out, "NO_STREET", f"sale {n}: no address pattern matched", sha=doc.sha256,
                                index=index, raw={"sale": n, "text": text[:300]})
                continue
            street, city, zipcode, how = found
            street, unit = normalize.extract_unit(street)
            if not street:
                adapters.reject(out, "NO_STREET", f"sale {n}: empty street", sha=doc.sha256, index=index,
                                raw={"sale": n, "text": text[:300]})
                continue
            dead = _DEAD.search(text)
            parcel = _PARCEL.search(text)
            warnings = [f"address read by the '{how}' pattern"] if how != "zip" else []
            listing = Listing(
                source=SPEC.key, snapshot_sha=doc.sha256, row_index=index, county=canonical("Lackawanna"),
                sale_date=sale_date, sale_date_raw=sale_date.isoformat(), street=street, unit=unit,
                city=city, state="PA", zip=zipcode, case_number=writ.group(1) if writ else "",
                listing_url="", raw={"sale": str(n), "parcel_id": parcel.group(1).strip() if parcel else "",
                                     "text": text[:300]},
                warnings=warnings,
                filter_reason=(f"the list text says '{dead.group(1)}'" if dead else ""),
            )
            adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    out.declared_total = out.rows_seen
    return out
