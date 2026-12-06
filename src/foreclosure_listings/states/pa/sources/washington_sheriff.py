"""Washington County Sheriff -- the monthly "Handbills" PDF.

``washingtoncopa.gov/sheriff/sale`` (Cloudflare-fronted but served to a plain client; robots.txt
allows ``*``) holds a table of months, newest first, each linking Handbills / Cost Sheets / Results
PDFs on cms.washingtoncopa.gov. The newest month's Handbills PDF is read. It is one writ per block:

    WRIT OF EXECUTION - MORTGAGE FORECLOSURE 2025-914 filed in COMMON PLEAS ... This public sale
    will be held at 10:00 A.M. on DEC 4, 2026:
    <plaintiff> vs <defendants>
    JUDGEMENT: $90,180.31
    LOCATION: Commonwealth of Pennsylvania, Washington County, California Borough;
    ADDRESS: 42 PENNSYLVANIA AVENUE, CALIFORNIA, PA 15419
    TAX #: 080-020-00-06-0007-00
    ATTORNEY: EXAMPLE LAW PC, (215) 555-0100
    CONTINUED -  FEB 5, 2027        (or a bare "FEB 5, 2027", or STAYED / CANCELLED)

A date after the attorney is the new sale date. Sales are held online on
washington.pa.realforeclose.com, so the same property may also come from that source; the merge
step handles it.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.il import _pdf
from foreclosure_listings.states.pa import SOURCES, _b_common

SPEC = next(s for s in SOURCES if s.key == "washington_sheriff")

_MONTH_RE = re.compile(r"^(January|February|March|April|May|June|July|August|September|October|"
                       r"November|December)\b", re.I)
_CASE_RE = re.compile(r"WRIT OF EXECUTION\s*-\s*([A-Z ,&/]+?)\s+(\d{4}-\d+)\s+filed", re.I)
_SALE_RE = re.compile(r"public sale will be held at\s+([0-9:. APM]+?)\s+on\s+([A-Z]{3,9}\.? \d{1,2},? \d{4})", re.I)


def fetch(ctx):
    page = transports.get_html(ctx, SPEC.key, SPEC.common_url, seq=0)
    soup = BeautifulSoup(page.text, "html.parser")
    link = None
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if cells and _MONTH_RE.match(cells[0].get_text(" ", strip=True)):
            for a in tr.find_all("a", href=True):
                if "handbill" in (a["href"] + a.get_text()).lower():
                    link = a["href"]
            break
    if not link:
        raise SourceFetchError("the Washington sheriff page no longer has a month row with a Handbills PDF")
    pdf = ctx.http.get(SPEC.key, link, kind="pdf", seq=1)
    pdf.request["result_page"] = 1
    return [page, pdf]


def _blocks(text: str):
    return re.split(r"(?=WRIT OF EXECUTION)", text)[1:]


def _field(block, label, stop):
    m = re.search(label + r"\s*(.*?)\s*(?=" + stop + r")", block, re.S)
    return normalize.clean_text(m.group(1)) if m else ""


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pdf = next((d for d in docs if d.request.get("result_page")), None)
    if pdf is None:
        out.shape_errors.append("no handbills PDF was fetched")
        return out
    text = _pdf.text(pdf.body)
    blocks = _blocks(text)
    if not blocks:
        out.shape_errors.append("the Washington handbills PDF has no 'WRIT OF EXECUTION' blocks")
        return out
    out.header_seen = ["writ", "sale date", "judgement", "location", "address", "tax #", "attorney"]
    rows = []
    for i, b in enumerate(blocks):
        cm, sm = _CASE_RE.search(b), _SALE_RE.search(b)
        addr = _field(b, "ADDRESS:", r"TAX #:|IMPROVEMENTS:|ATTORNEY:")
        tail_m = re.search(r"ATTORNEY:(.*?)(?:A schedule of distribution|$)", b, re.S)
        tail = normalize.clean_text(tail_m.group(1)) if tail_m else ""
        rows.append({
            "case": cm.group(2) if cm else "", "writ": cm.group(1).strip() if cm else "",
            "sale date": sm.group(2) if sm else "", "time": sm.group(1) if sm else "",
            "judgement": _field(b, "JUDGEMENT:", "LOCATION:|ADDRESS:"),
            "location": _field(b, "LOCATION:", "ADDRESS:"), "address": addr,
            "tax": _field(b, r"TAX #:", "IMPROVEMENTS:|ATTORNEY:"), "attorney_tail": tail,
            "parties": _field(b, r"on\s+[A-Z]{3,9}\.? \d{1,2},? \d{4}:", "JUDGEMENT:")[:100],
            "_i": i,
        })
    out.rows_seen = len(rows)
    out.declared_total = len(rows)
    out.shape_errors.extend(shape.check_values(
        [{"sale date": r["sale date"], "address": r["address"], "case": r["case"]} for r in rows],
        {"sale date": lambda v: _b_common.parse_long_date(v) is not None,
         "address": shape.looks_like_street, "case": lambda v: bool(re.match(r"^\d{4}-\d+$", v))}))
    if out.shape_errors:
        return out
    seen, unknown = set(), set()
    for r in rows:
        raw = {k: v for k, v in r.items() if not k.startswith("_")}
        sale_date = _b_common.parse_long_date(r["sale date"])
        if sale_date is None or not r["address"]:
            adapters.reject(out, "NO_SALE_DATE" if sale_date is None else "NO_STREET",
                            f"case {r['case']}: date {r['sale date']!r}, address {r['address']!r}",
                            sha=pdf.sha256, index=r["_i"], raw=raw)
            continue
        street, city, zipcode, flag = _b_common.split_street_city(r["address"])
        street, unit = normalize.extract_unit(street)
        if not street or not shape.looks_like_street(street):
            adapters.reject(out, "NO_STREET", f"no street in {r['address']!r}",
                            sha=pdf.sha256, index=r["_i"], raw=raw)
            continue
        li = Listing(
            source=SPEC.key, snapshot_sha=pdf.sha256, row_index=r["_i"], county="Washington",
            sale_date=sale_date, sale_date_raw=r["sale date"], street=street, unit=unit, city=city,
            state="PA", zip=zipcode, case_number=r["case"], sale_time=r["time"],
            raw=raw, warnings=[flag] if flag else [])
        li.raw["parcel_id"] = r["tax"]
        tail = r["attorney_tail"]
        new = _b_common.parse_long_date(tail)
        if new:
            li.sale_date, li.sale_date_raw = new, tail
            li.warnings.append(f"continued from {r['sale date']}")
        else:
            pm = re.search(r"\(\d{3}\)\s*\d{3}-\d{4}", tail)
            status = tail[pm.end():].strip(" -") if pm else ""
            if status and _b_common.is_dead_status(status):
                li.filter_reason = f"the sheriff lists this sale as {status.lower()}"
            elif status:
                unknown.add(status)
                li.filter_reason = f"status {status!r} is not recognised as an active sale"
        adapters.emit(out, li, ctx, seen, sha=pdf.sha256)
    if unknown:
        out.notes.append("unrecognised status(es), filtered: " + ", ".join(sorted(unknown)))
    return out
