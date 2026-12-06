"""Northampton County Sheriff -- the county's own JSON API behind the sale-date page.

``SheriffSale.html`` is a knockout.js shell; its script (``Scripts/sheriffsale.js``) calls
``api/Dates/GetThisYearDates/<MM-DD-YYYY>`` (the sale dates) and
``api/Listings/GetSelListing/<YYYY-MM-DD>`` (the properties for one date), both public GETs. A
listing row carries DocketNumber, CaseTitle, AttorneyName, ParcelNumber (URL-encoded), SaleAddress
(street only), Town (the municipality), Disposition, TextMonth (the date a CONTINUED TO row moved to)
and DebtAmount. No ZIP is published and the city is the municipality (``raw["city_source"]``).

Disposition: CURRENT and CONTINUED FROM are on this date's list and ship; STAYED and SOLD ... are
filtered; CONTINUED TO is filtered when the target date's list is also fetched (the property is
listed there as CONTINUED FROM), otherwise it ships with the target date.

**TLS.** web.northamptoncounty.org sends only its leaf certificate (the Entrust intermediate is
omitted). The intermediate is downloaded from the CA's repository (the URL inside the leaf
certificate), pinned by SHA-256 and trusted for this host only; verification stays on.
"""

import json
import re
from datetime import date as _date
from urllib.parse import unquote

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _b_common

SPEC = next(s for s in SOURCES if s.key == "northampton_sheriff")
BASE = "https://web.northamptoncounty.org/SheriffSale/"
AIA_URL = "http://crt.sectigo.com/EntrustDVTLSIssuingRSACA2.crt"
AIA_SHA256 = "ec37df849995a53089c98bd12ecac77406a2b41478779e5cb82c5f166e7df83c"

# ASP.NET Web API content-negotiates: the transport's default "Accept: text/html" gets XML back.
JSON = {"Accept": "application/json"}

_ALIAS_RE = re.compile(r"\s*,?\s*A/?K/?A\.?\s+", re.I)

REQUIRED_KEYS = ("DocketNumber", "CaseTitle", "SaleAddress", "Town", "Disposition", "ParcelNumber",
                 "TextMonth", "DebtAmount")


def fetch(ctx):
    _b_common.mount_pinned_intermediate(ctx.http.session, "https://web.northamptoncounty.org/",
                                        AIA_URL, AIA_SHA256)
    today = _date.fromisoformat(ctx.run_date)
    since = today.replace(year=today.year - 1).strftime("%m-%d-%Y")
    dates_doc = ctx.http.get(SPEC.key, f"{BASE}api/Dates/GetThisYearDates/{since}", kind="json", seq=0, headers=JSON)
    try:
        dates = json.loads(dates_doc.text.lstrip("Feff"))
    except ValueError as exc:
        raise SourceFetchError("the Northampton date list is not JSON") from exc
    wanted = sorted({d["SaleDate"][:10] for d in dates if d.get("SaleDate")
                     and _date.fromisoformat(d["SaleDate"][:10]) >= today})
    if not wanted:
        raise SourceFetchError("the Northampton date list has no sale on or after today")
    docs = [dates_doc]
    for n, d in enumerate(wanted, start=1):
        doc = ctx.http.get(SPEC.key, f"{BASE}api/Listings/GetSelListing/{d}", kind="json", seq=n, headers=JSON)
        doc.request.update({"result_page": 1, "sale_date": d})
        docs.append(doc)
    return docs


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pages = [d for d in docs if d.request.get("result_page")]
    if not pages:
        out.shape_errors.append("no listing page was fetched")
        return out
    out.header_seen = list(REQUIRED_KEYS)
    fetched = {d.request["sale_date"] for d in pages}
    rows = []
    for d in pages:
        try:
            data = json.loads(d.text.lstrip("Feff"))
        except ValueError:
            out.shape_errors.append(f"{d.url} is not JSON")
            return out
        if not isinstance(data, list):
            out.shape_errors.append(f"{d.url} is not a list")
            return out
        for i, item in enumerate(data):
            rows.append((d, i, item))
    missing = sorted({k for _d, _i, it in rows for k in REQUIRED_KEYS if k not in it})
    if missing:
        out.shape_errors.append(f"listing records no longer carry: {missing}")
        return out
    out.rows_seen = len(rows)
    out.declared_total = len(rows)
    out.shape_errors.extend(shape.check_values(
        [{"address": (it.get("SaleAddress") or "")} for _d, _i, it in rows],
        {"address": shape.looks_like_street}))
    if out.shape_errors:
        return out
    seen, unknown = set(), set()
    for d, i, it in rows:
        raw = {k: it.get(k) for k in REQUIRED_KEYS}
        page_date = d.request["sale_date"]
        sale_date = normalize.parse_date(page_date)
        street = normalize.clean_text(it.get("SaleAddress") or "")
        parts = [p.strip(" ,") for p in _ALIAS_RE.split(street) if p.strip(" ,")]
        numbered = next((p for p in parts if re.match(r"^\d", p)), None)
        no_number = numbered is None
        street = numbered or (parts[0] if parts else "")
        street, unit = normalize.extract_unit(street)
        if not street:
            adapters.reject(out, "NO_STREET", f"no street in {it.get('SaleAddress')!r}",
                            sha=d.sha256, index=i, raw=raw)
            continue
        parcel = normalize.clean_text(unquote(it.get("ParcelNumber") or "").replace("&nbsp;", " "))
        li = Listing(
            source=SPEC.key, snapshot_sha=d.sha256, row_index=i, county="Northampton",
            sale_date=sale_date, sale_date_raw=page_date, street=street, unit=unit,
            city=_b_common.muni_city(it.get("Town") or ""), state="PA", zip="",
            case_number=it.get("DocketNumber") or "", raw=dict(raw, city_source="municipality"))
        li.raw["parcel_id"] = parcel
        disp = (it.get("Disposition") or "").strip().upper()
        if no_number:
            # A street with no house number (a lot) cannot be skip traced: a decision, not a parse failure.
            li.filter_reason = f"no house number published ({it.get('SaleAddress')!r})"
        elif disp in ("CURRENT", "CONTINUED FROM"):
            pass
        elif disp == "CONTINUED TO":
            target = (it.get("TextMonth") or "")[:10]
            if target in fetched:
                li.filter_reason = f"continued to {target} (listed on that date's page)"
            elif normalize.parse_date(target):
                li.sale_date, li.sale_date_raw = normalize.parse_date(target), target
                li.warnings.append(f"continued from {page_date}")
            else:
                li.filter_reason = "continued to an unreadable date"
        elif _b_common.is_dead_status(disp):
            li.filter_reason = f"the sheriff lists this sale as {disp.lower()}"
        else:
            unknown.add(disp)
            li.filter_reason = f"disposition {disp!r} is not recognised as an active sale"
        adapters.emit(out, li, ctx, seen, sha=d.sha256)
    if unknown:
        out.notes.append("unrecognised disposition(s), filtered: " + ", ".join(sorted(unknown)))
    return out
