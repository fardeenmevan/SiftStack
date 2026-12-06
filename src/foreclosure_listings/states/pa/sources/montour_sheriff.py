"""Montour County Sheriff -- one PDF, "Montour County Sheriff Sale Listing".

The sheriff page links ``/getmedia/<guid>/Current-Sheriff-Sale-Listing.pdf`` (the link is read each
run). The PDF is a one-page table read by x position:

    x 60   Sale date + time ("25-Mar-26 11:00AM FULTON BANK, NA"), sometimes the date alone and the
           time and plaintiff on the next fragment
    x 272  Defendant            x 399 docket ("8ED-25")     x 448 address     x 644 judgment

Entries run from one date fragment to the next. The address is "295 COLUMBIA HILL RD DANVILLE, PA"
(street and city, no ZIP). On 2026-12-06 the file was last modified 2026-03-31 and every date in it
is past, so nothing ships until the county updates it; the entries still count as seen and are
filtered by the lead window.
"""

import re
from datetime import datetime

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _b_common

SPEC = next(s for s in SOURCES if s.key == "montour_sheriff")
HOST = "https://www.montourcounty.gov"

_DATE_RE = re.compile(r"^(\d{1,2}-[A-Z][a-z]{2}-\d{2})\b")
_DOCKET_RE = re.compile(r"\b(\d{1,3}ED-\d{2})\b")
_TIME_RE = re.compile(r"\b(\d{1,2}:\d{2}\s?[AP]M)\b", re.I)


def fetch(ctx):
    page = transports.get_html(ctx, SPEC.key, SPEC.common_url, seq=0)
    soup = BeautifulSoup(page.text, "html.parser")
    link = next((a["href"] for a in soup.find_all("a", href=True)
                 if "/getmedia/" in a["href"] and "listing" in (a["href"] + a.get_text()).lower()
                 and a["href"].lower().endswith(".pdf")), None)
    if not link:
        raise SourceFetchError("the Montour sheriff page no longer links a Sale Listing PDF")
    pdf = ctx.http.get(SPEC.key, HOST + link if link.startswith("/") else link, kind="pdf", seq=1)
    pdf.request["result_page"] = 1
    return [page, pdf]


def _parse_date(text: str):
    try:
        return datetime.strptime(text, "%d-%b-%y").date()
    except ValueError:
        return None


def _entries(data: bytes):
    pages = _b_common.pdf_pages(data)
    frags = [f for p in pages for f in p]
    title_ok = any("MONTOUR COUNTY SHERIFF SALES" in t.upper() for _x, _y, t in frags)
    header_ok = any(t.upper().startswith("DOCKET") for _x, _y, t in frags)
    anchors = sorted({y for x, y, t in frags if x < 120 and _DATE_RE.match(t)}, reverse=True)
    entries = {a: [] for a in anchors}
    for x, y, t in frags:
        owner = None
        for ay in anchors:
            if ay + 3 >= y:
                owner = ay
        if owner is not None:
            entries[owner].append((x, y, t))
    return title_ok, header_ok, [entries[a] for a in anchors]


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pdf = next((d for d in docs if d.request.get("result_page")), None)
    if pdf is None:
        out.shape_errors.append("no sale-list PDF was fetched")
        return out
    title_ok, header_ok, entries = _entries(pdf.body)
    if not (title_ok and header_ok):
        out.shape_errors.append("the Montour PDF no longer has its 'MONTOUR COUNTY SHERIFF SALES' "
                                "title and DOCKET column header")
        return out
    out.header_seen = ["sale date time", "plaintiff", "defendant", "docket", "address", "judgment"]
    rows = []
    for i, frs in enumerate(entries):
        frs.sort(key=lambda f: (-f[1], f[0]))
        first = next(t for x, y, t in frs if x < 120 and _DATE_RE.match(t))
        date_text = _DATE_RE.match(first).group(1)
        text = " ".join(t for _x, _y, t in frs)
        tm = _TIME_RE.search(text)
        right = " ".join(t for x, y, t in frs if x >= 395)
        docket = _DOCKET_RE.search(right)
        addr = _DOCKET_RE.sub(" ", right)
        judg = re.search(r"\$[\d,]+(?:\.\d\d)?", addr)
        addr = re.sub(r"\$[\d,]+(?:\.\d\d)?", " ", addr)
        rows.append({"sale date": date_text, "time": tm.group(1) if tm else "",
                     "docket": docket.group(1) if docket else "",
                     "address": normalize.clean_text(addr), "judgment": judg.group(0) if judg else "",
                     "text": text[:120], "_i": i})
    out.rows_seen = len(rows)
    out.declared_total = len(rows)
    if rows:
        out.shape_errors.extend(shape.check_values(
            [{"address": r["address"]} for r in rows], {"address": shape.looks_like_street}))
        if out.shape_errors:
            return out
    seen = set()
    for r in rows:
        raw = {k: v for k, v in r.items() if not k.startswith("_")}
        sale_date = _parse_date(r["sale date"])
        if sale_date is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"sale date {r['sale date']!r}",
                            sha=pdf.sha256, index=r["_i"], raw=raw)
            continue
        street, city, zipcode, flag = _b_common.split_street_city(r["address"])
        street, unit = normalize.extract_unit(street)
        if not street or not shape.looks_like_street(street):
            adapters.reject(out, "NO_STREET", f"no street in {r['address']!r}",
                            sha=pdf.sha256, index=r["_i"], raw=raw)
            continue
        li = Listing(
            source=SPEC.key, snapshot_sha=pdf.sha256, row_index=r["_i"], county="Montour",
            sale_date=sale_date, sale_date_raw=r["sale date"], street=street, unit=unit,
            city=city, state="PA", zip=zipcode, case_number=r["docket"], sale_time=r["time"],
            raw=raw, warnings=[flag] if flag else [])
        adapters.emit(out, li, ctx, seen, sha=pdf.sha256)
    return out
