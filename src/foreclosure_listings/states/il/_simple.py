"""Shared tail for the Illinois sources that are read as text rather than as one HTML table."""

from foreclosure_listings import adapters, shape, transports
from foreclosure_listings.models import ParseOutcome


def fetch_one(ctx, spec, url, *, kind="html", **kw):
    """One GET, marked as the result page. PDFs are stored as kind="pdf"."""
    doc = (transports.get_html(ctx, spec.key, url, seq=0, **kw) if kind == "html"
           else ctx.http.get(spec.key, url, seq=0, kind=kind, **kw))
    doc.request["result_page"] = 1
    return doc


def finish(spec, doc, ctx, items, to_listing, *, validators=None, header=()) -> ParseOutcome:
    """Turn ``items`` (``(index, row dict)``) into a ParseOutcome with the usual accounting.

    ``items`` may include rows already known to be unreadable as ``(index, None, detail)``
    so they are counted and rejected rather than vanishing.
    """
    out = ParseOutcome(source=spec.key)
    out.header_seen = list(header)
    good = []
    for it in items:
        out.rows_seen += 1
        if len(it) == 3:
            adapters.reject(out, "SHAPE_MISMATCH", it[2], sha=doc.sha256, index=it[0], raw={})
        else:
            good.append(it)
    out.declared_total = out.rows_seen
    if validators:
        out.shape_errors.extend(shape.check_values([r for _i, r in good], validators))
        if out.shape_errors:
            return out
    seen = set()
    for i, row in good:
        listing, code, detail = to_listing(row, doc.sha256, i)
        if listing is None:
            adapters.reject(out, code, detail, sha=doc.sha256, index=i, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    return out
