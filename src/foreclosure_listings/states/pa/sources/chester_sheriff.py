"""Chester County Sheriff -- sale lists from sheriffsales.chesco.org (ASP.NET WebForms).

The search page has one dropdown of sale dates. The form's ``action`` is ``./Main.aspx`` (a
postback to SalesSearch.aspx itself is a 500 "Invalid postback"), and each option's VALUE is
"1/21/2027 12:00:00 AM", not its label. A postback echoing the page's hidden fields plus that value
and ``btnSearch`` returns one table (``gvResult``) and a line "74 Properties as of ...", which is
the completeness assertion. Every date on or after the run date is fetched.

Columns: Sale Number | Case Number | Case Title | Property Address | Township | Plaintiff Attorney
| Attorney Phone | Sale Status | Debt Amount | Purchase Amount | Date Sold. The address reads
"506 JOSHUA WAY KENNETT SQUARE, PA 19348" with no comma before the city.

Status: FOR SALE ships. STAY..., STAYED, REAL ESTATE SOLD and anything else dead are filtered with
the status as the reason. "CONTINUED ... TO <date>" is filtered when that date's page was fetched
too (the property is listed there), otherwise it ships with the new date.
"""

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.il import _tables
from foreclosure_listings.states.pa import SOURCES, _b_common
from foreclosure_listings.states.pa.counties import canonical  # noqa: F401

SPEC = next(s for s in SOURCES if s.key == "chester_sheriff")
URL = SPEC.common_url

EXPECTED_HEADER = ("sale number", "case number", "case title", "property address", "township",
                   "plaintiff attorney", "attorney phone", "sale status", "debt amount",
                   "purchase amount", "date sold")
VALIDATORS = {"property address": shape.looks_like_street,
              "case number": lambda v: bool(re.match(r"^\d{4}-\d+", v))}

_COUNT_RE = re.compile(r"(\d+)\s+Propert(?:y|ies)\s+as of", re.I)
_CONT_RE = re.compile(r"CONTINUED[^0-9]*TO\s+(\d{1,2}/\d{1,2}/\d{4})", re.I)


def _option_dates(html):
    """``[(value, date)]`` for the dropdown, newest first as published."""
    soup = BeautifulSoup(html, "html.parser")
    sel = soup.find("select", id="ddlSaleDates")
    out = []
    for o in (sel.find_all("option") if sel else []):
        d = normalize.parse_date(o.get_text(strip=True))
        if d and o.get("value"):
            out.append((o["value"], d))
    return out


def fetch(ctx):
    page = transports.get_html(ctx, SPEC.key, URL, seq=0)
    soup = BeautifulSoup(page.text, "html.parser")
    form = soup.find("form")
    options = _option_dates(page.text)
    if form is None or not options:
        raise SourceFetchError("the Chester search page has no form or no sale-date dropdown")
    action = urljoin(page.url, form.get("action") or "")
    from datetime import date as _d
    today = _d.fromisoformat(ctx.run_date)
    wanted = sorted((d, v) for v, d in options if d >= today)
    docs = [page]
    hidden = transports.hidden_inputs(page.text)
    for n, (d, value) in enumerate(wanted, start=1):
        data = dict(hidden)
        data.update({"ddlSaleDates": value, "btnSearch": "Search"})
        doc = ctx.http.post(SPEC.key, action, data=data, seq=n)
        doc.request.update({"result_page": 1, "sale_date": d.isoformat()})
        docs.append(doc)
    if len(docs) == 1:
        # No date on/after today in the dropdown: that is a stale page, not a quiet county.
        raise SourceFetchError("the Chester dropdown lists no sale date on or after today")
    return docs


def _read_factory(dates):
    def read(doc):
        soup = BeautifulSoup(doc.text, "html.parser")
        dates[doc.sha256] = doc.request.get("sale_date", "")
        table = soup.find("table", id="gvResult")
        m = _COUNT_RE.search(soup.get_text(" ", strip=True))
        if table is None:
            if m and int(m.group(1)) == 0:
                return list(EXPECTED_HEADER), [], []
            return None
        return _tables.read_table(table)
    return read


def parse(docs, ctx) -> ParseOutcome:
    dates = {}
    result_docs = [d for d in docs if d.request.get("result_page")]
    fetched = {d.request.get("sale_date") for d in result_docs}
    declared = 0
    for d in result_docs:
        m = _COUNT_RE.search(BeautifulSoup(d.text, "html.parser").get_text(" ", strip=True))
        declared += int(m.group(1)) if m else 0
    unknown = set()

    def to_listing(row, _href, sha, index):
        sale_iso = dates.get(sha, "")
        sale_date = normalize.parse_date(sale_iso)
        if sale_date is None:
            return None, "NO_SALE_DATE", "result page carries no sale date"
        street, city, zipcode, flag = _b_common.split_street_city(row.get("property address", ""),
                                                                  hints=())
        street, unit = normalize.extract_unit(street)
        if not street:
            return None, "NO_STREET", f"no street in {row.get('property address')!r}"
        status = row.get("sale status", "")
        li = Listing(
            source=SPEC.key, snapshot_sha=sha, row_index=index, county="Chester", sale_date=sale_date,
            sale_date_raw=sale_iso, street=street, unit=unit, city=city, state="PA", zip=zipcode,
            case_number=row.get("case number", ""), raw=dict(row),
            warnings=[flag] if flag else [])
        li.raw["township"] = row.get("township", "")
        cm = _CONT_RE.search(status)
        if cm:
            new = normalize.parse_date(cm.group(1))
            if new and new.isoformat() in fetched:
                li.filter_reason = f"{status.lower()} (listed on that date's page)"
            elif new:
                li.sale_date, li.sale_date_raw = new, cm.group(1)
                li.warnings.append(f"continued from {sale_iso}")
            else:
                li.filter_reason = f"unreadable continuation date in {status!r}"
        elif status.strip().upper() == "FOR SALE":
            pass
        elif _b_common.is_dead_status(status):
            li.filter_reason = f"the sheriff lists this sale as {status.lower()}"
        else:
            unknown.add(status)
            li.filter_reason = f"status {status!r} is not recognised as an active sale"
        return li, "", ""

    out = _tables.build(SPEC, docs, ctx, read=_read_factory(dates), expected_header=EXPECTED_HEADER,
                        validators=VALIDATORS, to_listing=to_listing)
    if not out.shape_errors:
        out.declared_total = declared
        if out.rows_seen != declared:
            out.shape_errors.append(
                f"the result pages declare {declared} properties but {out.rows_seen} rows were read")
    if unknown:
        out.notes.append("unrecognised sale status(es), filtered: " + ", ".join(sorted(unknown)))
    return out
