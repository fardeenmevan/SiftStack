"""Lake County Sheriff, Illinois -- foreclosure sales on Civilview.

One server-rendered table (``table-striped``) with every upcoming sale, about 79 rows
on 2026-12-03. The address is "3721 WILLOW CREST DRIVE ZION IL 60099": no comma, so
``addr.split_street_city`` finds the city against the known-city list. Each row links
to its own detail page, which becomes the Notes link.
"""

from bs4 import BeautifulSoup

from foreclosure_listings import normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il import _tables
from foreclosure_listings.states.il import addr

SPEC = next(s for s in SOURCES if s.key == "lake_civilview")
URL = SPEC.common_url
SITE = "https://salesweb.civilview.com"

EXPECTED_HEADER = ("", "sheriff #", "sales date", "plaintiff", "defendant", "address")
VALIDATORS = {"sales date": shape.is_date, "address": shape.looks_like_street}


def fetch(ctx):
    doc = transports.get_html(ctx, SPEC.key, URL, seq=0)
    doc.request["result_page"] = 1
    return [doc]


def _read(doc):
    soup = BeautifulSoup(doc.text, "html.parser")
    for table in soup.find_all("table"):
        head = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if "Sheriff #" in head:
            return _tables.read_table(table)
    return None


def _to_listing(row, href, sha, index):
    raw_date = row.get("sales date", "")
    sale_date = normalize.parse_date(raw_date)
    if not raw_date:
        return None, "NO_SALE_DATE", "sales date is empty"
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
    street, city, zipcode, flag = addr.split_street_city(row.get("address", ""))
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="Lake",
        sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit, city=city,
        state="IL", zip=zipcode, case_number=row.get("sheriff #", ""),
        listing_url=(SITE + href) if href.startswith("/") else href,
        raw=dict(row), warnings=[flag] if flag else [],
    ), "", ""


def parse(docs, ctx) -> ParseOutcome:
    return _tables.build(SPEC, docs, ctx, read=_read, expected_header=EXPECTED_HEADER,
                         validators=VALIDATORS, to_listing=_to_listing)
