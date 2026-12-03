"""DuPage County Sheriff -- Illinois foreclosure sales.

A Next.js page. The listings are not in the visible DOM as a table; they are in the escaped JSON
the server streams inside the same HTML (``\\"title\\":\\"...\\",\\"content\\":\\"\\u003cp\\u003e...``). Each
content blob reads

    Sale Date: 12/08/2026 / Case Number: 26FC48 / Opening Bid: Not Provided /
    Property Address: 548 TIMBER RIDGE APT 207 CAROL STREAM 60188 / Attorney: ... / Attorney Phone: ...

with the title holding the plaintiff and defendant. The address has no comma between street and
city (``addr.split_street_city``; a unit written before the city is lifted out first). The number
of "Property Address:" labels in the payload must equal the entries read, so a changed blob shape
fails the source instead of shipping a fraction.
"""

import re

from foreclosure_listings import normalize
from foreclosure_listings.models import Listing, ParseOutcome
from foreclosure_listings.states.il import SOURCES, _simple, addr

SPEC = next(s for s in SOURCES if s.key == "dupage_sheriff")
URL = SPEC.common_url

_ENTRY_RE = re.compile(
    r'"title":"([^"]*)","content":"<p>(?:<br />)*Sale Date: (\d{1,2}/\d{1,2}/\d{4})<br />'
    r"Case Number: ([^<]*)<br />Opening Bid: ([^<]*)<br /><br />Property Address: ([^<]*)<br />")


def fetch(ctx):
    return [_simple.fetch_one(ctx, SPEC, URL)]


def _decode(html: str) -> str:
    return (html.replace("\\u003c", "<").replace("\\u003e", ">").replace("\\u0026", "&")
            .replace('\\"', '"'))


def parse(docs, ctx) -> ParseOutcome:
    doc = next((d for d in docs if d.request.get("result_page")), None)
    out = ParseOutcome(source=SPEC.key)
    if doc is None:
        out.shape_errors.append("no page was fetched")
        return out
    payload = _decode(doc.text)
    labelled = payload.count("Property Address:")
    entries = _ENTRY_RE.findall(payload)
    # The page may repeat the payload for hydration; collapse exact repeats.
    uniq = list(dict.fromkeys(entries))
    labelled_unique = len({m for m in re.findall(r"Case Number: ([^<]*)<br />Opening Bid", payload)})
    if not labelled:
        out.shape_errors.append("the DuPage payload has no 'Property Address:' entries; the page changed")
        return out
    if len({e[2] for e in uniq}) != labelled_unique:
        out.shape_errors.append(
            f"read {len({e[2] for e in uniq})} entries but the payload holds {labelled_unique} cases")
        return out
    items = [(i, {"title": t, "sale date": d, "case": c.strip(), "opening bid": b.strip(),
                  "address": a.strip()}) for i, (t, d, c, b, a) in enumerate(uniq)]
    return _simple.finish(SPEC, doc, ctx, items, _to_listing,
                          header=("title", "sale date", "case", "opening bid", "address"))


def _to_listing(row, sha, index):
    sale_date = normalize.parse_date(row["sale date"])
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {row['sale date']!r}"
    street, city, zipcode, flag = addr.split_street_city(row["address"])
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", "no street in the address"
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county="DuPage",
        sale_date=sale_date, sale_date_raw=row["sale date"], street=street, unit=unit, city=city,
        state="IL", zip=zipcode, case_number=row["case"],
        opening_bid=normalize.parse_money(row["opening bid"]), raw=dict(row),
        warnings=[flag] if flag else [],
    ), "", ""
