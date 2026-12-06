"""Civilview (Tyler "Sales Web") -- one county's upcoming foreclosure sales.

``https://salesweb.civilview.com/Sales/SalesSearch?countyId=<n>`` serves one
server-rendered ``table-striped`` with every upcoming sale in a single GET (no paging,
no cookie). Illinois's Lake County reads the same vendor from its own module; this
firm class is the reusable version, bound per county with the columns that county shows.

Lehigh County, PA (countyId 51, verified 2026-12-06) shows nine columns: a "View
Details" link, Sheriff #, Sales Date, Plaintiff, Defendant, Address, Attorney Name,
Parcel # and Court Case #. 159 rows over four sale dates.

* **The address has no comma:** ``"913 COLD SPRING RD UNIT 11 ALLENTOWN PA 18103"``. The
  city is found against the county's known postal cities (longest tail wins, so "CENTER
  VALLEY" beats a street-suffix guess that would cut at "VALLEY"); a unit written before
  the city is lifted out first; with no known city the last USPS suffix is used and the
  row is flagged.
* **The list is upcoming sales only.** A sample of 32 detail pages (every fifth row) showed
  only "Scheduled" and "Continued" status histories, so cancelled and sold sales are not
  in the table and no per-sale request is needed. The table's own Sales Date is the
  current (continued) date.
* **Parcels** print either as ``549667862274 1`` or ``549667862274-1``. They are normalized
  to the hyphen form, which is how about half the rows already read.
"""

import logging
import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome

logger = logging.getLogger(__name__)

SITE = "https://salesweb.civilview.com"

_ZIP_RE = re.compile(r"[\s,]*(?:\b[A-Z]{2}\b\.?[\s,]*)?(\d{5})(?:-\d{4})?\s*$", re.I)
_STATE_TAIL_RE = re.compile(r"[\s,]+([A-Za-z]{2})\.?\s*$")
_UNIT_RE = re.compile(r"\s((?:APT|UNIT|STE|SUITE|BLDG)\.?\s*#?\s*[A-Za-z0-9-]+|#\s*[A-Za-z0-9-]+)(?=\s)", re.I)
_SUFFIXES = frozenset(k.upper() for k in normalize._SUFFIX) | frozenset(normalize._SUFFIX.values())
_DIRS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW"})
_PARCEL_TAIL_RE = re.compile(r"^(\d+)[\s-]+(\d{1,2})$")


def split_street_city(text: str, cities, state: str):
    """``(street, city, state, zip5, flag)`` from "STREET CITY ST ZIP" with no commas.

    ``flag`` is "" when the split is trustworthy. ``cities`` is an upper-case set of the
    county's postal city names.
    """
    t = normalize.clean_text(text)
    zipcode = ""
    m = _ZIP_RE.search(t)
    if m:
        zipcode = m.group(1)
        t = t[:m.start()].strip(" ,")
    got_state = ""
    sm = _STATE_TAIL_RE.search(t)
    if sm and sm.group(1).upper() == state.upper():
        got_state = state.upper()
        t = t[:sm.start()].strip(" ,")
    if "," in t:
        street, _, city = t.partition(",")
        return street.strip(), city.strip(" ,"), got_state, zipcode, ""
    unit = ""
    um = _UNIT_RE.search(t)
    if um:
        unit = um.group(1)
        t = (t[:um.start()] + t[um.end():]).strip()
    toks = t.split()
    for k in (3, 2, 1):
        if len(toks) > k + 1 and " ".join(toks[-k:]).upper().strip(".") in cities:
            return (" ".join(toks[:-k] + ([unit] if unit else [])), " ".join(toks[-k:]),
                    got_state, zipcode, "")
    for i in range(len(toks) - 2, 1, -1):
        if toks[i].upper().strip(".") in _SUFFIXES:
            j = i + 1
            if j < len(toks) and toks[j].upper().strip(".") in _DIRS:
                j += 1
            if j < len(toks):
                return (" ".join(toks[:j] + ([unit] if unit else [])), " ".join(toks[j:]),
                        got_state, zipcode, "city guessed from the street suffix")
    return t, "", got_state, zipcode, "no city could be separated from the street"


def normalize_parcel(text: str) -> str:
    """"549667862274 1" -> "549667862274-1"; anything else is returned cleaned, unchanged."""
    t = normalize.clean_text(text)
    m = _PARCEL_TAIL_RE.match(t)
    return f"{m.group(1)}-{m.group(2)}" if m else t


def _read(html: str, marker: str):
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        head = [normalize.clean_text(th.get_text(" ", strip=True)) for th in table.find_all("th")]
        if marker in [h.lower() for h in head]:
            rows, hrefs = [], []
            for tr in table.find_all("tr"):
                tds = tr.find_all("td", recursive=False)
                if not tds:
                    continue
                rows.append([normalize.clean_text(td.get_text(" ", strip=True)) for td in tds])
                hrefs.append(next((a.get("href") for a in tr.find_all("a") if a.get("href")), ""))
            return head, rows, hrefs
    return None


class Civilview:
    """One county's Civilview sales list."""

    # The table's columns, normalized. Parcel and court case are optional: other counties' lists
    # may not show them, but the first six are the contract.
    CORE_HEADER = ("", "sheriff #", "sales date", "plaintiff", "defendant", "address")
    OPTIONAL = ("attorney name", "parcel #", "court case #")

    def __init__(self, spec, counties, county: str, *, cities, state: str = "PA"):
        self.spec = spec
        self.counties = counties
        self.county = counties.canonical(county) or county
        self.cities = frozenset(c.upper() for c in cities)
        self.state = state
        self.validators = {"sales date": shape.is_date, "address": shape.looks_like_street}

    @classmethod
    def for_county(cls, spec, counties, cfg: dict):
        return cls(spec, counties, cfg["county"], cities=cfg["cities"], state=cfg.get("state", "PA"))

    def fetch(self, ctx):
        doc = transports.get_html(ctx, self.spec.key, self.spec.common_url, seq=0)
        doc.request["result_page"] = 1
        return [doc]

    def parse(self, docs, ctx) -> ParseOutcome:
        out = ParseOutcome(source=self.spec.key)
        docs = [d for d in docs if d.request.get("result_page")]
        if not docs:
            out.shape_errors.append("no result page was fetched")
            return out
        doc = docs[0]
        got = _read(doc.text, "sheriff #")
        if got is None:
            out.shape_errors.append(f"the sales table is gone from {doc.url}")
            return out
        head, rows, hrefs = got
        header = shape.normalize_header(head)
        out.header_seen = list(header)
        expected = self.CORE_HEADER + tuple(c for c in self.OPTIONAL if c in header)
        aligned = []
        for i, cells in enumerate(rows):
            out.rows_seen += 1
            row, err = shape.align_row(cells, header)
            if row is None:
                adapters.reject(out, "SHAPE_MISMATCH", err, sha=doc.sha256, index=i,
                                raw={"cells": cells})
                continue
            aligned.append((i, row, hrefs[i]))
        out.shape_errors.extend(shape.check([r for _i, r, _h in aligned], header, expected,
                                            self.validators))
        if out.shape_errors:
            return out

        seen = set()
        for i, row, href in aligned:
            listing, code, detail = self._to_listing(row, href, doc.sha256, i)
            if listing is None:
                adapters.reject(out, code, detail, sha=doc.sha256, index=i, raw=row)
                continue
            adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
        return out

    def _to_listing(self, row, href, sha, index):
        raw_date = row.get("sales date", "")
        if not raw_date:
            return None, "NO_SALE_DATE", "sales date is empty"
        sale_date = normalize.parse_date(raw_date)
        if sale_date is None:
            return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"
        street, city, state, zipcode, flag = split_street_city(
            row.get("address", ""), self.cities, self.state)
        if state and state != self.state:
            return None, "WRONG_STATE", f"state reads {state!r}"
        street, unit = normalize.extract_unit(street)
        if not street:
            return None, "NO_STREET", "no street in the address"
        raw = dict(row)
        parcel = row.get("parcel #", "")
        if parcel:
            raw["parcel_id"] = normalize_parcel(parcel)
        case = row.get("court case #", "") or row.get("sheriff #", "")
        return Listing(
            source=self.spec.key, snapshot_sha=sha, row_index=index, county=self.county,
            sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit, city=city,
            state=self.state, zip=zipcode, case_number=case,
            listing_url=(SITE + href) if href.startswith("/") else href,
            raw=raw, warnings=[flag] if flag else [],
        ), "", ""
