"""Delaware County Sheriff -- the two monthly sale-list PDFs.

``/sheriff/pdf/list1.pdf`` ("List of Properties for Current Month") and ``list2.pdf`` ("Continued
from Prior Months") are Drupal media PAGES, not PDFs: the page links the real file
(``/sites/default/files/2026-11/list1_2.pdf``), whose path rotates monthly, so it is read from the
media page each run.

Both PDFs are landscape tables read by x position (pdfminer fragments):

    x 40   "No." ("1.")  or, in the continued list, "1-October2026"; a status ("STAYED",
           "CONTINUED TO FEBRUARY 19 2027 (2/120)") can sit below it
    x 132  "Sold For"
    x 212  Location: first line the municipality, next line(s) the street ("7 Hurford Place,,")
    x 403  Term & No. (the case number)    x 487 names    x 705 debt    x 808 attorney

No ZIP is published, so the city is the municipality (``raw["city_source"]``). The sale date is in
the page title: "Real Estate Sale for December 18, 2026" / "Continued List for December 18, 2026".
"""

import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _b_common

SPEC = next(s for s in SOURCES if s.key == "delaware_sheriff")
HOST = "https://www.delcopa.gov"
MEDIA = {"list1": HOST + "/sheriff/pdf/list1.pdf", "list2": HOST + "/sheriff/pdf/list2.pdf"}

_TITLE_RE = re.compile(r"(?:Real Estate Sale|Continued List) for ([A-Z][a-z]+ \d{1,2}, \d{4})")
_ANCHOR_RE = re.compile(r"^\d+\.$|^\d+-[A-Za-z]+\d{4}$")
_CASE_RE = re.compile(r"^\d{2}-\d{3,6}[A-Z]?$")
_ALIAS_RE = re.compile(r"\s*\(?\s*(?:a/?k/?a|also known as)", re.I)
_CONT_RE = re.compile(r"CONTINUED\s+TO\s+(.+)", re.I)


def fetch(ctx):
    docs = []
    for n, (role, url) in enumerate(MEDIA.items()):
        page = transports.get_html(ctx, SPEC.key, url, seq=n * 2)
        page.request["role"] = role + "_page"
        soup = BeautifulSoup(page.text, "html.parser")
        link = next((a["href"].strip() for a in soup.find_all("a", href=True)
                     if re.search(r"/sites/default/files/.*" + role + r"[^/]*\.pdf", a["href"], re.I)), None)
        if not link:
            raise SourceFetchError(f"the Delaware {role} media page no longer links a {role} PDF")
        pdf = ctx.http.get(SPEC.key, HOST + link if link.startswith("/") else link,
                           kind="pdf", seq=n * 2 + 1)
        pdf.request.update({"role": role, "result_page": 1})
        docs += [page, pdf]
    return docs


def _entries(doc):
    """``(sale_date_text, header_ok, [entry dict])`` for one PDF."""
    pages = _b_common.pdf_pages(doc.body)
    title = None
    header_ok = True
    entries = []
    for pno, frags in enumerate(pages):
        body = []
        for x, y, t in frags:
            tm = _TITLE_RE.search(t)
            if tm and title is None:
                title = tm.group(1)
            if y >= 540:
                continue
            body.append((x, y, t))
        if pno == 0 and not any(t in ("Location",) for _x, _y, t in frags):
            header_ok = False
        anchors = [(y, t, x) for x, y, t in body if x < 100 and _ANCHOR_RE.match(t)]
        if not anchors:
            continue
        cur = {a[0]: {"anchor": a[1], "frags": []} for a in anchors}
        order = sorted(cur, reverse=True)
        for x, y, t in body:
            owner = None
            for ay in order:           # the nearest anchor at or above this fragment
                if ay + 3 >= y:
                    owner = ay
            if owner is None:
                if entries:
                    entries[-1]["frags"].append((x, y, t))   # continuation across the page break
                continue
            cur[owner]["frags"].append((x, y, t))
        entries += [cur[a] for a in order]
    return title, header_ok, entries


def _fields(e):
    f = sorted(e["frags"], key=lambda f: (-f[1], f[0]))
    loc = [t for x, y, t in f if 205 <= x < 400]
    case = next((t for x, y, t in f if 400 <= x < 480 and _CASE_RE.match(t)), "")
    names = [t for x, y, t in f if 480 <= x < 700]
    debt = next((t for x, y, t in f if 700 <= x < 805 and t.startswith("$")), "")
    atty = next((t for x, y, t in f if x >= 805), "")
    status = " ".join(t for x, y, t in f
                      if x < 205 and not _ANCHOR_RE.match(t) and not t.startswith("$"))
    return {"anchor": e["anchor"], "municipality": loc[0] if loc else "",
            "address": " ".join(loc[1:]).strip(" ,"), "case": case,
            "defendant": names[0] if names else "", "debt": debt, "attorney": atty,
            "status": status.strip()}


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pdfs = [d for d in docs if d.request.get("result_page")]
    if not pdfs:
        out.shape_errors.append("no sale-list PDF was fetched")
        return out
    out.header_seen = ["no", "sold for", "location", "term & no", "name", "debt", "attorney"]
    rows = []
    for d in pdfs:
        title, header_ok, entries = _entries(d)
        if title is None:
            out.shape_errors.append(f"{d.request.get('role')}: the PDF title no longer carries a sale date")
            return out
        if not header_ok:
            out.shape_errors.append(f"{d.request.get('role')}: the table header row is gone from page 1")
            return out
        for n, e in enumerate(entries):
            r = _fields(e)
            r.update({"sale date": title, "list": d.request.get("role", ""), "_sha": d.sha256, "_i": n})
            rows.append(r)
    out.rows_seen = len(rows)
    out.declared_total = len(rows)
    if rows:
        out.shape_errors.extend(shape.check_values(
            [{"address": r["address"], "case": r["case"]} for r in rows if r["address"]],
            {"address": shape.looks_like_street}))
        if out.shape_errors:
            return out
    seen = set()
    unknown = set()
    for r in rows:
        raw = {k: v for k, v in r.items() if not k.startswith("_")}
        if not r["municipality"] or not r["address"]:
            adapters.reject(out, "SHAPE_MISMATCH",
                            f"entry {r['anchor']} has no municipality/address (page break?)",
                            sha=r["_sha"], index=r["_i"], raw=raw)
            continue
        if not shape.looks_like_street(r["address"]):
            adapters.reject(out, "NO_STREET", f"no street in {r['address']!r}",
                            sha=r["_sha"], index=r["_i"], raw=raw)
            continue
        sale_date = normalize.parse_date(r["sale date"])
        if sale_date is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"sale date {r['sale date']!r}",
                            sha=r["_sha"], index=r["_i"], raw=raw)
            continue
        addr = _ALIAS_RE.split(re.sub(r",{2,}", ",", r["address"]))[0].strip(" (,")
        street, unit = normalize.extract_unit(addr)
        li = Listing(
            source=SPEC.key, snapshot_sha=r["_sha"], row_index=r["_i"], county="Delaware",
            sale_date=sale_date, sale_date_raw=r["sale date"], street=street, unit=unit,
            city=_b_common.muni_city(r["municipality"]), state="PA", zip="",
            case_number=r["case"], raw=dict(raw, city_source="municipality"))
        st = r["status"]
        cm = _CONT_RE.search(st)
        if cm and _b_common.parse_long_date(cm.group(1)):
            li.sale_date = _b_common.parse_long_date(cm.group(1))
            li.sale_date_raw = cm.group(1)
            li.warnings.append(f"continued from {r['sale date']}")
        elif st and _b_common.is_dead_status(st):
            li.filter_reason = f"the sheriff lists this sale as {st.lower()}"
        elif st:
            unknown.add(st)
            li.filter_reason = f"status {st!r} is not recognised as an active sale"
        adapters.emit(out, li, ctx, seen, sha=r["_sha"])
    if unknown:
        out.notes.append("unrecognised status(es), filtered: " + ", ".join(sorted(unknown)))
    return out
