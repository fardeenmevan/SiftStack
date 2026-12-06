"""Mercer County Sheriff (Mercer, PA) -- the "Download Current Listing" PDF.

One PDF, one block per writ:

    Writ of Execution Number 2024-1891
    Status SALE
    Property known as 656 CONNEAUT LAKE ROAD, GREENVILLE PA 16125
    Judgment $104,429.39
    Defendant(s) ... / Attorney for the Plaintiff ... / Plaintiff ...

The PDF names no sale date. The page's own "SHERIFF SALE SCHEDULE" table lists the upcoming sale
dates, and the PDF carries "updated <weekday>, <Month d, yyyy>"; the sale date is the first schedule
date on or after the update date. If the schedule or the update stamp cannot be read, every entry is
rejected (no date, no listing) rather than a date being invented.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _pdf_lines
from foreclosure_listings.states.pa.counties import canonical

SPEC = next(s for s in SOURCES if s.key == "mercer_sheriff")
URL = SPEC.common_url

_WRIT = re.compile(r"^Writ of Execution Number\s+(.+)$", re.I)
_UPDATED = re.compile(r"^updated\s+[A-Za-z]+,\s+([A-Za-z]+ \d{1,2}, \d{4})", re.I)
_ADDRESS = re.compile(r"^(.+?),\s*([A-Za-z .'-]+?)\s+PA\s+(\d{5})(?:-\d{4})?$")
_FIELDS = (("Status ", "status"), ("Property known as ", "property"), ("Judgment ", "judgment"),
           ("Defendant(s) ", "defendants"), ("Attorney for the Plaintiff ", "attorney"),
           ("Plaintiff ", "plaintiff"))


def fetch(ctx):
    page = ctx.http.get(SPEC.key, URL, seq=0)
    page.request["result_page"] = 0
    soup = BeautifulSoup(page.text, "html.parser")
    href = ""
    for a in soup.find_all("a", href=True):
        if "current listing" in a.get_text(" ", strip=True).lower() and ".pdf" in a["href"].lower():
            href = a["href"]
            break
    if not href:
        raise SourceFetchError("the Mercer page has no 'Download Current Listing' PDF link")
    return [page, _pdf_lines.get_pdf(ctx, SPEC.key, _pdf_lines.link(URL, href), 1)]


def _schedule(html: str) -> list:
    """Sale dates from the page's schedule table (first column, mm/dd/yyyy), sorted."""
    soup = BeautifulSoup(html, "html.parser")
    found = []
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if cells and re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", cells[0].get_text(strip=True)):
            d = normalize.parse_date(cells[0].get_text(strip=True))
            if d:
                found.append(d)
    return sorted(found)


def _blocks(lines):
    cur, blocks = None, []
    for l in lines:
        m = _WRIT.match(l)
        if m:
            cur = {"writ": m.group(1).strip()}
            blocks.append(cur)
            continue
        if cur is None or l.startswith("-----") or l == "\f" or _UPDATED.match(l):
            continue
        for prefix, key in _FIELDS:
            if l.startswith(prefix):
                cur[key] = l[len(prefix):].strip()
                break
    return blocks


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pdf = next((d for d in docs if d.request.get("result_page") == 1), None)
    page = next((d for d in docs if d.kind == "html"), None)
    if pdf is None:
        out.shape_errors.append("no listing PDF was fetched")
        return out
    lines = _pdf_lines.lines(pdf.body)
    out.header_seen = ["writ of execution number", "status", "property known as", "judgment",
                       "defendant(s)", "attorney for the plaintiff", "plaintiff"]
    blocks = _blocks(lines)
    if not blocks:
        out.shape_errors.append("no 'Writ of Execution Number' blocks were found (layout changed?)")
        return out

    updated = next((normalize.parse_date(m.group(1)) for l in lines if (m := _UPDATED.match(l))), None)
    schedule = _schedule(page.text) if page else []
    sale_date = next((d for d in schedule if updated and d >= updated), None)
    no_date = None if sale_date else (
        f"the sale date could not be derived (updated stamp {updated}, schedule {schedule[:3]})")

    seen = set()
    for i, b in enumerate(blocks, start=1):
        out.rows_seen += 1
        if no_date:
            adapters.reject(out, "NO_SALE_DATE", no_date, sha=pdf.sha256, index=i, raw=b)
            continue
        prop = b.get("property", "")
        m = _ADDRESS.match(prop)
        if not m or "status" not in b:
            adapters.reject(out, "SHAPE_MISMATCH", f"writ {b['writ']}: status/address not readable: {prop!r}",
                            sha=pdf.sha256, index=i, raw=b)
            continue
        street, unit = normalize.extract_unit(m.group(1).strip())
        if not street:
            adapters.reject(out, "NO_STREET", f"writ {b['writ']}", sha=pdf.sha256, index=i, raw=b)
            continue
        status = b["status"].strip()
        reason = "" if status.upper() == "SALE" else f"the sheriff lists this sale as {status}"
        listing = Listing(
            source=SPEC.key, snapshot_sha=pdf.sha256, row_index=i, county=canonical("Mercer"),
            sale_date=sale_date, sale_date_raw=sale_date.isoformat(), street=street, unit=unit,
            city=m.group(2).strip(), state="PA", zip=m.group(3), case_number=b["writ"],
            opening_bid=normalize.parse_money(b.get("judgment", "")), listing_url="",
            raw={**b, "sale_date_basis": f"schedule date on or after the PDF's update date {updated}"},
            filter_reason=reason,
        )
        adapters.emit(out, listing, ctx, seen, sha=pdf.sha256)
    out.declared_total = out.rows_seen
    return out
