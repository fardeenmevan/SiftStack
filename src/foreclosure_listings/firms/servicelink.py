"""ServiceLink Auction -- foreclosure sale listings, any state.

The public page is a JavaScript application with nothing in its HTML and no
per-listing URLs in its sitemap, but underneath it is a plain JSON API that
needs **no authentication, no cookies and no headers at all** -- a bare GET
with no User-Agent returns the same 200. Verified 2026-09-22. The state is a
query parameter, so one implementation serves every state pack.

It is also an AGGREGATOR. Its records name the foreclosing firm and cover many
of them (14 firms in the Alabama pull), so this source is what actually
exercises the cross-source merge. Its addresses are complete on every row --
street, city, state, ZIP and county -- which is why it outranks most packs on
trust.

Three parameter behaviours had to be measured, because each fails silently:

**The end date alone cuts the result set almost by a third.** The captured
browser request carried ``AuctionEndDate=12-31-2026`` and returned 65 AL
listings; without it the same query returns 92. That end date is the website's
own default, not a requirement.

**``AuctionStartDate`` and ``AuctionEndDate`` only work as a PAIR.** Either one
alone is accepted and ignored -- start=9-28 by itself still returns sales from
09-16. Only both together filter. That is what makes windowing possible at all.

**``limit`` caps at exactly 100 and NO pagination parameter works.** 101
returns HTTP 400, and ``pageNum``, ``pageSize``, ``offset``, ``skip``,
``from``, ``start``, ``page`` and ``pageNumber`` were each tried against a
10-row page: every one returned the identical first ten records. So a naive
page loop would silently re-read page one forever. When the declared count
exceeds what one call can carry, the pull is partitioned into date windows and
the union is asserted against the declared total. Tennessee is the first state
to need it: 128 listings on 2026-10-03.
"""

import json
import logging
from datetime import timedelta

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError

logger = logging.getLogger(__name__)

API = "https://www.servicelinkauction.com/api/listingsvc/v1/listings"

# The server rejects 101. Anything larger is a 400, not a truncation.
MAX_LIMIT = 100

# Kept verbatim from the captured request rather than narrowed to single
# family: the buy box is applied downstream, and quietly dropping property
# types here would make this source disagree with the others for no visible
# reason.
PROPERTY_TYPES = ("Single Family Home,Manufactured,Mobile,Condo,Town House,"
                  "Studio,Co-op,Multi Family,Duplex,Commercial,Retail,Office,"
                  "Industrial,Mixed Use")

PROGRAM = "Foreclosure Sale"

# The website's own status vocabulary. "Active" and "Active - Postponed" are
# live; the rest are sales that have already gone or been called off. Matching
# on the "Active" prefix rather than an exact list means a new Active variant
# is not mistaken for a dead one.
KNOWN_STATUSES = {
    "Active", "Active - Postponed", "Cancelled",
    "Auctioned - Reverted to Beneficiary",
}

# foreclosureAttorneyReference (the case number) is not required: MA records
# started arriving without it on 2026-10-25, and a blank case number still
# ships a usable lead.
EXPECTED_FIELDS = ("foreclosureSaleDate", "foreclosureSaleStatusWebsite",
                   "propertyInfo", "canonicalUrl")
EXPECTED_PROPERTY_FIELDS = ("address", "city", "state", "postalCode", "county")

WINDOW_DAYS = 30


def _count_and_rows(doc):
    """``(declared_total, rows)`` from one response body. Pure."""
    try:
        payload = json.loads(doc.text)
    except ValueError as exc:
        raise SourceFetchError(f"the listings API returned non-JSON: {exc}") from exc
    if not isinstance(payload, dict) or "data" not in payload:
        raise SourceFetchError(
            f"the listings API response has no 'data' key; got {list(payload)[:6]}")
    return payload.get("searchResultCount"), payload.get("data") or []


class ServiceLink:
    """Bound to one state's spec and county list."""

    def __init__(self, spec, counties):
        self.spec = spec
        self.state = spec.state.upper()
        self.counties = counties
        self.validators = {
            "county": counties.is_county,
            "state": shape.is_state_code,
            "zip": shape.is_zip5,
            "street": shape.looks_like_street,
        }

    def _params(self, *, limit=MAX_LIMIT, start=None, end=None) -> dict:
        p = {"state": self.state, "limit": str(limit), "propertyType": PROPERTY_TYPES,
             "listingProgramWebsite": PROGRAM, "sortByEndingSoonest": "true"}
        if start and end:
            p["AuctionStartDate"] = f"{start.month}-{start.day}-{start.year}"
            p["AuctionEndDate"] = f"{end.month}-{end.day}-{end.year}"
        return p

    # ── fetch ──────────────────────────────────────────────────────────

    def fetch(self, ctx):
        key = self.spec.key
        first = ctx.http.get(key, API, params=self._params(), seq=0, kind="json")
        total, rows = _count_and_rows(first)
        first.request["result_page"] = 1
        first.request["declared_total"] = total

        if total is None:
            raise SourceFetchError("the response carries no searchResultCount, so "
                                   "there is no way to prove the pull is complete")
        if len(rows) >= total:
            return [first]

        # More listings than one call can carry. Partition by date window --
        # the only filter this API honours -- and prove the union covers the
        # declared total rather than assuming it does.
        logger.info("%s: %d listings exceed the %d-row cap; partitioning by date",
                    key, total, MAX_LIMIT)

        dates = [normalize.parse_date((r.get("foreclosureSaleDate") or "")[:10])
                 for r in rows]
        earliest = min([d for d in dates if d] or [ctx.window_start])
        cursor = earliest - timedelta(days=1)
        horizon = ctx.window_start + timedelta(days=730)

        docs, seen, seq = [first], set(), 1
        for r in rows:
            seen.add(r.get("listingId"))

        while cursor < horizon and len(seen) < total and seq < ctx.max_pages:
            window_end = cursor + timedelta(days=WINDOW_DAYS)
            doc = ctx.http.get(key, API,
                               params=self._params(start=cursor, end=window_end),
                               seq=seq, kind="json")
            w_total, w_rows = _count_and_rows(doc)
            if w_total is not None and w_total > MAX_LIMIT:
                raise SourceFetchError(
                    f"the window {cursor}..{window_end} holds {w_total} listings, "
                    f"more than the {MAX_LIMIT}-row cap; narrow WINDOW_DAYS"
                )
            doc.request["result_page"] = seq + 1
            doc.request["window"] = [str(cursor), str(window_end)]
            docs.append(doc)
            for r in w_rows:
                seen.add(r.get("listingId"))
            cursor, seq = window_end, seq + 1

        if len(seen) < total:
            raise SourceFetchError(
                f"the API declared {total} listings but only {len(seen)} distinct "
                f"ones were collected across {len(docs)} window(s)"
            )
        return docs

    # ── parse (pure) ───────────────────────────────────────────────────

    def parse(self, docs, ctx) -> ParseOutcome:
        out = ParseOutcome(source=self.spec.key)
        pages = [d for d in docs if d.request.get("result_page")]
        if not pages:
            out.shape_errors.append("no API response was fetched")
            return out

        records, declared = {}, None
        for doc in pages:
            try:
                total, rows = _count_and_rows(doc)
            except SourceFetchError as exc:
                out.shape_errors.append(str(exc))
                return out
            if declared is None:
                declared = total
            for r in rows:
                # Keyed by listing id: date windows overlap by construction,
                # and a listing seen twice is one listing.
                records.setdefault(r.get("listingId") or f"_{len(records)}", r)

        rows = list(records.values())
        out.rows_seen = len(rows)
        out.declared_total = declared
        out.header_seen = sorted(rows[0].keys()) if rows else []

        if not rows:
            return out

        # The shape contract for a JSON source is the field set, checked on the
        # records rather than on one sample, so a field that disappears from
        # most rows is caught even if the first row still has it.
        for field in EXPECTED_FIELDS:
            missing = sum(1 for r in rows if field not in r)
            if missing > len(rows) * shape.VALUE_FAIL_THRESHOLD:
                out.shape_errors.append(
                    f"{missing} of {len(rows)} records have no {field!r} field")
        for field in EXPECTED_PROPERTY_FIELDS:
            missing = sum(1 for r in rows if not (r.get("propertyInfo") or {}).get(field))
            if missing > len(rows) * shape.VALUE_FAIL_THRESHOLD:
                out.shape_errors.append(
                    f"{missing} of {len(rows)} records have no propertyInfo.{field}")
        if out.shape_errors:
            return out

        unknown = {r.get("foreclosureSaleStatusWebsite") for r in rows} - KNOWN_STATUSES
        unknown.discard(None)

        flat = []
        for r in rows:
            p = r.get("propertyInfo") or {}
            flat.append({
                "street": normalize.clean_text(p.get("address") or ""),
                "city": normalize.clean_text(p.get("city") or ""),
                "state": (p.get("state") or "").upper(),
                "zip": normalize.zip5(str(p.get("postalCode") or "")),
                "county": normalize.clean_text(p.get("county") or ""),
            })
        out.shape_errors.extend(shape.check_values(flat, self.validators))
        if out.shape_errors:
            return out

        seen = set()
        for i, r in enumerate(rows):
            listing, code, detail = self._to_listing(r, docs[0].sha256, i, unknown)
            if listing is None:
                adapters.reject(out, code, detail, sha=docs[0].sha256, index=i,
                                raw={"listingId": r.get("listingId")})
                continue
            adapters.emit(out, listing, ctx, seen, sha=docs[0].sha256)

        return out

    def _to_listing(self, r: dict, sha: str, index: int, unknown_statuses: set):
        p = r.get("propertyInfo") or {}

        state = (p.get("state") or "").upper().strip()
        if state and state != self.state:
            return None, "WRONG_STATE", f"propertyInfo.state is {state!r}"

        raw_date = (r.get("foreclosureSaleDate") or "")[:10]
        if not raw_date:
            return None, "NO_SALE_DATE", "foreclosureSaleDate is empty"
        sale_date = normalize.parse_date(raw_date)
        if sale_date is None:
            return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

        street, unit = normalize.extract_unit(normalize.clean_text(p.get("address") or ""))
        if not street:
            return None, "NO_STREET", "propertyInfo.address is empty"

        status = normalize.clean_text(r.get("foreclosureSaleStatusWebsite") or "")
        warnings = []
        reason = ""
        if status and not status.lower().startswith("active"):
            # Already auctioned, reverted to the lender, or called off. Read
            # cleanly and deliberately not marketed.
            reason = f"ServiceLink lists this sale as {status}"
        if status in unknown_statuses:
            warnings.append(f"unrecognised sale status {status!r}; treated as "
                            f"{'live' if not reason else 'not marketable'}")

        firm = normalize.clean_text(r.get("foreclosureAttorneyName") or "")
        if firm:
            warnings.append(f"foreclosing firm: {firm}")

        county = p.get("county") or ""
        return Listing(
            source=self.spec.key,
            snapshot_sha=sha,
            row_index=index,
            county=self.counties.canonical(county) or normalize.clean_text(county),
            sale_date=sale_date,
            sale_date_raw=raw_date,
            street=street,
            unit=unit,
            city=normalize.clean_text(p.get("city") or ""),
            state=state or self.state,
            zip=normalize.zip5(str(p.get("postalCode") or "")),
            case_number=normalize.clean_text(r.get("foreclosureAttorneyReference") or ""),
            sale_time=normalize.clean_text(r.get("tpsSaleTime") or ""),
            place_of_sale=normalize.clean_text(r.get("tpsSaleLocation") or ""),
            listing_url=normalize.clean_text(r.get("canonicalUrl") or ""),
            raw={
                "listingId": r.get("listingId"),
                "status": status,
                "attorney": firm,
                "propertyType": p.get("propertyType"),
                "yearBuilt": p.get("yearBuilt"),
                "interiorSqFt": p.get("interiorSqFt"),
            },
            warnings=warnings,
            filter_reason=reason,
        ), "", ""
