"""Wyoming County Sheriff -- the county's own "Download Spreadsheet of Current Sales" CSV.

The sheriff page embeds a Google Sheet and links its CSV export itself (docs.google.com/spreadsheets
/d/<id>/export?format=csv). The sheet reads:

    7,,,,,,,,,
    ,,,ACTIVE SALES,,,,,,
    Sale Date,Time,Defendant,Parcel_No,Address,Municipality,Acres,Judgement,Attorney,Status
    12/10/2026,10:00 AM,TYLER,27-071.0-100-00-00-00,13 KARIN DRIVE TUNKHANNOCK PA 18657,WASHINGTON TWP,...,ACTIVE
    ...
    ,,,COMPLETED SALES-2026,,,,,,
    (history; not read)

Only the active block is read. The header row and the "ACTIVE SALES" marker prove the sheet was
read, so an empty active block is an honest quiet county. Address has no comma before the city; the
Municipality column is tried first when splitting it.
"""

import csv
import io
import re

from bs4 import BeautifulSoup

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome, SourceFetchError
from foreclosure_listings.states.pa import SOURCES, _b_common

SPEC = next(s for s in SOURCES if s.key == "wyoming_sheriff")

EXPECTED_HEADER = ("sale date", "time", "defendant", "parcel_no", "address", "municipality", "acres",
                   "judgement", "attorney", "status")


def fetch(ctx):
    page = transports.get_html(ctx, SPEC.key, SPEC.common_url, seq=0)
    soup = BeautifulSoup(page.text, "html.parser")
    link = next((a["href"] for a in soup.find_all("a", href=True)
                 if "docs.google.com/spreadsheets" in a["href"] and "export" in a["href"]), None)
    if not link:
        raise SourceFetchError("the Wyoming sheriff page no longer links the sales spreadsheet export")
    sheet = ctx.http.get(SPEC.key, link, kind="text", seq=1)
    sheet.request["result_page"] = 1
    return [page, sheet]


def _blocks(text: str):
    """``(header cells | None, active rows, saw_marker)`` from the CSV text."""
    rows = list(csv.reader(io.StringIO(text)))
    marker = False
    header = None
    active = []
    for cells in rows:
        joined = " ".join(c.strip() for c in cells).upper()
        if "COMPLETED SALES" in joined:
            break
        if "ACTIVE SALES" in joined:
            marker = True
            continue
        if header is None:
            if cells and cells[0].strip().lower() == "sale date":
                header = cells
            continue
        if any(c.strip() for c in cells):
            active.append(cells)
    return header, active, marker


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    doc = next((d for d in docs if d.request.get("result_page")), None)
    if doc is None:
        out.shape_errors.append("no spreadsheet was fetched")
        return out
    header, active, marker = _blocks(doc.text.lstrip("﻿"))
    if header is None or not marker:
        out.shape_errors.append("the Wyoming sheet has lost its 'ACTIVE SALES' marker or header row")
        return out
    h = shape.normalize_header(header)
    out.header_seen = list(h)
    out.shape_errors.extend(shape.check_header(h, EXPECTED_HEADER))
    if out.shape_errors:
        return out
    aligned = []
    for i, cells in enumerate(active):
        out.rows_seen += 1
        row, err = shape.align_row(cells, h)
        if row is None:
            adapters.reject(out, "SHAPE_MISMATCH", err, sha=doc.sha256, index=i, raw={"cells": cells})
            continue
        aligned.append((i, row))
    out.declared_total = out.rows_seen
    out.shape_errors.extend(shape.check_values(
        [r for _i, r in aligned], {"sale date": shape.is_date, "address": shape.looks_like_street}))
    if out.shape_errors:
        return out
    seen, unknown = set(), set()
    for i, row in aligned:
        raw_date = row["sale date"]
        sale_date = normalize.parse_date(raw_date)
        if sale_date is None:
            adapters.reject(out, "UNPARSEABLE_DATE", f"sale date {raw_date!r}",
                            sha=doc.sha256, index=i, raw=row)
            continue
        street, city, zipcode, flag = _b_common.split_street_city(
            row["address"], hints=[row["municipality"]])
        street, unit = normalize.extract_unit(street)
        if not street or not shape.looks_like_street(street):
            adapters.reject(out, "NO_STREET", f"no street in {row['address']!r}",
                            sha=doc.sha256, index=i, raw=row)
            continue
        parcel = re.split(r"\s*\+\s*", row["parcel_no"])[0].strip()
        li = Listing(
            source=SPEC.key, snapshot_sha=doc.sha256, row_index=i, county="Wyoming",
            sale_date=sale_date, sale_date_raw=raw_date, street=street, unit=unit, city=city,
            state="PA", zip=zipcode, sale_time=row["time"], raw=dict(row),
            warnings=[flag] if flag else [])
        li.raw["parcel_id"] = parcel
        status = row["status"].strip()
        if status.upper() == "ACTIVE":
            pass
        elif _b_common.is_dead_status(status):
            li.filter_reason = f"the sheriff lists this sale as {status.lower()}"
        else:
            unknown.add(status)
            li.filter_reason = f"status {status!r} is not recognised as an active sale"
        adapters.emit(out, li, ctx, seen, sha=doc.sha256)
    if unknown:
        out.notes.append("unrecognised status(es), filtered: " + ", ".join(sorted(unknown)))
    return out
