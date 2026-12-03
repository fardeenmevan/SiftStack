"""Shared shape for the Illinois sources that publish one HTML table.

Every adapter here does the same four things: read a table, check its header
against a contract, check each column's values still look like their type, and
turn rows into ``Listing`` objects. They differ only in the table's location,
its columns, and how a row becomes a listing, so those are passed in.
"""

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import ParseOutcome


def read_table(table, *, skip_header_rows=1):
    """``(header cells, [cell-text lists], [row hrefs])`` for one BeautifulSoup <table>."""
    # Header cells come from <thead> when there is one: a <tfoot> that repeats them would
    # otherwise double the header and read as "columns reordered".
    head_scope = table.find("thead") or table
    head = [normalize.clean_text(th.get_text(" ", strip=True)) for th in head_scope.find_all("th")]
    rows, hrefs = [], []
    trs = table.find_all("tr")
    if not head and trs:
        # No <th> at all: the first row is the header.
        head = [normalize.clean_text(c.get_text(" ", strip=True)) for c in trs[0].find_all(["td", "th"])]
        trs = trs[1:]
    for tr in trs:
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        rows.append([normalize.clean_text(td.get_text(" ", strip=True)) for td in tds])
        hrefs.append([a.get("href") for a in tr.find_all("a") if a.get("href")])
    return head, rows, hrefs


def build(spec, docs, ctx, *, read, expected_header, validators, to_listing,
          row_filter=None) -> ParseOutcome:
    """Parse every result document of one source.

    ``read(doc)`` returns ``(header, rows, hrefs)`` or ``None`` when the table is gone.
    ``to_listing(row_dict, href, sha, index)`` returns ``(listing | None, code, detail)``.
    """
    out = ParseOutcome(source=spec.key)
    docs = [d for d in docs if d.request.get("result_page")]
    if not docs:
        out.shape_errors.append("no result page was fetched")
        return out

    aligned = []
    header = None
    for doc in docs:
        got = read(doc)
        if got is None:
            out.shape_errors.append(f"the result table is gone from {doc.url}")
            return out
        head, rows, hrefs = got
        h = shape.normalize_header(head)
        if header is None:
            header = h
            out.header_seen = list(h)
        elif h != header:
            out.shape_errors.append(f"page {doc.url} has a different header from page 1")
            return out
        for i, cells in enumerate(rows):
            if row_filter and not row_filter(cells):
                continue
            out.rows_seen += 1
            row, err = shape.align_row(cells, header)
            if row is None:
                adapters.reject(out, "SHAPE_MISMATCH", err, sha=doc.sha256, index=i,
                                raw={"cells": cells})
                continue
            aligned.append((doc, i, row, (hrefs[i][0] if hrefs[i] else "")))

    out.declared_total = out.rows_seen
    out.shape_errors.extend(
        shape.check([r for _d, _i, r, _h in aligned], header, expected_header, validators))
    if out.shape_errors:
        return out

    seen = set()
    for doc, i, row, href in aligned:
        listing, code, detail = to_listing(row, href, doc.sha256, i)
        if listing is None:
            adapters.reject(out, code, detail, sha=doc.sha256, index=i, raw=row)
            continue
        adapters.emit(out, listing, ctx, seen, sha=doc.sha256)
    return out
