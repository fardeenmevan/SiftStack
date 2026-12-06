"""Bucks County Sheriff -- one PDF per upcoming sale month, linked from the listings page.

The page links "12_11_2026 Sheriff Sales List", "1_8_2027 Sheriff Sales List", ... (DocumentCenter
views). Each PDF is a single text run per page, rebuilt from glyph positions (``_pdf_lines``). Entry:

    N [status words] Writ of Execution: 2018-02911 Receipt Number: 2026 1 04453 Tax Parcel: 05-035-027
    Real Debt: $282,931.01 Attorney for Plt: <firm> <PLAINTIFF> VS. <DEFENDANTS>, <STREET>, <CITY>.
    MESSUAGE AND TRACT IN THE <TOWNSHIP|BOROUGH> OF <X>.

Status words are scattered through the header cells by the table layout: ``Off`` (taken off),
``Adjourned ... to D`` (moved to a later list, filtered), ``From D Sale`` (postponed from D and live on
this date). The postal community is given, the ZIP is not. Entries are numbered 1..N and the numbers
must run unbroken, which is the completeness check.
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _pdf_lines
from foreclosure_listings.states.pa.counties import canonical

SPEC = next(s for s in SOURCES if s.key == "bucks_sheriff")
URL = SPEC.common_url

_LINK_TEXT = re.compile(r"^\d{1,2}_\d{1,2}_\d{4}\s+Sheriff Sales List$", re.I)
_NOISE = re.compile(
    r"\d+/\d+/\d{4} \d+:\d\d:\d\d [AP]M Page \d+ of \d+|"
    r"County of Bucks Sheriff Real Estate Sales Report \d+/\d+/\d{4} \w+")
_SALE_ON = re.compile(r"public sale on [A-Za-z]+,\s+([A-Za-z]+ \d{1,2}, \d{4})")
_ENTRY_SPLIT = re.compile(r"(?<![\w/$.,])(\d{1,3}) (?=Writ of Execution:)")
_ADDR = re.compile(
    r", ([^,]+), ([A-Z][A-Za-z .'-]*)\.\s+(?:MESSUAGE|TRACT|LOT|PARCEL|LAND|CONDOMINIUM|PREMISES|UNIT|ALL)\b")
# A numbered street, optionally followed by its own ", UNIT 109" chunk; the separator before it is a
# comma or (once, observed) a period after the last defendant's name.
_ADDR_NUM = re.compile(
    r"[,.] (\d[^,]*?(?:, (?:UNIT|APT|APARTMENT|STE|SUITE|BLDG|#)\s*[^,]*)?), ([A-Z][A-Za-z .'-]*)\.\s+"
    r"(?:MESSUAGE|TRACT|LOT|PARCEL|LAND|CONDOMINIUM|PREMISES|UNIT|ALL)\b")
_AKA = re.compile(r"\s+(?:A/K/A|AKA)\s+.*$", re.I)
_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")


def fetch(ctx):
    page = ctx.http.get(SPEC.key, URL, seq=0)
    soup = BeautifulSoup(page.text, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        if _LINK_TEXT.match(a.get_text(" ", strip=True)):
            full = _pdf_lines.link(URL, a["href"])
            if full not in links:
                links.append(full)
    if not links:
        raise SourceFetchError("the Bucks listings page links no 'Sheriff Sales List' PDF")
    return [page] + [_pdf_lines.get_pdf(ctx, SPEC.key, u, i) for i, u in enumerate(links, start=1)]


def _entries(text: str):
    """``(sale_date, [(number, body)])`` from one list's normalized text."""
    text = " ".join(_NOISE.sub(" ", text).split())
    m = _SALE_ON.search(text)
    sale = normalize.parse_date(m.group(1)) if m else None
    parts = _ENTRY_SPLIT.split(text)
    return sale, [(int(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pdfs = [d for d in docs if d.request.get("result_page")]
    if not pdfs:
        out.shape_errors.append("no sale-list PDF was fetched")
        return out
    out.header_seen = ["writ of execution", "receipt number", "tax parcel", "real debt",
                       "attorney for plt", "vs", "address"]

    seen = set()
    index = 0
    for doc in pdfs:
        sale_date, entries = _entries(_pdf_lines.joined(doc.body))
        numbers = [n for n, _b in entries]
        if sale_date is None or not entries or numbers != list(range(1, len(numbers) + 1)):
            out.shape_errors.append(
                f"{doc.url}: sale date {sale_date}, entry numbers {numbers[:6]}... are not an unbroken "
                f"1..N run (layout changed or an entry was missed)")
            return out
        for number, body in entries:
            out.rows_seen += 1
            index += 1
            listing, code, detail = _to_listing(number, body, sale_date, doc.sha256, index)
            if listing is None:
                adapters.reject(out, code, detail, sha=doc.sha256, index=index,
                                raw={"entry": number, "text": body[:300]})
                continue
            adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    out.declared_total = out.rows_seen
    return out


def _to_listing(number, body, sale_date, sha, index):
    head, sep, tail = body.partition("Attorney for Plt:")
    if not sep:
        return None, "SHAPE_MISMATCH", f"entry {number} has no 'Attorney for Plt:'"
    writ = re.search(r"Writ of Execution:\s*(\S+)", head)
    parcel_text = re.search(r"Tax Parcel:\s*(\S+(?:\s*&\s*\S+)*)", head)
    debt = re.search(r"Real Debt:\s*(\$[\d,.]+)", head)
    if not writ:
        return None, "SHAPE_MISMATCH", f"entry {number} has no writ number"

    # Status words are scattered across the header cells: keep what is left after the known fields.
    rest = re.sub(r"Writ of Execution:\s*\S+|Receipt Number:\s*[\d ]+?(?=\s*(?:From|Off|Adjourned|Tax Parcel))|"
                  r"Tax Parcel:\s*\S+(?:\s*&\s*\S+)*|Real Debt:\s*\$[\d,.]+", " ", head)
    rest = " ".join(rest.split())
    status = ""
    reason = ""
    warnings = []
    dates = _DATE.findall(rest)
    if re.search(r"\bOff\b", rest):
        status, reason = "Off", "the sheriff has taken this sale off the list"
    elif re.search(r"\bAdjourned\b", rest):
        status = "Adjourned" + (f" to {dates[-1]}" if dates else "")
        reason = f"the sheriff lists this sale as {status} (it reappears on that month's list)"
    elif re.search(r"\bFrom\b", rest):
        status = f"From {dates[0]} Sale" if dates else "From earlier sale"
        warnings.append(f"postponed from {dates[0]}" if dates else "postponed from an earlier date")

    # "... VS. <defendants>, <street>, <CITY>. MESSUAGE AND TRACT ..."
    vs = tail.split(" VS. ", 1)
    after = vs[1] if len(vs) == 2 else tail
    m = _ADDR_NUM.search(after) or _ADDR.search(after)
    if not m:
        return None, "SHAPE_MISMATCH", f"entry {number}: no ', STREET, CITY. MESSUAGE' tail in {after[-120:]!r}"
    street = _AKA.sub("", m.group(1)).strip().replace(", UNIT", " UNIT")
    city = m.group(2).strip()
    street, unit = normalize.extract_unit(street)
    if not reason and not re.match(r"^\d", street):
        reason = "no house number in the entry address"
    if not street:
        return None, "NO_STREET", f"entry {number}"
    parcels = [p.strip() for p in (parcel_text.group(1) if parcel_text else "").split("&") if p.strip()]
    return Listing(
        source=SPEC.key, snapshot_sha=sha, row_index=index, county=canonical("Bucks"),
        sale_date=sale_date, sale_date_raw=sale_date.isoformat(), street=street, unit=unit, city=city,
        state="PA", zip="", case_number=writ.group(1),
        opening_bid=normalize.parse_money(debt.group(1) if debt else ""), listing_url="",
        raw={"entry": str(number), "status": status, "parcel_id": parcels[0] if parcels else "",
             "parcel_all": parcel_text.group(1) if parcel_text else "", "text": after[:200]},
        warnings=warnings, filter_reason=reason,
    ), "", ""
