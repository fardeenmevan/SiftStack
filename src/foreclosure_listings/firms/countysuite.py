"""CountySuite "Sheriff Sale Listing" -- one county sheriff's real estate sales.

Tyler/CountySuite publishes each sheriff's sale list the same way for every county that
buys the module, so one implementation serves every county pack (verified live 2026-12-06
on Butler, York, Cumberland, Dauphin, Luzerne, Greene, Perry, Susquehanna, Venango, Erie
and Berks). It comes in two skins:

* **``ts``** (Butler, York, Crawford, Cumberland, Dauphin, Greene, Luzerne, Perry,
  Susquehanna, Venango): ``<base>/Sheriff.SaleListing/PropertySales``. The sale date is a
  ``<select id="SaleId">`` and the list for one date is a plain GET,
  ``<base>/SaleListingDetails?id=<SaleId>&activeOnly=false&crierSort=true&searchAllSales=false
  &searchText=``, which returns just the table. No cookie, no ViewState.
* **``webforms``** (Erie, Berks): the older ASP.NET page. ``ddlSaleDates`` plus a
  ``btnShowCases`` postback that echoes the page's hidden fields.

Both put the same six columns on every list (Case No., Case Participants, Attorney,
Property Address, Judgment, Status; the ``ts`` skin adds a handbill link column).

**The sale date is not in the table.** It is the option the list was requested for, so
each list is fetched separately and the date rides on the RawDoc's ``request`` record
(``sale_date``), which is also what makes ``--replay`` work without the site.

**How many lists are fetched.** The dropdown holds every sale since the module was
installed (140 to 440 options). Only dates on or after the lead window are wanted, they
are read in order, and the loop stops after two consecutive empty lists (a sheriff
publishes a sale a few months ahead, so the next lists are empty) or ten lists. That is
one index request plus 3 to 6 lists a county.

**The address cell is one block of lines:** street, optional ``AKA ...`` line, ``CITY, PA
ZIP``, optional municipality lines, and a ``UPI#:`` / ``OPA/BRT#:`` parcel line when the
county publishes one. Cells are read with ``stripped_strings`` so every ``<br>`` stays a
line break (flattening them to spaces loses the city).

**Status vocabulary** (all seen live): ``Active``; ``Active (P)`` (the "(P)" is "previously
postponed": the same case shows ``Postponed`` on the earlier list); ``Cancelled (date)``
(the date is when it was cancelled); ``Postponed (date)`` and ``Continued (date)`` (the
date is the NEW sale date; the case is repeated on that date's list, so the old row is
filtered, and only emitted at the new date if that list was not fetched); ``Stayed
(date)``. A status word nobody has seen is a reject, never a guess.

Parcels are published in the county's own format and ride in ``listing.raw["parcel_id"]``.
Erie prints a sale-order code in the parcel slot ("19 NOVEMBER #12"), which is not a
parcel and is kept out.
"""

import logging
import re
from datetime import datetime

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import (
    Listing, ParseOutcome, SourceFetchError,
)

logger = logging.getLogger(__name__)

MAX_LISTS = 10                  # runaway guard on the per-date loop
STOP_AFTER_EMPTY = 2            # consecutive empty lists that end the walk

TS_HEADER = ("case no", "case participants", "attorney", "property address",
             "judgment", "status", "view handbill")
WEBFORMS_HEADER = TS_HEADER[:6]

_CITY_RE = re.compile(r"^(?P<city>.+?)\s*,?\s+(?P<state>[A-Za-z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?$")
_CITY_NOZIP_RE = re.compile(r"^(?P<city>.+?)\s*,\s*(?P<state>[A-Za-z]{2})$")
_PARCEL_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z/ .]{1,30}#\s*:?\s*(?P<val>.*)$")
_AKA_SPLIT_RE = re.compile(r"\s+A/?K/?A\s+", re.I)
_STATUS_RE = re.compile(r"^(?P<word>[A-Za-z][A-Za-z ]*?)\s*(?:\(\s*(?P<arg>[^)]*?)\s*\))?$")
_MONTH_RE = re.compile(r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\b", re.I)

# Status words and what each means. Anything else is a reject.
_ACTIVE = {"active"}
_MOVED = {"postponed", "continued"}                    # the argument is the new sale date
_DEAD = {"cancelled": "cancelled", "canceled": "cancelled", "stayed": "stayed",
         "sold": "sold", "withdrawn": "withdrawn", "dismissed": "dismissed",
         "held": "held", "redeemed": "redeemed", "settled": "settled"}


# ── pure helpers ───────────────────────────────────────────────────────


def sale_options(html: str):
    """``[(value, date, selected)]`` from the sale-date dropdown, or [] when it is gone."""
    soup = BeautifulSoup(html, "html.parser")
    sel = soup.find("select", id=re.compile(r"^(SaleId|ddlSaleDates)$"))
    if sel is None:
        return []
    out = []
    for o in sel.find_all("option"):
        label = normalize.clean_text(o.get_text(" ", strip=True))
        # "Friday, January 15, 2027": the weekday is decoration.
        d = normalize.parse_date(label.split(",", 1)[1] if "," in label else label)
        if d is not None and o.get("value"):
            out.append((o["value"], d, "selected" in o.attrs))
    return out


def _sale_table(soup):
    """The listing table: the one whose first header cell reads "Case No".

    The ``ts`` skin marks its header with <th>; the older WebForms page writes the header
    row with <td>, so the first row's first cell is read either way.
    """
    for t in soup.find_all("table"):
        tr = t.find("tr")
        cell = tr.find(["th", "td"]) if tr is not None else None
        if cell is not None and normalize.clean_text(cell.get_text(" ", strip=True)).lower().startswith("case no"):
            return t
    return None


def table_rows(html: str):
    """``(header, [cell dicts]) `` or ``None`` when the table is gone.

    Each row is ``(cells, href)`` with a cell as its lines joined by newlines. A row that is the
    site's "No listings were found" message is not a row and is returned as ``[]``.
    """
    soup = BeautifulSoup(html, "html.parser")
    table = _sale_table(soup)
    if table is None:
        return None
    trs = table.find_all("tr")
    head = [normalize.clean_text(c.get_text(" ", strip=True))
            for c in trs[0].find_all(["th", "td"], recursive=False)]
    rows = []
    for tr in trs[1:]:
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        if len(tds) == 1 and "no listings" in tds[0].get_text(" ", strip=True).lower():
            continue
        cells = ["\n".join(normalize.clean_text(s) for s in td.stripped_strings) for td in tds]
        href = next((a.get("href") for a in tr.find_all("a") if a.get("href")), "")
        rows.append((cells, href))
    return head, rows


def split_address(cell: str):
    """``(street, city, state, zip, extras)`` from the address cell's lines.

    ``extras`` carries the AKA text, the municipality and the parcel text for ``raw``.
    Missing pieces come back empty; nothing is invented.
    """
    lines = [ln for ln in (normalize.clean_text(x) for x in cell.split("\n")) if ln]
    extras = {}
    if not lines:
        return "", "", "", "", extras
    street = lines[0]
    m = _AKA_SPLIT_RE.search(street)
    if m:
        extras["aka"] = street[m.end():].strip()
        street = street[:m.start()].strip()
    city = state = zipcode = ""
    muni = []
    for ln in lines[1:]:
        pm = _PARCEL_LINE_RE.match(ln)
        if pm:
            extras["parcel_text"] = pm.group("val").strip()
            continue
        if re.match(r"^(A/?K/?A)\b", ln, re.I):
            extras["aka"] = re.sub(r"^A/?K/?A\s*:?\s*", "", ln, flags=re.I).strip()
            continue
        if not city:
            cm = _CITY_RE.match(ln)
            if cm:
                city, state, zipcode = cm.group("city").strip(" ,"), cm.group("state").upper(), cm.group("zip")
                continue
            cm = _CITY_NOZIP_RE.match(ln)
            if cm:
                city, state = cm.group("city").strip(" ,"), cm.group("state").upper()
                continue
        muni.append(ln)
    if muni:
        extras["municipality"] = muni[-1]
    return street, city, state, zipcode, extras


def clean_parcel(text: str) -> str:
    """The county parcel number, or "" when the slot holds something else (Erie's sale code)."""
    t = normalize.clean_text(text)
    if not t or _MONTH_RE.search(t):
        return ""
    # Two parcels sold together ("05-06-114  05-06-114B"): the first is the lookup key.
    first = re.split(r"\s{2,}|\s*[&;]\s*", (text or "").strip())[0]
    return normalize.clean_text(first)


def parse_status(cell: str):
    """``(word, argument_text)`` in lower case, or ``("", "")`` when it does not read."""
    t = normalize.clean_text(cell.replace("\n", " "))
    m = _STATUS_RE.match(t)
    if not m:
        return "", ""
    return m.group("word").strip().lower(), (m.group("arg") or "").strip()


def _is_status(v: str) -> bool:
    return bool(parse_status(v)[0])


# ── the firm ───────────────────────────────────────────────────────────


class CountySuite:
    """One county's CountySuite sale listing. ``skin`` is ``"ts"`` or ``"webforms"``."""

    def __init__(self, spec, counties, county: str, *, skin: str = "ts", state: str = "PA"):
        if skin not in ("ts", "webforms"):
            raise ValueError(f"unknown CountySuite skin {skin!r}")
        self.spec = spec
        self.counties = counties
        self.county = counties.canonical(county) or county
        self.skin = skin
        self.state = state
        self.expected_header = TS_HEADER if skin == "ts" else WEBFORMS_HEADER
        self.validators = {
            "property address": lambda v: shape.looks_like_street(v.split("\n")[0]),
            "status": _is_status,
            "judgment": shape.is_money,
        }

    @classmethod
    def for_county(cls, spec, counties, cfg: dict):
        return cls(spec, counties, cfg["county"], skin=cfg.get("skin", "ts"),
                   state=cfg.get("state", "PA"))

    # ── fetch ──

    def _wanted(self, options, ctx):
        """Sale dates on or after the lead window, oldest first."""
        seen, out = set(), []
        for value, d, _sel in sorted(options, key=lambda o: o[1]):
            if d >= ctx.window_start and value not in seen:
                seen.add(value)
                out.append((value, d))
        return out

    def fetch(self, ctx):
        key = self.spec.key
        index = transports.get_html(ctx, key, self.spec.common_url, seq=0)
        index.request["role"] = "index"
        options = sale_options(index.text)
        if not options:
            raise SourceFetchError(
                f"{self.spec.common_url}: no sale-date dropdown on the page (site down or changed)")
        docs = [index]
        empties = 0
        for n, (value, d) in enumerate(self._wanted(options, ctx)[:MAX_LISTS], start=1):
            doc = self._fetch_list(ctx, index, value, n)
            doc.request.update({"result_page": 1, "role": "sale", "sale_id": value,
                                "sale_date": d.isoformat()})
            docs.append(doc)
            got = table_rows(doc.text)
            if got is not None and not got[1]:
                empties += 1
                if empties >= STOP_AFTER_EMPTY:
                    break
            else:
                empties = 0
        return docs

    def _fetch_list(self, ctx, index, value, seq):
        key = self.spec.key
        if self.skin == "ts":
            url = index.url.rstrip("/") + "/SaleListingDetails"
            return ctx.http.get(key, url, seq=seq, params={
                "activeOnly": "false", "crierSort": "true", "id": value,
                "searchAllSales": "false", "searchText": ""})
        soup = BeautifulSoup(index.text, "html.parser")
        form = dict(transports.hidden_inputs(index.text))
        for inp in soup.find_all("input"):
            if inp.get("type") == "text" and inp.get("name"):
                form[inp["name"]] = ""
        for sel in soup.find_all("select"):
            if sel.get("name") and not re.search(r"SaleDates", sel.get("id") or ""):
                opt = next((o for o in sel.find_all("option") if "selected" in o.attrs),
                           sel.find("option"))
                if opt is not None:
                    form[sel["name"]] = opt.get("value", "")
        form["ddlSaleDates"] = value
        btn = soup.find("input", attrs={"name": "btnShowCases"})
        form["btnShowCases"] = (btn.get("value") if btn is not None else "") or "Show Sale Cases"
        return ctx.http.post(key, index.url, seq=seq, data=form)

    # ── parse ──

    def parse(self, docs, ctx) -> ParseOutcome:
        out = ParseOutcome(source=self.spec.key)
        sales = [d for d in docs if d.request.get("role") == "sale"]
        if not sales:
            out.shape_errors.append("no sale list was fetched (the dropdown held no date on or "
                                    "after the lead window, or the fetch ended early)")
            return out
        fetched = {d.request["sale_date"] for d in sales}

        aligned, header = [], None
        for doc in sales:
            got = table_rows(doc.text)
            if got is None:
                out.shape_errors.append(
                    f"the sale table is gone from the {doc.request.get('sale_date')} list")
                return out
            head, rows = got
            h = shape.normalize_header(head)
            if header is None:
                header = h
                out.header_seen = list(h)
            elif h != header:
                out.shape_errors.append(
                    f"the {doc.request.get('sale_date')} list has a different header from the first")
                return out
            for i, (cells, href) in enumerate(rows):
                out.rows_seen += 1
                row, err = shape.align_row(cells, header)
                if row is None:
                    adapters.reject(out, "SHAPE_MISMATCH", err, sha=doc.sha256, index=i,
                                    raw={"cells": cells})
                    continue
                aligned.append((doc, i, row, href))

        out.shape_errors.extend(shape.check(
            [r for _d, _i, r, _h in aligned], header, self.expected_header, self.validators))
        if out.shape_errors:
            return out

        built = []
        for doc, i, row, href in aligned:
            listing, code, detail = self._to_listing(row, href, doc, i, fetched)
            if listing is None:
                adapters.reject(out, code, detail, sha=doc.sha256, index=i, raw=row)
            else:
                built.append((doc, listing))
        # A case relisted on the same date can show both a dead row and a live one; the live one
        # is offered first so the duplicate collapse can never keep the dead one.
        built.sort(key=lambda p: bool(p[1].filter_reason))
        seen = set()
        for doc, listing in built:
            adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
        return out

    def _to_listing(self, row, href, doc, index, fetched):
        sale_date = normalize.parse_date(doc.request.get("sale_date", ""))
        if sale_date is None:
            return None, "NO_SALE_DATE", "the list carries no sale date"

        street, city, state, zipcode, extras = split_address(row.get("property address", ""))
        if state and state != self.state:
            return None, "WRONG_STATE", f"state reads {state!r}"
        street, unit = normalize.extract_unit(street)
        if not street:
            return None, "NO_STREET", f"no street in {row.get('property address', '')!r}"

        word, arg = parse_status(row.get("status", ""))
        filter_reason, warnings = "", []
        if word in _ACTIVE:
            pass
        elif word in _DEAD:
            filter_reason = f"the sheriff's list marks this sale {_DEAD[word]}" + (f" ({arg})" if arg else "")
        elif word in _MOVED:
            moved = normalize.parse_date(arg)
            if moved is None:
                filter_reason = f"the sheriff's list marks this sale {word} with no new date"
            elif moved == sale_date:
                pass
            elif moved.isoformat() in fetched:
                filter_reason = f"{word} to {moved:%m-%d-%Y}; listed on that sale date"
            else:
                warnings.append(f"{word} from {sale_date:%m-%d-%Y}; that list was not fetched")
                sale_date = moved
        else:
            return None, "SHAPE_MISMATCH", f"unknown status {row.get('status', '')!r}"

        case = " ".join(row.get("case no", "").split("\n")).strip()
        raw = dict(row)
        raw["sale_id"] = doc.request.get("sale_id", "")
        raw.update({k: v for k, v in extras.items() if k != "parcel_text"})
        parcel = clean_parcel(extras.get("parcel_text", ""))
        if parcel:
            raw["parcel_id"] = parcel
        elif extras.get("parcel_text"):
            raw["listing_code"] = extras["parcel_text"]
        if extras.get("parcel_text") and parcel and parcel != extras["parcel_text"].strip():
            raw["parcel_all"] = extras["parcel_text"]

        url = ""
        if href:
            url = href if href.startswith("http") else self._origin(doc.url) + href
        return Listing(
            source=self.spec.key, snapshot_sha=doc.sha256, row_index=index,
            county=self.county, sale_date=sale_date,
            sale_date_raw=doc.request.get("sale_date", ""), street=street, unit=unit,
            city=city, state=state or self.state, zip=zipcode, case_number=case,
            listing_url=url, raw=raw, warnings=warnings, filter_reason=filter_reason,
        ), "", ""

    @staticmethod
    def _origin(url: str) -> str:
        m = re.match(r"^(https?://[^/]+)", url or "")
        return m.group(1) if m else ""
