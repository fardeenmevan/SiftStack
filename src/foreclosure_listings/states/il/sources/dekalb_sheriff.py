"""DeKalb County Sheriff -- Illinois foreclosure sales, from the schedule PDF.

The sheriff's page links "SHERIFF-SALE-SCHEDULE-2026.pdf" under a monthly upload path, so the
link is read from the page each run. The PDF reads in order:

    December 3, 2026 at 1:00 p.m. at the DeKalb County Public Safety Building
    26 FC 29   U.S. Bank National Association vs. Laura V. Hammers
    Cont. to 01/28/27Codilis & Associates
    411 Anjali Ct. Sycamore, IL 60178

so a heading sets the date, a "NN FC NN" line opens an entry, and the entry's address is the
first "<number> <street>, <City>, IL <zip>" in the text up to the next entry. "Cont. to" gives the
date a continued sale will really run.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.il import SOURCES, _pdf, _simple, addr

SPEC = next(s for s in SOURCES if s.key == "dekalb_sheriff")
PAGE = SPEC.common_url

_HEADING_RE = re.compile(r"^([A-Z][a-z]+ \d{1,2}, \d{4}) at ")
_CASE_RE = re.compile(r"^(\d{2} ?FC ?\d+)\s*(.*)$")
_CONT_RE = re.compile(r"Cont\.? to (\d{1,2}/\d{1,2}/\d{2,4})", re.I)
_ADDR_RE = re.compile(r"(\d{1,6}[ ]+[A-Za-z0-9][^\n]*?),?\s+IL\s*(\d{5})")


# The site's firewall closes the connection on the transport's default Chrome/120 User-Agent
# string (verified 2026-12-03: curl with this shorter browser string gets 200, with the default
# string gets nothing). robots.txt allows crawling; only the header differs.
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "Chrome/130 Safari/537.36"}


def fetch(ctx):
    page = transports.get_html(ctx, SPEC.key, PAGE, seq=0, headers=HEADERS)
    link = None
    for a in BeautifulSoup(page.text, "html.parser").find_all("a", href=True):
        if "SHERIFF-SALE-SCHEDULE" in a["href"].upper():
            link = a["href"]
            break
    if not link:
        raise SourceFetchError("the DeKalb sheriff page no longer links a SHERIFF-SALE-SCHEDULE PDF")
    doc = ctx.http.get(SPEC.key, link.replace("http://", "https://"), seq=1, kind="pdf",
                       headers=HEADERS)
    doc.request["result_page"] = 1
    return [page, doc]


def parse(docs, ctx) -> ParseOutcome:
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out = ParseOutcome(source=SPEC.key)
        out.shape_errors.append("no schedule PDF was fetched")
        return out
    lines = [normalize.clean_text(l) for l in _pdf.text(doc.body).splitlines()]
    lines = [l for l in lines if l]
    if not any("SHERIFF SALE SCHEDULE" in l.upper() for l in lines[:5]):
        out = ParseOutcome(source=SPEC.key)
        out.shape_errors.append("the DeKalb PDF no longer starts with 'SHERIFF SALE SCHEDULE'")
        return out

    entries, date, cur = [], None, None
    for n, line in enumerate(lines):
        if line.lower().startswith("disclaimer"):
            cur = None      # the boilerplate below the last entry is not part of it
            continue
        h = _HEADING_RE.match(line)
        if h:
            date, cur = h.group(1), None
            continue
        c = _CASE_RE.match(line)
        if c and date:
            cur = {"sale date": date, "case": c.group(1), "text": c.group(2), "index": n}
            entries.append(cur)
        elif cur is not None:
            cur["text"] += chr(10) + line
    items = []
    for e in entries:
        am, tail = _find_address(e["text"])
        if not am:
            items.append((e["index"], None, f"no address found for case {e['case']}"))
            continue
        cont = _CONT_RE.search(e["text"])
        items.append((e["index"], {"sale date": e["sale date"], "case": e["case"],
                                   "address": f"{am.group(1)} IL {am.group(2)}",
                                   "continued to": cont.group(1) if cont else "",
                                   "parties": e["text"].replace(chr(10), " ")[:80]}))
    return _simple.finish(SPEC, doc, ctx, items, _to_listing,
                          header=("sale date", "case", "address", "continued to", "parties"))


def _find_address(text: str):
    """``(match, line)`` for the entry's address, searched on its last line(s) only.

    Earlier lines hold the parties and the firm, and may contain stray numbers ("... Day 1 vs.")
    or firm names that would otherwise be read as part of the street.
    """
    lines = [l for l in text.split(chr(10)) if l.strip()]
    for k in (1, 2):
        chunk = " ".join(lines[-k:])
        m = _ADDR_RE.search(chunk)
        if m:
            return m, chunk
    return None, ""


def _to_listing(row, sha, index):
    raw_date = row["continued to"] or row["sale date"]
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    street, city, zipcode, flag = addr.split_street_city(row["address"])
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    warnings = [flag] if flag else []
    if row["continued to"]:
        warnings.append(f"continued from {row['sale date']}")
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="DeKalb",
        sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit, city=city,
        state="IL", zip=zipcode, case_number=row["case"], raw=dict(row), warnings=warnings,
    ), "", ""
