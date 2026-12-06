"""Build the Notes column. One function, one golden-string test.

The specified form, exactly:

    Jefferson County, AL Foreclosure Sale 11-20-2026, Auction URL
    xome.com/auctions/805-Lance-Blvd-Birmingham-AL-35206-426028858

County name, state, the literal "Foreclosure Sale" (or "Tax Deed Sale" for a
county clerk's tax deed auction, which sets ``Listing.sale_type``), the sale date as
MM-DD-YYYY, then the listing URL **with the scheme stripped**, matching the
example this was specified against.

This lives alone in its own module on purpose. It is the one string a human
reads on every skip-traced record, it is trivially easy to drift, and it is the
only place a wrong sale date or a wrong county becomes visible to somebody
outside this system.
"""

import re

from foreclosure_listings import normalize

SALE_TYPE = "Foreclosure Sale"
TAX_DEED_SALE_TYPE = "Tax Deed Sale"


def strip_scheme(url: str) -> str:
    """``https://xome.com/x`` -> ``xome.com/x``; also drops a trailing slash."""
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", (url or "").strip(), flags=re.I)
    return u.rstrip("/")


def county_phrase(county: str) -> str:
    """"Jefferson" -> "Jefferson County"; an existing "County" is not doubled."""
    c = normalize.clean_text(county)
    if not c:
        return ""
    return c if re.search(r"\bcount(y|ies)\b", c, re.I) else f"{c} County"


def build_note(listing, *, common_url: str = "") -> str:
    """The Notes cell for one listing.

    ``common_url`` is the source's own listing page, used when the site
    publishes no per-listing URL -- most of them do not. A note is still built
    when a piece is missing, because a partial note is more use to a caller
    than a blank cell, and the missing piece is reported separately.
    """
    county = county_phrase(listing.county)
    state = (listing.state or "").upper().strip()
    head = f"{county}, {state}".strip().strip(",") if (county or state) else ""

    date_text = normalize.fmt_date_notes(listing.sale_date)
    middle = f"{getattr(listing, 'sale_type', '') or SALE_TYPE} {date_text}".strip()

    url = strip_scheme(listing.listing_url or common_url)

    parts = [p for p in (f"{head} {middle}".strip(), f"Auction URL {url}" if url else "") if p]
    note = ", ".join(parts)
    # A source with no per-listing page (the CT public notices are one search page) names the docket
    # instead, so a caller can find the notice: "..., Auction URL host Docket Number: KNL-CV-25-123-S".
    case = normalize.clean_text(getattr(listing, "case_number", ""))
    if (getattr(listing, "raw", None) or {}).get("notes_docket") and case:
        note += f" Docket Number: {case}"
    return note
