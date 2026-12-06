"""Mifflin County Sheriff -- the listing page plus one notice PDF per case.

The page lists one row per case: a link ("Beck et al 274-2026", to ``/getmedia/<guid>/<name>``) and
"Date: Wednesday, January 20, 2027" or "Date: Postponed Until Wednesday, February 17, 2027". The
notice PDF carries the street, city, ZIP and parcel:

    No. 274-2026
    PROPERTY ADDRESS: 2426 Snook Road, McClure, PA 17841
    UPI / TAX PARCEL NUMBER: 15 ,12-0108A-,000

but its own sale date is not trusted (a notice for a postponed sale still printed the old June 2026
date), so the date comes from the page. A postponed sale ships with the date it was postponed to.

**TLS.** www.mifflincountypa.gov sends only its leaf certificate (the GoDaddy intermediate is
omitted), which OpenSSL cannot chain although browsers and Windows can. The intermediate is
downloaded from GoDaddy's own repository (the URL inside the leaf certificate), pinned by SHA-256
and added as a trusted CA for this host only; verification stays on.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.il import _pdf
from foreclosure_listings.states.pa import SOURCES, _b_common

SPEC = next(s for s in SOURCES if s.key == "mifflin_sheriff")
HOST = "https://www.mifflincountypa.gov"
AIA_URL = "http://certificates.godaddy.com/repository/gd_tls_issuing_dv-r1v1.crt"
AIA_SHA256 = "7a43bc7747d0633fbd90ff900c9242417c027dbdca05af72da9a70e3518dbe2e"

_ADDR_RE = re.compile(r"PROPERTY ADDRESS:\s*(.+?)\s*(?:UPI|TAX PARCEL|Seized)", re.S | re.I)
_PARCEL_RE = re.compile(r"(?:UPI\s*/\s*)?TAX PARCEL NUMBER:\s*(.+?)\s*(?:Seized|$)", re.S | re.I)
_CASE_RE = re.compile(r"\b(\d{1,5}-\d{4})\s*$")


def _rows(html: str):
    """``(listing widget present, [dict])`` read from the page."""
    soup = BeautifulSoup(html, "html.parser")
    widget = soup.find(class_="listing-widget-wrapper")
    rows = []
    for row in (widget.find_all(class_="data-row") if widget else []):
        a = row.find("a", href=True)
        if a is None:
            continue
        for sr in a.find_all(class_="sr-only"):
            sr.decompose()
        title = normalize.clean_text(a.get_text(" ", strip=True))
        rest = normalize.clean_text(row.get_text(" ", strip=True).replace(title, "", 1))
        cm = _CASE_RE.search(title)
        rows.append({"title": title, "case": cm.group(1) if cm else "", "href": a["href"],
                     "date text": rest})
    return widget is not None, rows


def fetch(ctx):
    _b_common.mount_pinned_intermediate(ctx.http.session, HOST + "/", AIA_URL, AIA_SHA256)
    page = ctx.http.get(SPEC.key, SPEC.common_url, seq=0)
    page.request["result_page"] = 1
    present, rows = _rows(page.text)
    if not present:
        raise SourceFetchError("the Mifflin listing widget is gone from the sheriff page")
    docs = [page]
    for n, r in enumerate(rows, start=1):
        href = r["href"]
        pdf = ctx.http.get(SPEC.key, HOST + href if href.startswith("/") else href, kind="pdf", seq=n)
        pdf.request.update({"role": "notice", "case": r["case"], "href": href})
        docs.append(pdf)
    return docs


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    page = next((d for d in docs if d.request.get("result_page")), None)
    if page is None:
        out.shape_errors.append("no listing page was fetched")
        return out
    present, rows = _rows(page.text)
    if not present:
        out.shape_errors.append("the Mifflin listing widget is gone from the sheriff page")
        return out
    out.header_seen = ["case", "date", "notice pdf"]
    by_href = {d.request.get("href"): d for d in docs if d.request.get("role") == "notice"}
    out.rows_seen = len(rows)
    out.declared_total = len(rows)
    seen = set()
    for i, r in enumerate(rows):
        raw = dict(r)
        pdf = by_href.get(r["href"])
        if pdf is None:
            adapters.reject(out, "SHAPE_MISMATCH", f"{r['title']}: notice PDF was not fetched",
                            sha=page.sha256, index=i, raw=raw)
            continue
        text = _pdf.text(pdf.body)
        am = _ADDR_RE.search(text)
        if not am:
            adapters.reject(out, "NO_STREET", f"{r['title']}: no PROPERTY ADDRESS line in the notice",
                            sha=pdf.sha256, index=i, raw=raw)
            continue
        sale_date = _b_common.parse_long_date(r["date text"])
        if sale_date is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"{r['title']}: date text {r['date text']!r}",
                            sha=page.sha256, index=i, raw=raw)
            continue
        street, city, zipcode, flag = _b_common.split_street_city(normalize.clean_text(am.group(1)))
        street, unit = normalize.extract_unit(street)
        if not street:
            adapters.reject(out, "NO_STREET", f"no street in {am.group(1)!r}",
                            sha=pdf.sha256, index=i, raw=raw)
            continue
        pm = _PARCEL_RE.search(text)
        li = Listing(
            source=SPEC.key, snapshot_sha=pdf.sha256, row_index=i, county="Mifflin",
            sale_date=sale_date, sale_date_raw=r["date text"], street=street, unit=unit, city=city,
            state="PA", zip=zipcode, case_number=r["case"], raw=raw,
            warnings=[flag] if flag else [])
        if pm:
            li.raw["parcel_id"] = normalize.clean_text(pm.group(1))
        if re.search(r"postponed", r["date text"], re.I):
            li.warnings.append("postponed; ships with the new date")
        adapters.emit(out, li, ctx, seen, sha=pdf.sha256)
    return out
