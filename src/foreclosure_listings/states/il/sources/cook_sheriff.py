"""Cook County Sheriff -- Illinois foreclosure sales run by the Sheriff.

One ASP.NET MVC page with a plain table. The address cell reads
"419 KENSINGTON DRIVE  STREAMWOOD 60107": two spaces separate the street from the
city and there is no state, so the street is the text before the first double space
(read from the raw cell before whitespace is collapsed). A row whose cell has no
double space falls back to ``addr.split_street_city`` and carries a warning.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il import _tables
from foreclosure_listings.states.il import addr

SPEC = next(s for s in SOURCES if s.key == "cook_sheriff")
URL = SPEC.common_url

EXPECTED_HEADER = (
    "case number", "internal sheriff file number", "property address", "opening bid",
    "plaintiff attorney", "date sale set", "case status",
)

VALIDATORS = {"date sale set": shape.is_date, "property address": shape.looks_like_street}

_ZIP_TAIL = re.compile(r"\s(\d{5})\s*$")


def fetch(ctx):
    doc = transports.get_html(ctx, SPEC.key, URL, seq=0)
    doc.request["result_page"] = 1
    return [doc]


def _read(doc):
    soup = BeautifulSoup(doc.text, "html.parser")
    for table in soup.find_all("table"):
        head = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if head and head[0].lower().startswith("case number"):
            h, rows, hrefs = _tables.read_table(table)
            # Re-read the address cell with its double space intact.
            for tr_rows, tr in zip(rows, [t for t in table.find_all("tr") if t.find("td")]):
                cell = tr.find_all("td", recursive=False)[2].get_text("", strip=False)
                tr_rows.append(re.sub(r"[\r\n\t]+", " ", cell).strip())
            return h + ["_raw_address"], rows, hrefs
    return None


def _to_listing(row, _href, sha, index):
    raw_date = row.get("date sale set", "")
    sale_date = normalize.parse_date(raw_date)
    if not raw_date:
        return None, "NO_SALE_DATE", "sale date is empty"
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    raw_addr = row.get("_raw_address", "") or row.get("property address", "")
    m = _ZIP_TAIL.search(raw_addr)
    zipcode = m.group(1) if m else ""
    body = raw_addr[:m.start()] if m else raw_addr
    warnings = []
    parts = re.split(r"\s{2,}", body.strip(), maxsplit=1)
    if len(parts) == 2:
        street, city = parts
    else:
        street, city, zipcode2, flag = addr.split_street_city(body)
        zipcode = zipcode or zipcode2
        if flag:
            warnings.append(flag)
    street, unit = normalize.extract_unit(normalize.clean_text(street))
    if not street:
        return None, "NO_STREET", f"no street in {raw_addr!r}"

    status = row.get("case status", "")
    listing = Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Cook",
        sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit,
        city=normalize.clean_text(city), state="IL", zip=zipcode,
        case_number=row.get("case number", ""),
        opening_bid=normalize.parse_money(row.get("opening bid", "")),
        raw={k: v for k, v in row.items() if k != "_raw_address"}, warnings=warnings,
    )
    if status and status.lower() != "open":
        listing.filter_reason = f"the Sheriff lists this case as {status}"
    return listing, "", ""


def parse(docs, ctx) -> ParseOutcome:
    return _tables.build(
        SPEC, docs, ctx, read=_read,
        expected_header=EXPECTED_HEADER + ("_raw_address",), validators=VALIDATORS,
        to_listing=_to_listing)
