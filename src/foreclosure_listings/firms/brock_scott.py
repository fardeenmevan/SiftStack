"""Brock & Scott, PLLC -- upcoming foreclosure sales, any state they publish.

WordPress plus Search & Filter Pro, server-rendered, twenty rows to a page.
The state is a query parameter (``_sft_foreclosure_state=al``/``tn``), and the
page layout is identical across states, so one implementation serves every
state pack.

The single most useful thing the site does is **declare its own total**
("Showing 20 of 34 foreclosure sales in AL"), which turns pagination from a
loop that hopes it finished into one that can prove it did. A pagination loop
with no such check is the classic way to lose the tail of a list and never
notice.

The site also supports a server-side sale-date filter (``_sfm_saledate[]``,
verified working 2026-09-22: 34 AL rows unfiltered, 21 with a 10/15 floor). It
is deliberately **not** used. Both live states are two pages, so it saves
nothing worth having, and if the parameter's format ever changed the failure
would be silent over-filtering -- rows quietly missing with the run still
green. The pipeline applies the lead window itself, and ``_filtered.csv``
shows exactly what was set aside. For a state where Brock publishes thousands
of rows, flip ``use_server_date_filter`` and the declared-total check still
holds.

Address quirk: street and city sit in one cell separated by a run of spaces,
not a <br>. ``normalize.split_address_block`` promotes any run of two or more
spaces to a line break for exactly this reason.
"""

import logging
import re

from foreclosure_listings import adapters, normalize, shape, transports
from foreclosure_listings.models import Listing, ParseOutcome

logger = logging.getLogger(__name__)

BASE = "https://www.brockandscott.com/foreclosure-sales/"

EXPECTED_HEADER = (
    "county", "sale date", "state", "court sp #", "case #",
    "address", "opening bid amt", "book page",
)

_COUNT_RE = re.compile(r"Showing\s+(\d+)\s+of\s+(\d+)\s+foreclosure sales", re.I)


def _declared_total(html: str):
    """The site's own row count, or None. Pure -- callable from fetch."""
    m = _COUNT_RE.search(re.sub(r"\s+", " ", html))
    return int(m.group(2)) if m else None


def _rows_on_page(html: str) -> int:
    from bs4 import BeautifulSoup

    table = BeautifulSoup(html, "html.parser").find("table", class_="bs-table")
    return max(len(table.find_all("tr")) - 1, 0) if table else 0


def _table(html: str):
    from bs4 import BeautifulSoup

    table = BeautifulSoup(html, "html.parser").find("table", class_="bs-table")
    if table is None:
        return [], []
    rows = table.find_all("tr")
    if not rows:
        return [], []
    # The header carries a sort-arrow glyph and a link per column;
    # normalize_header strips both.
    head = [normalize.clean_text(c.get_text(" ", strip=True))
            for c in rows[0].find_all(["td", "th"], recursive=False)]
    # cell_text, not clean_text: the address cell separates street from city
    # with a run of spaces, and collapsing it loses the city entirely.
    data = [
        [normalize.cell_text(c.get_text(" ", strip=True))
         for c in r.find_all(["td", "th"], recursive=False)]
        for r in rows[1:]
    ]
    return head, [d for d in data if any(d)]


class BrockScott:
    """Bound to one state's spec and county list."""

    use_server_date_filter = False

    def __init__(self, spec, counties):
        self.spec = spec
        self.state = spec.state.upper()
        self.counties = counties
        self.validators = {
            "county": counties.is_county,
            "sale date": shape.is_date,
            "state": shape.is_state_code,
            "address": shape.looks_like_street,
            "opening bid amt": shape.is_money,
        }

    # ── fetch ──────────────────────────────────────────────────────────

    def fetch(self, ctx):
        """Page until the declared total is accounted for, or a page is empty."""
        params = {"_sft_foreclosure_state": self.state.lower()}
        if self.use_server_date_filter:
            params["_sfm_saledate[]"] = ctx.window_start.isoformat()

        key = self.spec.key
        docs = [transports.get_html(ctx, key, BASE, seq=0, params=params)]
        total = _declared_total(docs[0].text)
        collected = _rows_on_page(docs[0].text)

        page = 1
        while page < ctx.max_pages:
            if total is not None and collected >= total:
                break
            page += 1
            doc = transports.get_html(
                ctx, key, f"{BASE}page/{page}/", seq=page - 1, params=params,
            )
            got = _rows_on_page(doc.text)
            if not got:
                break
            docs.append(doc)
            collected += got
            # No declared total means no stop condition beyond an empty page,
            # so a short page is the end of the list.
            if total is None and got < 20:
                break

        return docs

    # ── parse (pure) ───────────────────────────────────────────────────

    def parse(self, docs, ctx) -> ParseOutcome:
        out = ParseOutcome(source=self.spec.key)
        if not docs:
            out.shape_errors.append("no documents fetched")
            return out

        out.declared_total = _declared_total(docs[0].text)

        header, aligned = None, []
        for doc in docs:
            head, data = _table(doc.text)
            if not head:
                out.shape_errors.append(f"no bs-table found on {doc.url}")
                return out
            page_header = shape.normalize_header(head)
            if header is None:
                header = page_header
                out.header_seen = list(header)
            elif page_header != header:
                out.shape_errors.append(
                    f"header changed between pages: {header} then {page_header}"
                )
                return out

            for i, cells in enumerate(data):
                out.rows_seen += 1
                row, err = shape.align_row(cells, header)
                if row is None:
                    adapters.reject(out, "SHAPE_MISMATCH", err,
                                    sha=doc.sha256, index=i, raw={"cells": cells})
                    continue
                aligned.append((doc.sha256, i, row))

        out.shape_errors.extend(
            shape.check([r for _s, _i, r in aligned], header, EXPECTED_HEADER,
                        self.validators)
        )
        if out.shape_errors:
            return out

        seen = set()
        for sha, index, row in aligned:
            listing, code, detail = self._to_listing(row, sha, index)
            if listing is None:
                adapters.reject(out, code, detail, sha=sha, index=index, raw=row)
                continue
            adapters.emit(out, listing, ctx, seen, sha=sha)

        return out

    def _to_listing(self, row: dict, sha: str, index: int):
        state = (row.get("state", "") or "").upper().strip()
        if state and state != self.state:
            return None, "WRONG_STATE", f"state column says {state!r}"

        raw_date = row.get("sale date", "")
        if not raw_date.strip():
            return None, "NO_SALE_DATE", "sale date cell is empty"
        sale_date = normalize.parse_date(raw_date)
        if sale_date is None:
            return None, "UNPARSEABLE_DATE", f"could not parse {raw_date!r}"

        street, city, blk_state, blk_zip = normalize.split_address_block(row.get("address", ""))
        street, unit = normalize.extract_unit(street)
        if not street:
            return None, "NO_STREET", f"no street in {row.get('address', '')!r}"

        # Two case identifiers: the firm's own file number and, where the sale
        # is court-supervised, the court's SP number. The firm's is the one
        # that identifies the file, so it leads; the court number rides along
        # because a title search may need it.
        case = normalize.clean_text(row.get("case #", ""))
        court = normalize.clean_text(row.get("court sp #", ""))
        if court and court != case:
            case = f"{case} / {court}" if case else court

        county = row.get("county", "")
        return Listing(
            source=self.spec.key,
            snapshot_sha=sha,
            row_index=index,
            county=self.counties.canonical(county) or normalize.clean_text(county),
            sale_date=sale_date,
            sale_date_raw=raw_date,
            street=street,
            unit=unit,
            city=city,
            state=state or blk_state or self.state,
            zip=blk_zip,
            case_number=case,
            opening_bid=normalize.parse_money(row.get("opening bid amt", "")),
            listing_url="",   # no per-listing page; Notes falls back to common_url
            raw=dict(row),
        ), "", ""
