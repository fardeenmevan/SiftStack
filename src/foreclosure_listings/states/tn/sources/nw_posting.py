"""Nationwide Posting Services -- Tennessee foreclosure sale postings.

The page is a jQuery DataTable that starts empty and is filled by one AJAX
call: ``POST /Public/getAuctions`` with the search form serialized. That
endpoint answers plain JSON to a plain POST -- no cookie, no antiforgery token
-- so the browser is not needed at all. Verified 2026-10-03: ``State=TN`` with
every other field blank returns all 120 Tennessee postings in one response.

Each record is already split into Street / City / County / State / Zip, the
most structured address of any Tennessee source. Two fields carry HTML:

- ``View`` is an anchor to the posting's own notice document
  (``/documents/posting/<id>`` or ``/documents/ad/<id>/pdf``). That is the only
  per-listing URL the site has, so it becomes the Notes link.
- ``NewSaledate`` is empty, or a ``<span class="postponed">`` around the
  postponed date. When present it is the date the sale will actually happen;
  ``OriginalSaledate`` keeps the first one.
"""

import json
import logging
import re

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "nw_posting")

SITE = "https://nwpostingservices.com"
API = f"{SITE}/Public/getAuctions"

EXPECTED_FIELDS = ("View", "Street", "City", "County", "State", "Zip",
                   "OriginalSaledate", "NewSaledate")

VALIDATORS = {
    "County": is_county,
    "State": shape.is_state_code,
    "Zip": shape.is_zip5,
    "Street": shape.looks_like_street,
    "OriginalSaledate": shape.is_date,
}

_HREF_RE = re.compile(r"""href\s*=\s*['"]([^'"]+)['"]""", re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _records(doc):
    """The JSON list from one response. Pure."""
    try:
        payload = json.loads(doc.text)
    except ValueError as exc:
        raise SourceFetchError(f"getAuctions returned non-JSON: {exc}") from exc
    if not isinstance(payload, list):
        raise SourceFetchError(
            f"getAuctions returned a {type(payload).__name__}, expected a list")
    return payload


def _strip_tags(text) -> str:
    return normalize.clean_text(_TAG_RE.sub(" ", str(text or "")))


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    form = {"SaleDateFrom": "", "SaleDateTo": "", "State": ctx.state,
            "County": "", "ZipCode": ""}
    doc = ctx.http.post(SPEC.key, API, data=form, seq=0, kind="json",
                        headers={"X-Requested-With": "XMLHttpRequest"})
    _records(doc)   # fail the fetch, not the parse, on a non-JSON answer
    doc.request["result_page"] = 1
    return [doc]


# ── parse (pure) ───────────────────────────────────────────────────────


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out.shape_errors.append("no getAuctions response was fetched")
        return out
    try:
        rows = _records(doc)
    except SourceFetchError as exc:
        out.shape_errors.append(str(exc))
        return out

    out.rows_seen = len(rows)
    out.declared_total = len(rows)
    out.header_seen = sorted(rows[0].keys()) if rows else []
    if not rows:
        return out

    for field in EXPECTED_FIELDS:
        missing = sum(1 for r in rows if field not in r)
        if missing > len(rows) * shape.VALUE_FAIL_THRESHOLD:
            out.shape_errors.append(f"{missing} of {len(rows)} records have no {field!r} field")
    if out.shape_errors:
        return out

    flat = [{k: _strip_tags(r.get(k)) for k in VALIDATORS} for r in rows]
    out.shape_errors.extend(shape.check_values(flat, VALIDATORS))
    if out.shape_errors:
        return out

    seen = set()
    for i, r in enumerate(rows):
        listing, code, detail = _to_listing(r, doc.sha256, i)
        if listing is None:
            adapters.reject(out, code, detail, sha=doc.sha256, index=i,
                            raw={k: _strip_tags(v) for k, v in r.items()})
            continue
        adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    return out


def _to_listing(r: dict, sha: str, index: int):
    state = _strip_tags(r.get("State")).upper()
    if state and state != SPEC.state:
        return None, "WRONG_STATE", f"State is {state!r}"

    original_raw = _strip_tags(r.get("OriginalSaledate"))
    moved_raw = _strip_tags(r.get("NewSaledate"))
    raw_date = moved_raw or original_raw
    if not raw_date:
        return None, "NO_SALE_DATE", "both sale date fields are empty"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    street, unit = normalize.extract_unit(_strip_tags(r.get("Street")))
    if not street:
        return None, "NO_STREET", "Street is empty"

    warnings = []
    if moved_raw:
        warnings.append(f"postponed from {original_raw}")

    m = _HREF_RE.search(str(r.get("View") or ""))
    href = m.group(1) if m else ""
    url = f"{SITE}{href}" if href.startswith("/") else href

    county = _strip_tags(r.get("County"))
    return Listing(
        source=SPEC.key,
        snapshot_sha=sha,
        row_index=index,
        county=canonical(county) or county,
        sale_date=sale_date,
        sale_date_raw=raw_date,
        street=street,
        unit=unit,
        city=_strip_tags(r.get("City")),
        state=state or SPEC.state,
        zip=normalize.zip5(_strip_tags(r.get("Zip"))),
        case_number="",   # the site publishes no file or case number
        listing_url=url,
        raw={k: _strip_tags(v) for k, v in r.items() if k != "View"} | {"document": href},
        warnings=warnings,
    ), "", ""
