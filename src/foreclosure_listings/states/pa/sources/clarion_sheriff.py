"""Clarion County Sheriff (Clarion, PA) -- the sale notices are links on one page.

Each sale is an anchor to the notice PDF whose own text carries everything:

    BRANDON S GILES; BRANDY K REESMAN - 10259 ROUTE 68, RIMERSBURG, PA - 12/11/26
    GEORGE A JACKSON, JR. - 10086 ROUTE 36, TIONESTA, PA  16353 - POSTPONED 1/8/27
    MILDRED STAHLMAN, DECEASED - 531 Beaver St, Knox, PA  16232 - SOLD 5/8/26

so the page is the whole feed and the notice PDF is only the per-listing URL. The tail is a date (live),
POSTPONED <new date> (live on the new date, with a warning), or SOLD / CANCELED / CLOSED / STAY'd /
Continued (filtered with that text), or nothing / unreadable (filtered as having no sale date: a
decision, not a reject). A link that does not have the "NAME - STREET, CITY, PA" form is not a sale
link and is ignored; a page with no sale link at all is a shape error.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.pa import SOURCES, _pdf_lines
from foreclosure_listings.states.pa.counties import canonical

SPEC = next(s for s in SOURCES if s.key == "clarion_sheriff")
URL = SPEC.common_url

_LINK = re.compile(
    r"^(?P<name>.+?) - (?P<street>\d[^,]*?), (?P<city>[A-Za-z .'-]+?),? PA(?: (?P<zip>\d{5}))?"
    r"(?: - (?P<tail>.+))?$")
_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}")
_DEAD = re.compile(r"sold|cancel|closed|stay|continued|withdr", re.I)


def fetch(ctx):
    page = ctx.http.get(SPEC.key, URL, seq=0)
    page.request["result_page"] = 1
    return [page]


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    page = next((d for d in docs if d.request.get("result_page")), None)
    if page is None:
        out.shape_errors.append("no page was fetched")
        return out
    out.header_seen = ["name", "street", "city", "state zip", "date/status"]
    soup = BeautifulSoup(page.text, "html.parser")

    seen = set()
    index = 0
    for a in soup.find_all("a", href=True):
        text = " ".join(a.get_text(" ", strip=True).replace("\xa0", " ").split())
        m = _LINK.match(text)
        if not m:
            continue
        index += 1
        out.rows_seen += 1
        tail = (m.group("tail") or "").strip()
        dates = _DATE.findall(tail)
        sale_date = normalize.parse_date(dates[-1]) if dates else None
        reason, warnings = "", []
        if re.search(r"postpone", tail, re.I) and sale_date:
            warnings.append(f"postponed; the new date was read from the link text ({tail})")
        elif _DEAD.search(tail):
            reason = f"the sheriff lists this sale as '{tail}'"
        elif sale_date is None:
            reason = f"no sale date posted ({tail or 'none'!r})"
        street, unit = normalize.extract_unit(m.group("street").strip())
        if not street:
            adapters.reject(out, "NO_STREET", f"link {text[:80]!r}", sha=page.sha256, index=index,
                            raw={"link": text})
            continue
        listing = Listing(
            source=SPEC.key, snapshot_sha=page.sha256, row_index=index, county=canonical("Clarion"),
            sale_date=sale_date, sale_date_raw=tail, street=street, unit=unit,
            city=m.group("city").strip(), state="PA", zip=m.group("zip") or "", case_number="",
            listing_url=_pdf_lines.link(_pdf_lines.base_of(soup, URL), a["href"]),
            raw={"link": text, "owner": m.group("name"), "status": tail}, warnings=warnings,
            filter_reason=reason,
        )
        if sale_date is None:
            out.filtered.append(listing)          # nothing to key a duplicate check on
        else:
            adapters.emit(out, listing, ctx, seen, sha=page.sha256)

    if not out.rows_seen:
        out.shape_errors.append("no 'NAME - STREET, CITY, PA' sale links were found on the Clarion page")
    out.declared_total = out.rows_seen
    return out
