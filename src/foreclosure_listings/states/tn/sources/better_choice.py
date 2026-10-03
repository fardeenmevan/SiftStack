"""Better Choice Notices -- Tennessee foreclosure notices.

A React single-page app over a public JSON API at
``api.betterchoicenotices.com/api`` (the base URL is a constant in the site's
own bundle). No key, no cookie. Verified 2026-10-03:

- ``/states/`` maps state codes to ids (Tennessee is 44). The id is looked up
  each run rather than hard-coded.
- ``/notices/?stateId=..&searchFromDate=D&searchToDate=D`` returns the notices
  still RUNNING on date D. With D = today that is every live Tennessee notice
  (403); ``searchToDate`` changes nothing once ``searchFromDate`` is today,
  while an older ``searchFromDate`` pulls in thousands of finished ones. Every
  row repeats the total as ``row_count``, which the fetch asserts against.
- ``page_size`` up to at least 1,000 is honoured; pages of 200 are used so a
  growing list still paginates with a proof of completeness.

It is a posting platform, not a firm, and mostly an aggregator: every notice
names its law firm (``customer_name``), and Rubin Lublin, RAS, LOGS, Aldridge
Pite and Brock & Scott are 98% of the Tennessee volume. The cross-source merge
is what turns that overlap into one row per house.

Three things about the data change what ships:

**A postponement is a new notice.** It gets its own ``id`` but keeps the
original's ``bcns_id``, so a sale moved once is two live rows -- the original
with the old date and the postponement with ``postponed_sale_date``. The newest
``submitted`` per ``bcns_id`` is the current state of that sale; the older ones
are recorded as within-source duplicates rather than shipped with a stale date.

**Some notices cover several houses.** A portfolio foreclosure lists every
property in one address field ("100 FIRST AVE, 200 SECOND AVE, 300 THIRD ST,
MEMPHIS, TN 38114"). Each house is its own owner and its own lead, so the
notice becomes one row per street, sharing the trailing city/state/ZIP. Rows
are counted per house, so the accounting identity still holds.

**A third of the addresses are a bare street** ("100 EXAMPLE DR") with no
city or ZIP. The county is always present, which is what Smarty needs to
resolve them; without Smarty those rows are held in ``_needs_review.csv``.
"""

import json
import logging
import re

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import canonical, is_county

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "better_choice")

API = "https://api.betterchoicenotices.com/api"
SITE = "https://www.betterchoicenotices.com"
PAGE_SIZE = 200

EXPECTED_FIELDS = ("id", "county_name", "state_code", "property_address",
                   "sale_date", "postponed_sale_date", "law_firm_case_number",
                   "bcns_id", "cancelled", "customer_name", "status_name",
                   "submitted", "row_count")

KNOWN_STATUSES = {"Active", "Scheduled"}

VALIDATORS = {
    "county_name": is_county,
    "property_address": shape.looks_like_street,
    "sale_date": shape.is_date,
}

# A comma-separated chunk that is a street line: a house number, then a word.
_STREET_CHUNK_RE = re.compile(r"^\d+[A-Za-z]?\s+[A-Za-z0-9]")


def _rows(doc):
    """The notice list from one response. Pure."""
    try:
        payload = json.loads(doc.text)
    except ValueError as exc:
        raise SourceFetchError(f"/notices/ returned non-JSON: {exc}") from exc
    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
        return payload["results"]
    if not isinstance(payload, list):
        raise SourceFetchError(f"/notices/ returned a {type(payload).__name__}")
    return payload


def split_portfolio(address: str) -> list:
    """One address string -> one or more ``(street, city, state, zip)``.

    A single-property address goes through ``split_address_block`` unchanged.
    A portfolio notice (two or more comma chunks that each start with a house
    number) is split into one tuple per street, all sharing the lastline that
    follows the final street. A truncated portfolio with no lastline yields
    streets with no city or ZIP, which Smarty resolves from the county.
    """
    text = normalize.clean_text(address)
    chunks = [c.strip() for c in text.split(",")]
    street_idx = [i for i, c in enumerate(chunks) if _STREET_CHUNK_RE.match(c)]
    if len(street_idx) < 2 or street_idx != list(range(len(street_idx))):
        return [normalize.split_address_block(text)]

    streets = [chunks[i] for i in street_idx]
    tail = ", ".join(c for c in chunks[len(streets):] if c)
    if tail:
        _s, city, state, zipcode = normalize.split_address_block(f"{streets[-1]}, {tail}")
    else:
        city = state = zipcode = ""
    return [(s, city, state, zipcode) for s in streets]


# ── fetch ──────────────────────────────────────────────────────────────


def fetch(ctx):
    key = SPEC.key
    states_doc = ctx.http.get(key, f"{API}/states/", seq=0, kind="json")
    try:
        states = json.loads(states_doc.text)
    except ValueError as exc:
        raise SourceFetchError(f"/states/ returned non-JSON: {exc}") from exc
    match = [s for s in states if (s.get("state_code") or "").upper() == ctx.state]
    if not match:
        raise SourceFetchError(f"/states/ does not list {ctx.state}")
    state_id = match[0]["id"]

    docs, seen, total, page = [states_doc], set(), None, 0
    while page < ctx.max_pages:
        page += 1
        params = {"stateId": state_id, "page": page, "page_size": PAGE_SIZE,
                  "searchFromDate": ctx.run_date, "searchToDate": ctx.run_date}
        doc = ctx.http.get(key, f"{API}/notices/", params=params, seq=page, kind="json")
        rows = _rows(doc)
        doc.request["result_page"] = page
        docs.append(doc)
        if not rows:
            break
        if total is None:
            total = rows[0].get("row_count")
        seen.update(r.get("id") for r in rows)
        if total is not None and len(seen) >= total:
            break
        if len(rows) < PAGE_SIZE:
            break

    if total is None:
        if seen:
            raise SourceFetchError("notices carry no row_count, so there is no way to "
                                   "prove the pull is complete")
        return docs
    if len(seen) < total:
        raise SourceFetchError(f"the API declared {total} notices but only {len(seen)} "
                               f"distinct ones were collected over {page} page(s)")
    docs[1].request["declared_total"] = total
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    pages = [d for d in docs if d.request.get("result_page")]
    if not pages:
        out.shape_errors.append("no /notices/ response was fetched")
        return out

    records = {}
    for doc in pages:
        try:
            for r in _rows(doc):
                records.setdefault(r.get("id"), r)
        except SourceFetchError as exc:
            out.shape_errors.append(str(exc))
            return out
    rows = list(records.values())
    sha = pages[0].sha256
    out.header_seen = sorted(rows[0].keys()) if rows else []
    out.declared_total = rows[0].get("row_count") if rows else 0
    if not rows:
        return out

    for field in EXPECTED_FIELDS:
        missing = sum(1 for r in rows if field not in r)
        if missing > len(rows) * shape.VALUE_FAIL_THRESHOLD:
            out.shape_errors.append(f"{missing} of {len(rows)} notices have no {field!r} field")
    if out.shape_errors:
        return out
    flat = [{k: normalize.clean_text(str(r.get(k) or "")) for k in VALIDATORS} for r in rows]
    out.shape_errors.extend(shape.check_values(flat, VALIDATORS))
    if out.shape_errors:
        return out

    # Newest notice per bcns_id is the live state of that sale.
    newest = {}
    for r in rows:
        k = r.get("bcns_id") or f"id:{r.get('id')}"
        if k not in newest or (r.get("submitted") or "") > (newest[k].get("submitted") or ""):
            newest[k] = r
    live_ids = {r.get("id") for r in newest.values()}

    seen, portfolios = set(), 0
    for index, r in enumerate(rows):
        if r.get("id") not in live_ids:
            out.rows_seen += 1
            adapters.reject(out, "DUP_WITHIN_SOURCE",
                            f"notice {r.get('id')} is superseded by a newer notice for the "
                            f"same sale (bcns_id {r.get('bcns_id')})",
                            sha=sha, index=index, raw=_raw(r))
            continue

        parts = split_portfolio(r.get("property_address") or "")
        if len(parts) > 1:
            portfolios += 1
        for street_city in parts:
            out.rows_seen += 1
            listing, code, detail = _to_listing(r, street_city, len(parts), sha, index)
            if listing is None:
                adapters.reject(out, code, detail, sha=sha, index=index, raw=_raw(r))
                continue
            adapters.emit(out, listing, ctx, seen, sha=sha)

    if portfolios:
        out.notes.append(f"{portfolios} portfolio notice(s) split into one row per house")
    return out


def _raw(r: dict) -> dict:
    return {k: ("" if v is None else str(v)) for k, v in r.items() if k != "row_count"}


def _to_listing(r: dict, parts: tuple, n_parts: int, sha: str, index: int):
    street, city, state, zipcode = parts
    code = (r.get("state_code") or "").upper()
    if code and code != SPEC.state:
        return None, "WRONG_STATE", f"state_code is {code!r}"
    if state and state != SPEC.state:
        return None, "WRONG_STATE", f"address resolves to {state!r}"

    raw_date = r.get("postponed_sale_date") or r.get("sale_date") or ""
    if not raw_date:
        return None, "NO_SALE_DATE", "neither sale_date nor postponed_sale_date is set"
    sale_date = normalize.parse_date(raw_date)
    if sale_date is None:
        return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

    street, unit = normalize.extract_unit(street)
    if not street:
        return None, "NO_STREET", f"no street in {r.get('property_address')!r}"

    warnings, reason = [], ""
    if r.get("cancelled"):
        reason = f"Better Choice marks this notice cancelled ({r.get('cancelled')})"
    status = normalize.clean_text(r.get("status_name") or "")
    if status and status not in KNOWN_STATUSES:
        warnings.append(f"unrecognised notice status {status!r}")
    if r.get("postponed_sale_date"):
        warnings.append(f"postponed from {r.get('sale_date')}")
    firm = normalize.clean_text(r.get("customer_name") or "")
    if firm:
        warnings.append(f"foreclosing firm: {firm}")
    if n_parts > 1:
        warnings.append(f"one of {n_parts} properties in a single notice")

    county = r.get("county_name") or ""
    return Listing(
        source=SPEC.key,
        snapshot_sha=sha,
        row_index=index,
        county=canonical(county) or normalize.clean_text(county),
        sale_date=sale_date,
        sale_date_raw=raw_date,
        street=street,
        unit=unit,
        city=city,
        state=state or SPEC.state,
        zip=zipcode,
        case_number=normalize.clean_text(r.get("law_firm_case_number") or ""),
        listing_url=f"{SITE}/notice/{r.get('id')}",
        raw=_raw(r),
        warnings=warnings,
        filter_reason=reason,
    ), "", ""
