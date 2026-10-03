"""Shared helpers every source adapter uses after it has built a Listing.

The last few steps of a parse are identical everywhere -- drop a duplicate the
source published twice, apply the lead window, put the row in the right bucket
-- and they are exactly the steps where an inconsistency between adapters would
show up as a quiet difference in the output rather than as an error. One
implementation means one place to test them.
"""

from foreclosure_listings import normalize
from foreclosure_listings.models import Reject


def reject(out, code: str, detail: str, *, sha: str = "", index: int = -1, raw=None):
    """Record a row we could not read. Never drop one silently."""
    out.rejects.append(Reject(
        source=out.source, reason_code=code, detail=detail,
        snapshot_sha=sha, row_index=index, raw=dict(raw or {}),
    ))


def emit(out, listing, ctx, seen: set, *, sha: str = "", raw=None) -> None:
    """Route one built Listing into listings / filtered / rejects.

    ``seen`` is per-source and keyed on the sale event, so a firm that lists
    the same property twice in one pull contributes one row. Duplicates ACROSS
    sources are a different problem, handled later by the merge step, because
    there the second copy usually carries fields the first one lacks.
    """
    key = normalize.merge_key(listing.street, listing.unit, listing.zip, listing.sale_date)
    if key in seen:
        reject(out, "DUP_WITHIN_SOURCE",
               f"{listing.street} on {listing.sale_date} appears more than once",
               sha=sha, index=listing.row_index, raw=raw or listing.raw)
        return
    seen.add(key)

    if listing.filter_reason:
        out.filtered.append(listing)
        return

    if listing.sale_date is None or listing.sale_date < ctx.window_start:
        out.filtered.append(listing)
        return

    out.listings.append(listing)


def cancel_reason(text: str) -> str:
    """Turn a source's cancellation marker into a filter reason.

    A cancelled sale reads perfectly well and must not be marketed, so it
    belongs in the filtered bucket with its reason rather than among the
    rejects, which exist to signal that a table has changed shape.
    """
    t = normalize.clean_text(text)
    return f"the firm has marked this sale {t.lower()}" if t else ""
