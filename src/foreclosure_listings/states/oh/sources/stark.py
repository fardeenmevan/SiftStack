"""Stark County Sheriff -- foreclosure sales (sheriffsales.starkcountyohio.gov).

Stark is the one Ohio county that does not sell on RealAuction. Its own ASP.NET WebForms
site works like this (verified live 2026-12-02):

* ``Foreclosures.aspx`` lists the PENDING sale dates as links, with "No Sale" printed under a
  date the sheriff is not holding one. Completed sales sit beside them and are ignored.
* ``ForeclosureSaleDetails.aspx?SALE_DATE=M/D/YYYY`` lists that date's cases, but **only with
  a session cookie from the list page** (without it the answer is "Session Expired"), and its
  address is cut at 21 characters ("308 VALLEYVIEW AVENU...").
* Each case's **Details** button is a form postback. Posting the list page's own form state
  with that button's name returns the same list with that one case expanded: the full address
  with state and ZIP ("308 VALLEYVIEW AVENUE NW, CANTON, OH 44708"), plus plaintiff, defendant
  and attorney. The same form state works for every button, so one GET per date plus one POST
  per case is the whole fetch (about 30 requests).
* The date page states its own count ("4 Records"), which the parser asserts against.

Parcel numbers are already in the county's dashed shape ("02-15688").
"""

import logging
import re

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.oh import SOURCES

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "stark")
BASE = "https://sheriffsales.starkcountyohio.gov/"
LIST_URL = BASE + "Foreclosures.aspx"
DATE_URL = BASE + "ForeclosureSaleDetails.aspx?SALE_DATE={d}"
PENDING_ID = "_ctl0_ContentPlaceHolder1_dlPendingSales"
SALES_ID = "_ctl0_ContentPlaceHolder1_dlSales"
COUNT_ID = "_ctl0_ContentPlaceHolder1_lblTotalRecordCount"

LABELS = ("case #:", "appraised", "start bid", "high bid", "parcels:", "address:")
_NOT_LIVE = re.compile(r"cancel|postpone|continued|stayed|bankrupt|dismiss|withdrawn", re.I)
_MULTI_PARCEL = re.compile(r"\s*(?:&|;|,)\s*")


# ── pure helpers ───────────────────────────────────────────────────────


def pending_dates(html: str):
    """``[(date_text, no_sale)]`` from the list page's Pending Sales grid, or None. Pure."""
    from bs4 import BeautifulSoup

    table = BeautifulSoup(html or "", "html.parser").find(id=PENDING_ID)
    if table is None:
        return None
    out = []
    for td in table.find_all("td"):
        text = normalize.clean_text(td.get_text(" ", strip=True))
        m = re.match(r"^(\d{1,2}/\d{1,2}/\d{4})", text)
        if m:
            out.append((m.group(1), "no sale" in text.lower()))
    return out


def blocks(html: str):
    """``(case blocks, declared count, sale time, Details button names, form fields)`` or None."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    table = soup.find(id=SALES_ID)
    if table is None:
        return None
    out = []
    # A case's cell is "detailStyle"; the one whose Details button was pressed comes back as
    # "seletedDataStyle" (the site's own spelling), so both are accepted.
    for td in table.find_all("td", class_=lambda c: bool(c) and any(
            x in ("detailStyle", "seletedDataStyle", "selectedDataStyle") for x in c.split())):
        fields = {}
        for span in td.find_all("span", class_="titleStyle"):
            label = normalize.clean_text(span.get_text(" ", strip=True)).lower()
            value = []
            for sib in span.next_siblings:
                if getattr(sib, "name", None) == "span" and "titleStyle" in (sib.get("class") or []):
                    break
                text = sib.get_text(" ", strip=True) if hasattr(sib, "get_text") else str(sib)
                if text.strip():
                    value.append(text.strip())
            fields.setdefault(label, normalize.clean_text(" ".join(value)))
        lines = [normalize.clean_text(x) for x in td.get_text("\n", strip=True).split("\n")]
        out.append({"fields": fields, "lines": [x for x in lines if x]})
    count = None
    rec = soup.find(id=COUNT_ID)
    if rec is not None:
        m = re.search(r"(\d+)", rec.get_text())
        count = int(m.group(1)) if m else None
    header = soup.find(string=re.compile("Foreclosures for sale date"))
    sale_time = ""
    if header:
        m = re.search(r"\sat\s+(\d{1,2}:\d{2}\s*[ap]m)", header, re.I)
        sale_time = m.group(1) if m else ""
    buttons = [i["name"] for i in soup.find_all("input", {"value": "Details"}) if i.get("name")]
    form = {}
    f = soup.find("form")
    if f is not None:
        form = {i["name"]: i.get("value", "") for i in f.find_all("input")
                if i.get("name") and i.get("type") != "submit"}
    return out, count, sale_time, buttons, form


def party_lines(lines):
    """``(plaintiff, defendant)`` from an expanded block's own lines."""
    if "Plaintiff vs. Defendant" not in lines:
        return "", ""
    rest = lines[lines.index("Plaintiff vs. Defendant") + 1:]
    if "vs." not in rest:
        return "", ""
    j = rest.index("vs.")
    defendant = []
    for x in rest[j + 1:]:
        if x.lower().startswith("attorney"):
            break
        defendant.append(x)
    return " ".join(rest[:j]), " ".join(defendant)


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    key = SPEC.key
    docs = []
    lst = ctx.http.get(key, LIST_URL, seq=0)
    lst.request.update({"role": "list"})
    docs.append(lst)
    dates = pending_dates(lst.text)
    if dates is None:
        raise SourceFetchError("Foreclosures.aspx has no Pending Sales grid; the site layout changed")
    seq = 1
    for d_text, no_sale in dates:
        d = normalize.parse_date(d_text)
        if no_sale or d is None or d < ctx.window_start:
            continue
        url = DATE_URL.format(d=d_text)
        page = ctx.http.get(key, url, seq=seq, headers={"Referer": LIST_URL})
        seq += 1
        page.request.update({"role": "date", "date": d_text})
        docs.append(page)
        parsed = blocks(page.text)
        if parsed is None:
            raise SourceFetchError(f"{d_text}: no sales table (session expired or layout changed)")
        _b, count, _t, buttons, form = parsed
        if count is not None and count != len(buttons):
            raise SourceFetchError(
                f"{d_text}: page says {count} record(s) but has {len(buttons)} Details button(s)")
        for n, name in enumerate(buttons):
            data = dict(form)
            data[name] = "Details"
            item = ctx.http.post(key, url, data=data, seq=seq, headers={"Referer": url})
            seq += 1
            item.request.update({"role": "item", "date": d_text, "index": n})
            docs.append(item)
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out
    lst = next((d for d in docs if d.request.get("role") == "list"), None)
    if lst is None or pending_dates(lst.text) is None:
        out.shape_errors.append("the list page has no Pending Sales grid")
        return out

    page_docs = {d.request["date"]: d for d in docs if d.request.get("role") == "date"}
    items = {(d.request["date"], d.request["index"]): d
             for d in docs if d.request.get("role") == "item"}

    rows, declared = [], 0
    for date_text, page in sorted(page_docs.items(), key=lambda kv: kv[1].seq):
        parsed = blocks(page.text)
        if parsed is None:
            out.shape_errors.append(f"{date_text}: no sales table on the date page")
            return out
        bl, count, sale_time, _buttons, _form = parsed
        declared += count or 0
        if count is not None and count != len(bl):
            out.shape_errors.append(f"{date_text}: page says {count} record(s), {len(bl)} read")
            return out
        for n in range(len(bl)):
            doc = items.get((date_text, n))
            if doc is None:
                out.shape_errors.append(f"{date_text}: case {n + 1} has no Details response")
                return out
            expanded = blocks(doc.text)
            if expanded is None or n >= len(expanded[0]):
                out.shape_errors.append(f"{date_text}: case {n + 1} Details response is not the list")
                return out
            blk = expanded[0][n]
            f = blk["fields"]
            plaintiff, defendant = party_lines(blk["lines"])
            rows.append({
                "sale date": date_text, "sale time": sale_time, "case": f.get("case #:", ""),
                "appraised": f.get("appraised", ""), "start bid": f.get("start bid", ""),
                "high bid": f.get("high bid", ""), "parcels": f.get("parcels:", ""),
                "address": f.get("address:", ""), "plaintiff": plaintiff, "defendant": defendant,
                "reason not sold": f.get("*reason not sold:", ""),
                "_sha": doc.sha256, "_text": " ".join(blk["lines"]),
            })
    out.header_seen = sorted(LABELS)
    out.rows_seen = len(rows)
    out.declared_total = declared if page_docs else None

    out.shape_errors.extend(shape.check_values(rows, {
        "case": lambda v: bool(re.search(r"\d", v)),
        "parcels": lambda v: bool(re.search(r"\d", v)),
        "address": lambda v: bool(re.match(r"^\d", v)) and "..." not in v,
        "start bid": shape.is_money,
    }))
    if out.shape_errors:
        return out

    seen = set()
    for index, row in enumerate(rows):
        listing, code, detail = _to_listing(row, index)
        if listing is None:
            adapters.reject(out, code, detail, sha=row["_sha"], index=index, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=row["_sha"])
    return out


def _to_listing(row: dict, index: int):
    sale_date = normalize.parse_date(row["sale date"])
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"sale date {row['sale date']!r}"
    street, city, state, zip5 = normalize.split_address_block(row["address"])
    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", f"no street in {row['address']!r}"
    if state and state != "OH":
        return None, "WRONG_STATE", f"address says {state!r}"
    parcels = row["parcels"].strip()
    first = _MULTI_PARCEL.split(parcels, maxsplit=1)[0].strip()

    reason = ""
    high = row["high bid"].strip()
    if high.replace("*", "").strip().lower() != "not sold" and normalize.parse_money(high):
        reason = f"the sheriff's page shows a high bid of {high}; this sale has already happened"
    elif _NOT_LIVE.search(row["_text"]):
        reason = "the sheriff's page marks this sale cancelled, postponed or stayed"

    return Listing(
        source=SPEC.key,
        snapshot_sha=row["_sha"],
        row_index=index,
        county="Stark",
        sale_date=sale_date,
        sale_date_raw=row["sale date"],
        street=street,
        unit=unit,
        city=city.title() if city and city == city.upper() else city,
        state="OH",
        zip=zip5,
        case_number=row["case"],
        opening_bid=normalize.parse_money(row["start bid"]),
        sale_time=row["sale time"],
        place_of_sale="Stark County Sheriff",
        listing_url=LIST_URL,
        raw={"parcel_id": first, "parcels_all": parcels, "appraised_value": row["appraised"],
             "plaintiff": row["plaintiff"], "defendant": row["defendant"],
             "reason_not_sold": row["reason not sold"]},
        filter_reason=reason,
    ), "", ""
