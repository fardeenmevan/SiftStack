"""Shape assertions and the Halliday parser, offline against a saved fixture.

This is the highest-value file in the suite. The failure it guards against is
not a crash -- it is a run that finishes cleanly and writes a CSV in which
every field sits one column to the left of where it belongs, which then gets
skip traced.

Halliday is the vehicle because it carries the trap in production: the header
declares eight columns and every data row emits seven, omitting the trailing
Sale Status entirely. A parser that zipped header against cells by position
would be right here by luck and catastrophically wrong the first time a column
was inserted.

No network. The fixture is real captured bytes.

Run: python tests/test_foreclosure_listings_shape.py   (or pytest)
"""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import shape, snapshots  # noqa: E402
from foreclosure_listings.models import REASON_CODES, ParseContext  # noqa: E402
from foreclosure_listings.states.al.sources import halliday_watkins as hw  # noqa: E402

FIXTURE = os.path.join(
    os.path.dirname(__file__), "fixtures", "foreclosure_listings", "al",
    "halliday_watkins", "bids.html",
)

CTX = ParseContext(state="AL", run_date="2026-09-22", window_start=date(2026, 9, 29))


def _html() -> str:
    with open(FIXTURE, encoding="utf-8") as fh:
        return fh.read()


def _docs(html: str):
    return [snapshots.make_doc("halliday_watkins", "html", hw.URL, html.encode("utf-8"))]


def _parse(html: str):
    return hw.parse(_docs(html), CTX)


# ── the contract itself ────────────────────────────────────────────────

def test_parse_context_carries_no_transports():
    """The structural guarantee that makes every parser replayable offline.

    If a transport ever appears on ParseContext, a parser can fetch, and the
    moment one does, snapshots stop being a faithful record of the run.
    """
    assert set(ParseContext.__dataclass_fields__) == {"state", "run_date", "window_start"}


# ── the real fixture parses correctly ──────────────────────────────────

def test_fixture_parses_with_no_shape_errors():
    out = _parse(_html())
    assert out.shape_errors == [], out.shape_errors
    assert out.rows_seen == 6, out.rows_seen


def test_seven_cell_rows_land_in_the_right_columns():
    """The trap. Every data row is one cell short of the header."""
    out = _parse(_html())
    by_case = {l.case_number: l for l in out.listings + out.filtered}

    row = by_case["AL90001"]
    assert row.county == "Montgomery"
    assert row.state == "AL"
    assert row.street == "1400 Example Court"
    assert row.city == "Montgomery"
    assert row.sale_date == date(2026, 9, 23)
    assert row.sale_time == "01:00AM"
    assert row.opening_bid == "81200.00"
    # The absent ZIP is expected: this source does not publish one. Smarty
    # fills it downstream, and a blank here is not an error.
    assert row.zip == ""


def test_accounting_identity_balances():
    out = _parse(_html())
    assert out.balanced, (out.rows_seen, len(out.listings),
                          len(out.rejects), len(out.filtered))


def test_date_window_boundary_is_inclusive():
    """A sale exactly on the window start is in. 09/28 is out, 09/29 would be in."""
    out = _parse(_html())
    kept = {l.case_number for l in out.listings}
    dropped = {l.case_number for l in out.filtered}
    assert "AL90002" in dropped, "09/28/2026 is before the 09/29 window start"
    assert "AL90001" in dropped, "09/23/2026 is well before the window"
    assert "AL90004" in kept, "09/30/2026 is inside the window"


def test_unit_survives_into_the_listing():
    out = _parse(_html())
    row = next(l for l in out.listings if l.case_number == "AL90005")
    assert row.street == "150 Fiction Point Road"
    assert row.unit == "B3"


def test_zero_bid_is_blank_not_zero():
    out = _parse(_html())
    row = next(l for l in out.listings if l.case_number == "AL90003")
    assert row.opening_bid == "", "0.00 means 'not set', never a $0 sale"


def test_every_reject_code_is_in_the_closed_set():
    for html in (_html(), _short_row_html(), _inserted_column_html()):
        out = hw.parse(_docs(html), CTX)
        for r in out.rejects:
            assert r.reason_code in REASON_CODES, r.reason_code


# ── mutations: the table changed under us ──────────────────────────────

def _short_row_html() -> str:
    """Drop a cell from the middle of one row, leaving it two short.

    A trailing omission is legal here (Sale Status is declared optional); this
    one is not, and must be rejected rather than left-shifted.
    """
    html = _html()
    bad = ("<tr><td>AL90001</td><td>Montgomery</td><td>AL</td>"
           "<td>1400 Example Court, Montgomery</td><td>09/23/2026</td>"
           "<td>01:00AM</td><td>81,200.00</td></tr>")
    short = ("<tr><td>AL90001</td><td>Montgomery</td><td>AL</td>"
             "<td>1400 Example Court, Montgomery</td><td>09/23/2026</td>"
             "<td>01:00AM</td></tr>")
    assert bad in html, "fixture drifted from the mutation"
    return html.replace(bad, short)


def test_short_row_is_rejected_not_left_shifted():
    out = hw.parse(_docs(_short_row_html()), CTX)
    assert out.shape_errors == [], "one bad row must not condemn the whole table"
    codes = [r.reason_code for r in out.rejects]
    assert codes == ["SHAPE_MISMATCH"], codes
    assert "AL90001" not in {l.case_number for l in out.listings + out.filtered}
    assert out.balanced


def test_eight_cell_row_with_sale_status_still_parses():
    """The optional trailing column may also be present. Both widths are legal."""
    html = _html().replace(
        "<td>01:00AM</td><td>228,800.00</td></tr>",
        "<td>01:00AM</td><td>228,800.00</td><td>On Hold</td></tr>",
    )
    out = hw.parse(_docs(html), CTX)
    assert out.shape_errors == [], out.shape_errors
    assert not out.rejects, [r.reason_code for r in out.rejects]
    assert "AL90004" in {l.case_number for l in out.listings}


def _inserted_column_html() -> str:
    """Insert a Trustee column after Property Address, header and rows alike."""
    html = _html().replace(
        "<td>Property Address</td><td>Sale Date</td>",
        "<td>Property Address</td><td>Trustee</td><td>Sale Date</td>",
    )
    return html.replace(", Montgomery</td><td>09/23/2026</td>",
                        ", Montgomery</td><td>Some Trustee LLC</td><td>09/23/2026</td>")


def test_inserted_column_fails_the_source_and_names_the_column():
    out = hw.parse(_docs(_inserted_column_html()), CTX)
    assert out.shape_errors, "an inserted column must fail the source"
    assert any("trustee" in e.lower() for e in out.shape_errors), out.shape_errors
    assert out.listings == [], "no listing may be built from a table that moved"


def _shifted_values_html() -> str:
    """Header untouched, data shifted: swap County and Sale Date in every row.

    This is the case a header diff waves straight through, and the whole reason
    the value validators exist as a second, independent layer.
    """
    import re

    html = _html()

    def swap(m):
        cells = re.findall(r"<td>(.*?)</td>", m.group(1))
        if len(cells) < 7 or cells[0] == "File Number":
            return m.group(0)
        cells[1], cells[4] = cells[4], cells[1]
        return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"

    return re.sub(r"<tr>(.*?)</tr>", swap, html, flags=re.S)


def test_shifted_values_are_caught_by_the_value_layer_not_the_header():
    html = _shifted_values_html()
    out = hw.parse(_docs(html), CTX)

    # Layer 1 sees nothing: the header is byte-identical.
    header = shape.normalize_header(hw._table_rows(html)[0])
    assert shape.check_header(header, hw.EXPECTED_HEADER) == []

    # Layer 2 catches it.
    assert out.shape_errors, "shifted data under an unchanged header must fail"
    joined = " ".join(out.shape_errors).lower()
    assert "county" in joined or "sale date" in joined, out.shape_errors
    assert out.listings == []


def test_missing_table_is_a_shape_error_not_a_crash():
    out = hw.parse(_docs("<html><body><p>Site under maintenance</p></body></html>"), CTX)
    assert out.shape_errors, "a missing table must fail loudly"
    assert out.rows_seen == 0
    assert out.listings == []


def test_no_documents_is_a_shape_error():
    out = hw.parse([], CTX)
    assert out.shape_errors


# ── the shape module on its own ────────────────────────────────────────

def test_align_row_addresses_cells_by_name():
    header = ("a", "b", "c")
    row, err = shape.align_row(["1", "2", "3"], header)
    assert err == "" and row == {"a": "1", "b": "2", "c": "3"}


def test_align_row_rejects_a_long_row():
    row, err = shape.align_row(["1", "2", "3", "4"], ("a", "b", "c"))
    assert row is None and "4 cells" in err


def test_align_row_allows_only_declared_trailing_gaps():
    header = ("a", "b", "c")
    row, err = shape.align_row(["1", "2"], header, optional_trailing={"c"})
    assert err == "" and row["c"] == ""

    row, err = shape.align_row(["1"], header, optional_trailing={"c"})
    assert row is None and "b" in err, err


def test_check_header_names_what_moved():
    errs = shape.check_header(("a", "x", "b"), ("a", "b"))
    assert any("inserted at index 1" in e and "x" in e for e in errs), errs

    errs = shape.check_header(("a",), ("a", "b"))
    assert any("removed" in e and "b" in e for e in errs), errs

    errs = shape.check_header(("b", "a"), ("a", "b"))
    assert any("reordered" in e for e in errs), errs


def test_value_check_skips_a_sample_too_small_to_judge():
    rows = [{"d": "not a date"}] * 3
    assert shape.check_values(rows, {"d": shape.is_date}) == []


def test_value_check_tolerates_a_little_noise():
    rows = [{"d": "09/23/2026"}] * 9 + [{"d": "TBD"}]
    assert shape.check_values(rows, {"d": shape.is_date}) == []


def test_value_check_ignores_empty_cells():
    """Opening Bid is legitimately sparse; emptiness must not fail a column."""
    rows = [{"bid": ""}] * 9 + [{"bid": "1,000.00"}]
    assert shape.check_values(rows, {"bid": shape.is_money}) == []


def test_looks_like_street_accepts_rural_county_roads():
    assert shape.looks_like_street("4410 County Road 91")
    assert shape.looks_like_street("County Road 7")
    assert not shape.looks_like_street("Montgomery")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
