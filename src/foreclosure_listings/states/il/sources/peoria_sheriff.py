"""Peoria County Sheriff -- Illinois foreclosure sales, from the calendar's iCalendar feed.

The foreclosure page is a CivicPlus calendar whose HTML list shows only one month. Its iCalendar
feed (``catID=35``) lists every upcoming sale, one VEVENT each:

    SUMMARY:26FC73\\; US BANK NATIONAL ASSOCIATION VS JOEL WYCKOFF\\; 5018 N BELLEVUE PL\\, PEORIA HEIGHTS\\, IL 61616
    DTSTART;TZID=America/Chicago:20261214T083000

The summary is "case; plaintiff VS defendant; street, city, IL zip". Folded lines (a leading
space) are joined first. A quiet calendar legitimately has no events; the adapter proves the feed
was read by requiring the VCALENDAR wrapper.
"""

import re

from foreclosure_listings import normalize
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _simple

SPEC = next(s for s in SOURCES if s.key == "peoria_sheriff")
FEED = "https://www.peoriacounty.gov/common/modules/iCalendar/iCalendar.aspx?catID=35&feed=calendar"


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, FEED, kind="text")]


def _unfold(text: str) -> list:
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def _unescape(v: str) -> str:
    return v.replace("\\;", ";").replace("\\,", ",").replace("\\n", " ").replace("\\\\", "\\")


def _events(text: str):
    ev, cur = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            ev.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, _, val = line.partition(":")
            cur[key.split(";")[0]] = val
    return ev


def parse(docs, ctx) -> ParseOutcome:
    doc = next((d for d in docs if d.request.get("result_page")), None)
    out = ParseOutcome(source=SPEC.key)
    if doc is None:
        out.shape_errors.append("no calendar feed was fetched")
        return out
    if "BEGIN:VCALENDAR" not in doc.text:
        out.shape_errors.append("the Peoria feed is not an iCalendar document")
        return out
    items = []
    for i, e in enumerate(_events(doc.text)):
        summary = _unescape(e.get("SUMMARY", ""))
        parts = [p.strip() for p in summary.split(";")]
        start = re.match(r"(\d{4})(\d{2})(\d{2})", e.get("DTSTART", ""))
        if len(parts) < 3 or not start:
            items.append((i, None, f"unreadable event: {summary[:80]!r}"))
            continue
        items.append((i, {"case": parts[0], "parties": parts[1],
                          "address": "; ".join(parts[2:]),
                          "sale date": f"{start.group(2)}/{start.group(3)}/{start.group(1)}",
                          "status": e.get("STATUS", "")}))
    return _simple.finish(SPEC, doc, ctx, items, _to_listing,
                          header=("case", "parties", "address", "sale date", "status"))


def _to_listing(row, sha, index):
    sale_date = normalize.parse_date(row["sale date"])
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {row['sale date']!r}"
    street, city, state, zipcode = normalize.split_address_block(row["address"])
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    listing = Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Peoria",
        sale_date=sale_date, sale_date_raw=row["sale date"], street=street, unit=unit,
        city=city, state="IL", zip=zipcode, case_number=row["case"], raw=dict(row),
    )
    if row["status"].upper() == "CANCELLED":
        listing.filter_reason = "the county calendar marks this sale cancelled"
    return listing, "", ""
