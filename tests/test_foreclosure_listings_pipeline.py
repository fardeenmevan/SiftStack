"""Notes, Power BI decoding, cross-source merge, the ledger, and the CSV check.

These cover the parts of the pipeline where a bug produces a plausible-looking
wrong answer rather than a crash: a Notes line with the wrong auction date, a
Power BI column shifted by one row, an owner skip traced twice, a ledger that
hides a live listing.

No network. Run: python tests/test_foreclosure_listings_pipeline.py  (or pytest)
"""

import csv
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import dedupe, ledger as ledger_mod, notes, powerbi, smarty, writers  # noqa: E402
from foreclosure_listings import writers  # noqa: E402
from foreclosure_listings.models import Listing  # noqa: E402

TODAY = date(2026, 9, 22)


def L(**kw):
    base = dict(source="brock_scott", street="805 Lance Blvd", city="Birmingham",
                state="AL", zip="35206", county="Jefferson",
                sale_date=date(2026, 11, 20), case_number="26-00559-FC01")
    base.update(kw)
    return Listing(**base)


# ── Notes: the one string a human reads on every record ────────────────

def test_notes_matches_the_specified_form_exactly():
    got = notes.build_note(L(listing_url="https://xome.com/auctions/"
                                         "805-Lance-Blvd-Birmingham-AL-35206-426028858"))
    assert got == ("Jefferson County, AL Foreclosure Sale 11-20-2026, Auction URL "
                   "xome.com/auctions/805-Lance-Blvd-Birmingham-AL-35206-426028858"), got


def test_notes_falls_back_to_the_source_page():
    """Most of these sites publish no per-listing URL at all."""
    got = notes.build_note(L(), common_url="https://www.halliday-watkins.com/live/AL/bids.htm")
    assert got.endswith("Auction URL www.halliday-watkins.com/live/AL/bids.htm"), got


def test_notes_never_doubles_the_word_county():
    assert notes.county_phrase("Jefferson") == "Jefferson County"
    assert notes.county_phrase("Jefferson County") == "Jefferson County"
    assert notes.county_phrase("") == ""


def test_notes_date_is_mm_dd_yyyy_not_iso():
    got = notes.build_note(L(sale_date=date(2026, 1, 5)))
    assert "01-05-2026" in got and "2026-01-05" not in got


def test_strip_scheme():
    assert notes.strip_scheme("https://a.com/b/") == "a.com/b"
    assert notes.strip_scheme("http://a.com") == "a.com"
    assert notes.strip_scheme("") == ""


# ── Power BI: the decode where a bug looks like real data ──────────────

def _payload(dm0, dicts, names):
    return {"results": [{"result": {"data": {
        "descriptor": {"Select": [{"Name": f"q.{n}"} for n in names]},
        "dsr": {"DS": [{"IC": True, "ValueDicts": dicts, "PH": [{"DM0": dm0}]}]},
    }}}]}


def test_decode_expands_repeated_values():
    """The dangerous one. Ignoring R shifts a whole column downward, and every
    row still decodes -- it is just wrong from the first duplicate onward."""
    dm0 = [
        {"S": [{"N": "G0", "DN": "D0"}, {"N": "G1", "DN": "D1"}], "C": [0, 0]},
        {"C": [1], "R": 1},          # column 0 repeats, column 1 is new
        {"C": [2], "R": 1},
    ]
    dicts = {"D0": ["Baldwin"], "D1": ["09/24/26", "09/30/26", "10/08/26"]}
    names, rows, complete = powerbi.decode_dsr(_payload(dm0, dicts, ["COUNTY", "SALE"]))
    assert complete
    assert rows == [["Baldwin", "09/24/26"],
                    ["Baldwin", "09/30/26"],
                    ["Baldwin", "10/08/26"]], rows


def test_decode_handles_nulls_without_consuming_a_value():
    """A null column must NOT eat an entry from C, or every later column shifts."""
    dm0 = [
        {"S": [{"N": "G0", "DN": "D0"}, {"N": "G1"}, {"N": "G2", "DN": "D2"}],
         "C": [0, "109040.00", 0]},
        {"C": [1, 1], "Ø": 2},   # column 1 (bid) is null
    ]
    dicts = {"D0": ["Lee", "Madison"], "D2": ["11:00 AM", "01:00 PM"]}
    names, rows, _ = powerbi.decode_dsr(_payload(dm0, dicts, ["COUNTY", "BID", "TIME"]))
    assert rows == [["Lee", "109040.00", "11:00 AM"],
                    ["Madison", None, "01:00 PM"]], rows


def test_decode_reports_column_names():
    dm0 = [{"S": [{"N": "G0"}], "C": ["x"]}]
    names, rows, _ = powerbi.decode_dsr(_payload(dm0, {}, ["FULL_ADDRESS"]))
    assert names == ["FULL_ADDRESS"]


def test_epoch_conversion_is_utc():
    """Converting in local time shifts a sale date by a day west of Greenwich."""
    assert powerbi.epoch_ms_to_date(1790208000000) == date(2026, 9, 24)
    assert powerbi.epoch_ms_to_date(None) is None
    assert powerbi.epoch_ms_to_clock(39600000) == "11:00 AM"
    assert powerbi.epoch_ms_to_clock(None) == ""


def test_query_carries_no_where_clause():
    """The report's own visual filters to ten days. That is its display choice,
    not our date filter, and inheriting it would cap the pull silently."""
    q = powerbi.build_query("web Upcoming Sales Report AL", ["COUNTY_NAME"], model_id=1)
    inner = q["queries"][0]["Query"]["Commands"][0]["SemanticQueryDataShapeCommand"]
    assert "Where" not in inner["Query"], inner["Query"]


def test_cluster_candidates_prefers_the_api_host():
    """The advertised -redirect host 403s every route; -api is what answers."""
    html = 'x https://wabi-us-north-central-h-primary-redirect.analysis.windows.net y'
    got = powerbi.cluster_candidates(html)
    assert got[0].endswith("-primary-api.analysis.windows.net"), got
    assert any("redirect" in h for h in got), "the advertised host stays as a fallback"


# ── merge across sources ───────────────────────────────────────────────

TRUST = {"halliday_watkins": 40, "brock_scott": 78, "tiffany_bosco": 80}


def test_richest_record_wins_regardless_of_trust():
    thin = L(source="tiffany_bosco", zip="", county="", city="")
    full = L(source="halliday_watkins")
    merged, mmap = dedupe.merge([thin, full], TRUST)
    assert len(merged) == 1
    assert merged[0].zip == "35206" and merged[0].county == "Jefferson"
    assert len(mmap) == 1


def test_trust_only_breaks_a_tie():
    a = L(source="halliday_watkins", case_number="A")
    b = L(source="tiffany_bosco", case_number="B")
    merged, _ = dedupe.merge([a, b], TRUST)
    assert merged[0].source == "tiffany_bosco"


def test_case_numbers_from_every_contributor_are_kept():
    a = L(source="brock_scott", case_number="26-00559-FC01")
    b = L(source="tiffany_bosco", case_number="24-02868-SP-AL")
    merged, _ = dedupe.merge([a, b], TRUST)
    assert "26-00559-FC01" in merged[0].case_number
    assert "24-02868-SP-AL" in merged[0].case_number


def test_a_different_sale_date_is_a_different_event():
    """Two scheduled sales for one house are two things to act on."""
    a = L(sale_date=date(2026, 10, 15))
    b = L(sale_date=date(2026, 11, 12))
    merged, _ = dedupe.merge([a, b], TRUST)
    assert len(merged) == 2


def test_blank_fields_are_filled_from_a_lesser_contributor():
    winner = L(source="tiffany_bosco", opening_bid="", sale_time="")
    other = L(source="brock_scott", opening_bid="81200.00", sale_time="11:00 AM",
              county="", zip="35206", city="")
    merged, _ = dedupe.merge([winner, other], TRUST)
    assert merged[0].opening_bid == "81200.00"


# ── ledger ─────────────────────────────────────────────────────────────

def _ledger():
    tmp = Path(tempfile.mkdtemp()) / "ledger.json"
    return ledger_mod.Ledger(tmp)


def test_a_second_run_ships_nothing():
    book = _ledger()
    rows = [L()]
    ship, stats, verdicts = ledger_mod.apply(book, rows, today=TODAY, run_date="2026-09-22")
    assert len(ship) == 1 and stats.new == 1
    ledger_mod.commit(book, verdicts, run_date="2026-09-22")

    ship2, stats2, _ = ledger_mod.apply(book, [L()], today=TODAY, run_date="2026-09-24")
    assert ship2 == [] and stats2.known == 1
    assert stats2.suppressed and "first seen" in stats2.suppressed[0]["Reason"]


def test_siftmap_is_not_asked_about_houses_the_ledger_already_shipped():
    """Only a listing the ledger would call KNOWN is set aside; new, moved, reopened and street-less
    rows still go through SiftMap, and the original order is restored for the ledger."""
    from foreclosure_listings import run as run_mod
    book = _ledger()
    old = L(street="1 Old St", zip="35201")
    moved = L(street="2 Moved St", zip="35202", sale_date=date(2026, 10, 15))
    _s, _st, v = ledger_mod.apply(book, [old, moved], today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")

    rows = [L(street="1 Old St", zip="35201"),                                  # known
            L(street="2 Moved St", zip="35202", sale_date=date(2026, 11, 12)),   # sale moved
            L(street="3 New St", zip="35203"),                                  # new
            L(street="", zip="35204")]                                          # no street
    known = run_mod.already_shipped_ids(rows, book, TODAY)
    assert known == {id(rows[0])}
    survivors = [rows[2], rows[1], rows[3]]          # whatever SiftMap kept, any order
    assert run_mod.restore_order(rows, survivors, known) == rows
    assert run_mod.restore_order(rows, [rows[1]], known) == [rows[0], rows[1]]   # a dropped one stays dropped


def test_a_changed_sale_date_ships_again_once():
    """Fardeen, 2026-10-14: a new sale date is a new listing, later or earlier."""
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 15))],
                                  today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")

    ship, stats, v = ledger_mod.apply(book, [L(sale_date=date(2026, 11, 12))],
                                      today=TODAY, run_date="2026-09-24")
    assert len(ship) == 1 and stats.rescheduled == 1
    assert stats.updates and stats.updates[0]["New Sale Date"] == date(2026, 11, 12)
    ledger_mod.commit(book, v, run_date="2026-09-24")
    assert next(iter(book.entries.values()))["emitted_run"] == "2026-09-24"

    ship, stats, _ = ledger_mod.apply(book, [L(sale_date=date(2026, 11, 12))],
                                      today=TODAY, run_date="2026-09-25")
    assert ship == [] and stats.known == 1, "the same new date ships only once"

    ship, _, _ = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 1))],
                                  today=TODAY, run_date="2026-09-25")
    assert len(ship) == 1, "an earlier date is a change too"


def test_a_sale_date_already_on_record_is_not_a_change():
    """Two publishers disagreeing about one postponement is not news."""
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 15))],
                                  today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")
    _s, _st, v = ledger_mod.apply(book, [L(sale_date=date(2026, 11, 12))],
                                  today=TODAY, run_date="2026-09-23")
    ledger_mod.commit(book, v, run_date="2026-09-23")
    ship, stats, _ = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 15))],
                                      today=TODAY, run_date="2026-09-24")
    assert ship == [] and stats.known == 1


def test_skip_rescheduled_holds_them_back():
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 15))],
                                  today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")
    ship, stats, _ = ledger_mod.apply(book, [L(sale_date=date(2026, 11, 12))],
                                      today=TODAY, run_date="2026-09-24",
                                      reemit_rescheduled=False)
    assert ship == [] and stats.rescheduled == 1


def test_a_long_gone_property_reopens_as_new():
    """A house foreclosing again two years later is a fresh lead. Without this
    the ledger permanently blinds the operator to repeat distress."""
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L()], today=date(2024, 1, 1),
                                  run_date="2024-01-01")
    ledger_mod.commit(book, v, run_date="2024-01-01")
    ship, stats, _ = ledger_mod.apply(book, [L()], today=TODAY, run_date="2026-09-22")
    assert len(ship) == 1 and stats.reopened == 1


def test_two_sale_dates_for_one_house_in_one_run_ship_once():
    """Seen live: 4204 Burma Rd, one firm saying 10/15 and another 11/12. One
    owner, one phone call -- shipping both pays to trace the same person twice."""
    book = _ledger()
    rows = [L(source="foreclosure_hotline", sale_date=date(2026, 10, 15)),
            L(source="logs_legal", sale_date=date(2026, 11, 12))]
    ship, stats, _ = ledger_mod.apply(book, rows, today=TODAY, run_date="2026-09-22")
    assert len(ship) == 1
    assert ship[0].sale_date == date(2026, 10, 15), "the nearest auction wins"
    assert stats.second_events == 1
    assert stats.suppressed[0]["Verdict"] == ledger_mod.SECOND_EVENT


def test_the_ledger_key_ignores_the_case_number():
    """Any publisher renumbering would otherwise make all its listings look new."""
    a, b = L(case_number="OLD-1"), L(case_number="BRAND-NEW-FORMAT-9")
    assert ledger_mod.Ledger.key(a) == ledger_mod.Ledger.key(b)


def test_an_unverified_address_ships_flagged_and_only_once():
    """The operator fixes it in the file; the ledger keeps it from shipping twice."""
    book = _ledger()
    row = L(zip="")
    ship, stats, verdicts = ledger_mod.apply(
        book, [row], today=TODAY, run_date="2026-09-22",
        unverified={id(row): "no ZIP code"},
    )
    assert ship == [row] and stats.flagged == 1 and stats.new == 1
    ledger_mod.commit(book, verdicts, run_date="2026-09-22")

    again = L(zip="")
    ship, stats, _ = ledger_mod.apply(
        book, [again], today=TODAY, run_date="2026-09-23",
        unverified={id(again): "no ZIP code"},
    )
    assert ship == [] and stats.flagged == 0 and stats.known == 1


def test_a_zipless_row_finds_the_house_already_shipped_with_a_zip():
    """4313 Mannington Dr: shipped once with a ZIP borrowed in the merge, then
    the ZIP-less publisher's row stopped merging when the other firm moved the
    sale date. It is the same house and must not ship again."""
    book = _ledger()
    first = L(street="4313 Mannington Dr", zip="37917", state="TN", county="Knox")
    _, _, verdicts = ledger_mod.apply(book, [first], today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, verdicts, run_date="2026-09-22")

    bare = L(street="4313 Mannington Drive", zip="", city="", state="TN", county="Knox")
    ship, stats, verdicts = ledger_mod.apply(book, [bare], today=TODAY, run_date="2026-09-24")
    assert ship == [] and stats.known == 1
    ledger_mod.commit(book, verdicts, run_date="2026-09-24")
    assert len(book.entries) == 1

    elsewhere = L(street="4313 Mannington Dr", zip="", state="TN", county="Shelby")
    ship, _, _ = ledger_mod.apply(book, [elsewhere], today=TODAY, run_date="2026-09-24")
    assert ship == [elsewhere]


def test_a_zipless_row_matching_two_houses_stays_new():
    book = _ledger()
    rows = [L(street="9 Oak St", zip="37917", state="TN", county="Knox"),
            L(street="9 Oak St", zip="37918", state="TN", county="Knox")]
    _, _, verdicts = ledger_mod.apply(book, rows, today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, verdicts, run_date="2026-09-22")
    bare = L(street="9 Oak St", zip="", state="TN", county="Knox")
    ship, _, _ = ledger_mod.apply(book, [bare], today=TODAY, run_date="2026-09-24")
    assert ship == [bare]


def test_a_zipless_key_is_scoped_to_state_and_county():
    """One ledger serves every state; a bare street must not collide across them."""
    tn = L(street="123 Main St", zip="", state="TN", county="Shelby")
    al = L(street="123 Main St", zip="", state="AL", county="Shelby")
    assert ledger_mod.Ledger.key(tn) != ledger_mod.Ledger.key(al)
    # ...while a ZIP-bearing key is exactly what it always was.
    assert ledger_mod.Ledger.key(L()) == notes.normalize.property_key(
        "805 Lance Blvd", "", "35206")


def test_flagged_rows_lead_the_file_and_pass_the_self_check():
    out = Path(tempfile.mkdtemp())
    good, bad = L(), L(street="707 Old Elizabethon Hwy", city="", zip="")
    path = writers.write_skiptrace_csv(
        [good, bad], out, "AL", "2026-09-22", {},
        flags={id(bad): "no ZIP code"},
    )
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0]["Property Street"] == "707 Old Elizabethon Hwy"
    assert rows[0]["Notes"].startswith("REVIEW ADDRESS (no ZIP code). ")
    assert not rows[1]["Notes"].startswith("REVIEW")


def test_a_blank_zip_without_the_flag_still_fails_the_self_check():
    out = Path(tempfile.mkdtemp())
    try:
        writers.write_skiptrace_csv([L(zip="")], out, "AL", "2026-09-22", {})
    except writers.SkipTraceCheckFailed:
        return
    raise AssertionError("an unflagged blank ZIP was accepted")


def test_every_suppression_is_written_down():
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L()], today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")
    _ship, stats, _ = ledger_mod.apply(book, [L()], today=TODAY, run_date="2026-09-24")
    assert len(stats.suppressed) == 1
    assert set(stats.suppressed[0]) >= {"Property Key", "Verdict", "Street", "Reason"}


# ── what may and may not be shipped ────────────────────────────────────

def test_a_source_supplied_zip_does_not_need_smarty():
    """Holding these back because an optional enricher has no token would make
    the whole pipeline useless until a credential arrives."""
    assert smarty.unverified_reason(L()) == ""


def test_a_missing_zip_or_county_is_held():
    assert "ZIP" in smarty.unverified_reason(L(zip=""))
    assert "county" in smarty.unverified_reason(L(county=""))


def test_an_absent_smarty_verdict_is_not_evidence():
    assert smarty.unverified_reason(L(smarty={})) == ""
    assert "not deliverable" in smarty.unverified_reason(L(smarty={"dpv_match_code": "N"}))


def test_a_complete_row_is_never_sent_to_smarty():
    """The credit-conservation gate. A row that already carries a ZIP and a
    county has nothing to gain from a paid lookup."""
    assert smarty.needs_lookup(L()) == ""
    assert smarty.needs_lookup(L(zip="")) == "no ZIP"
    assert smarty.needs_lookup(L(county="")) == "no county"


def test_resolve_bills_nothing_when_every_row_is_complete():
    """Proven by giving resolve credentials that would fail if it used them."""
    class _Cache:
        def get(self, k): raise AssertionError("cache consulted for a complete row")
        def put(self, *a): raise AssertionError("cache written for a complete row")
        def save(self): pass
    stats = smarty.resolve([L(), L()], cache=_Cache(), state="AL",
                           auth_id="bogus", auth_token="bogus")
    assert stats.attempted == 0
    assert stats.already_complete == 2


def test_verify_all_overrides_the_gate():
    class _Cache:
        def __init__(self): self.asked = 0
        def get(self, k):
            self.asked += 1
            return {"ok": True, "result": {"zip": "35206", "county": "Jefferson"}}
        def put(self, *a): pass
        def save(self): pass
    cache = _Cache()
    stats = smarty.resolve([L(), L()], cache=cache, state="AL",
                           only_incomplete=False)
    assert cache.asked == 2
    assert stats.already_complete == 0


def test_a_failed_source_cannot_leave_yesterdays_csv_behind(tmp=None):
    """The folder is named for the date, so a re-run lands in the same one. A
    source that fails writes nothing, so without a clear-down its PREVIOUS file
    survives inside a folder that looks current -- stale rows an operator would
    skip trace as fresh."""
    import tempfile, pathlib
    root = pathlib.Path(tempfile.mkdtemp())
    old_root = writers.ROOT
    writers.ROOT = root
    try:
        d = writers.run_dir("AL", "2026-01-02", complete=True)
        d.mkdir(parents=True)
        (d / "foreclosure_hotline.csv").write_text("stale,rows\n1,2\n", encoding="utf-8")
        (d / "alabama_skiptrace_2026-01-02.csv").write_text("earlier\n", encoding="utf-8")
        out = writers.prepare_run_dir("AL", "2026-01-02", ["foreclosure_hotline"])
        assert not (out / "foreclosure_hotline.csv").exists()
        # The day's skip-trace file is NOT a per-run view: its rows are already
        # recorded as shipped in the ledger, so clearing it loses them for good
        # (it did, once, on 2026-10-05). It survives and is added to.
        assert (out / "alabama_skiptrace_2026-01-02.csv").exists()
    finally:
        writers.ROOT = old_root


def test_an_incomplete_folder_cannot_block_the_rename():
    """If an _INCOMPLETE folder from an earlier attempt survives, the later
    rename silently does nothing and a partial run wears a clean name."""
    import tempfile, pathlib
    root = pathlib.Path(tempfile.mkdtemp())
    old_root = writers.ROOT
    writers.ROOT = root
    try:
        marked = writers.run_dir("AL", "2026-01-02", complete=False)
        marked.mkdir(parents=True)
        (marked / "brock_scott.csv").write_text("stale\n", encoding="utf-8")
        out = writers.prepare_run_dir("AL", "2026-01-02", ["brock_scott"])
        assert out == writers.run_dir("AL", "2026-01-02", complete=True)
        assert not marked.exists(), "the _INCOMPLETE folder must be freed up"
        assert not (out / "brock_scott.csv").exists()
    finally:
        writers.ROOT = old_root


def test_spacing_is_not_a_county_mismatch():
    """Publishers write DeKalb where Smarty returns De Kalb. Treating that as a
    mismatch holds a good lead out of the file for a space."""
    row = L(county="DeKalb")
    smarty._apply(row, {"county": "De Kalb", "zip": "35951"}, "AL")
    assert row.warnings == []
    assert smarty.unverified_reason(row) == ""

    row2 = L(county="St. Clair")
    smarty._apply(row2, {"county": "St Clair", "zip": "35004"}, "AL")
    assert row2.warnings == []

    real = L(county="Jefferson")
    smarty._apply(real, {"county": "Shelby", "zip": "35007"}, "AL")
    assert any("resolves to" in w for w in real.warnings)


def test_a_county_mismatch_is_held():
    row = L()
    row.warnings.append("the source says Jefferson County but the address "
                        "resolves to Shelby County")
    assert "resolves to" in smarty.unverified_reason(row)


# ── the written file must be uploadable ────────────────────────────────

def _write(rows, tmp):
    return writers.write_skiptrace_csv(rows, tmp, "AL", "2026-09-22",
                                       {"brock_scott": "https://brockandscott.com/x"})


def test_skiptrace_csv_has_exactly_the_agreed_columns():
    tmp = Path(tempfile.mkdtemp())
    path = _write([L()], tmp)
    header = path.read_text(encoding="utf-8-sig").splitlines()[0]
    assert header.lstrip("﻿").split(",") == [
        "Notes", "Property Street", "Property City", "Property State",
        "Property Zip Code", "Foreclosure Case Number", "APN"]


def test_the_self_check_catches_a_blank_zip():
    tmp = Path(tempfile.mkdtemp())
    try:
        _write([L(zip="")], tmp)
    except writers.SkipTraceCheckFailed as exc:
        assert "Zip" in str(exc)
    else:
        raise AssertionError("a blank ZIP must fail the read-back, not ship")


def test_the_self_check_catches_a_wrong_state():
    tmp = Path(tempfile.mkdtemp())
    try:
        _write([L(state="GA")], tmp)
    except writers.SkipTraceCheckFailed as exc:
        assert "Property State" in str(exc)
    else:
        raise AssertionError("an out-of-state row must fail the read-back")


def test_the_unit_travels_with_the_street_and_stays_separable():
    """A bare appended unit reads as part of the street name.

    "219 Pleasure Point Rd B3" looks to a skip-trace vendor like a road
    called "Rd B3"; the USPS secondary-unit marker keeps the two apart
    while still shipping in the one Property Street column the agreed
    six-column format allows.
    """
    tmp = Path(tempfile.mkdtemp())
    path = _write([L(street="219 Pleasure Point Rd", unit="B3")], tmp)
    body = path.read_text(encoding="utf-8-sig")
    assert "219 Pleasure Point Rd # B3" in body



# ── LOGS: blocked host page, cached Power BI key ──────────────────────


class _BlockedPageHttp:
    """The host page is behind a challenge; the cached key's cluster is dead."""

    def __init__(self):
        self.urls = []

    def get(self, source_key, url, **kw):
        from foreclosure_listings import snapshots
        from foreclosure_listings.models import SourceBlocked, SourceFetchError
        self.urls.append(url)
        if "logs.com" in url:
            raise SourceBlocked(f"{url} returned 403")
        if "app.powerbi.com" in url:
            html = b'"https://wabi-us-x-primary-redirect.analysis.windows.net"'
            return snapshots.make_doc(source_key, "html", url, html)
        raise SourceFetchError(f"{url} returned 404")


def _logs_ctx():
    from foreclosure_listings.models import FetchContext
    return FetchContext(state="AL", run_date="2026-09-28",
                        window_start=date(2026, 10, 5), http=_BlockedPageHttp())


def _with_cache(entry):
    from foreclosure_listings.states.al.sources import logs_legal
    cache = Path(tempfile.mkdtemp()) / "powerbi_embeds.json"
    if entry:
        powerbi.save_embed(cache, "AL/logs_legal", *entry)
    logs_legal._embed_cache = lambda: cache
    return logs_legal


def test_embed_cache_round_trips():
    cache = Path(tempfile.mkdtemp()) / "e.json"
    assert powerbi.load_embed(cache, "AL/logs_legal") is None
    powerbi.save_embed(cache, "AL/logs_legal", "k1", "https://app.powerbi.com/view?r=x", "2026-09-25")
    powerbi.save_embed(cache, "GA/logs_legal", "k2", "https://app.powerbi.com/view?r=y", "2026-09-26")
    got = powerbi.load_embed(cache, "AL/logs_legal")
    assert got == {"key": "k1", "embed_url": "https://app.powerbi.com/view?r=x",
                   "seen_on": "2026-09-25"}


def test_blocked_page_with_no_cached_key_stays_blocked():
    from foreclosure_listings.models import SourceBlocked
    logs_legal = _with_cache(None)
    try:
        logs_legal.fetch(_logs_ctx())
    except SourceBlocked as exc:
        assert "403" in str(exc)
    else:
        raise AssertionError("a blocked page with no cache must stay blocked")


def test_a_dead_cached_key_says_the_report_was_republished():
    """A stale key must fail loudly as blocked, never read as an empty report."""
    from foreclosure_listings.models import SourceBlocked
    logs_legal = _with_cache(("k1", "https://app.powerbi.com/view?r=x", "2026-09-25"))
    ctx = _logs_ctx()
    try:
        logs_legal.fetch(ctx)
    except SourceBlocked as exc:
        assert "2026-09-25" in str(exc) and "republished" in str(exc)
    else:
        raise AssertionError("a cached key that no longer answers must raise")
    assert any("app.powerbi.com" in u for u in ctx.http.urls),         "the cached embed link was never tried"


def test_cached_key_run_is_flagged_in_the_summary():
    """A run read with a cached key must say so, not pass as a clean OK."""
    from foreclosure_listings import snapshots
    from foreclosure_listings.models import ParseContext
    from foreclosure_listings.states.al.sources import logs_legal

    values = ["Baldwin", "10/15/26", 1792022400000, "123 Main St, Foley, AL 36535",
              "100000.00", "11:00 AM", "CV-2026-1", "Active", None, "Foreclosure"]
    dm0 = [{"S": [{"N": f"G{i}"} for i in range(len(values))], "C": values}]
    body = json.dumps(_payload(dm0, {}, logs_legal.COLUMNS)).encode()
    doc = snapshots.make_doc("logs_legal", "json", "https://x/querydata", body, seq=3)
    doc.request["result_page"] = 1
    doc.request["embed_from_cache"] = {"seen_on": "2026-09-25",
                                       "reason": "page returned 403"}
    out = logs_legal.parse([doc], ParseContext(state="AL", run_date="2026-09-28",
                                               window_start=date(2026, 10, 5)))
    assert any("2026-09-25" in n and "403" in n for n in out.notes), out.notes

    del doc.request["embed_from_cache"]
    clean = logs_legal.parse([doc], ParseContext(state="AL", run_date="2026-09-28",
                                                 window_start=date(2026, 10, 5)))
    assert clean.notes == []


def test_a_second_run_on_the_same_day_adds_to_the_file_instead_of_replacing_it():
    """The ledger already counts the first run's rows as shipped, so a rewrite
    would drop them from the day's file and they would never ship at all."""
    import tempfile, pathlib
    from foreclosure_listings import writers
    from foreclosure_listings.models import Listing

    def lst(street, zipcode):
        return Listing(source="x", street=street, city="Memphis", state="TN",
                       zip=zipcode, county="Shelby", sale_date=date(2026, 11, 3))

    with tempfile.TemporaryDirectory() as tmp:
        old_root = writers.ROOT
        writers.ROOT = pathlib.Path(tmp)
        try:
            out = writers.prepare_run_dir("TN", "2026-10-05", ["x"])
            first = writers.write_skiptrace_csv([lst("1 Sample Dr", "38125")], out, "TN",
                                                "2026-10-05", {})
            # The second run goes through the same start-of-run step a real one does.
            assert writers.prepare_run_dir("TN", "2026-10-05", ["x"]) == out
        finally:
            writers.ROOT = old_root
        writers.write_skiptrace_csv([lst("2 Sample Dr", "38118"),
                                     lst("1 SAMPLE DRIVE", "38125")], out, "TN",
                                    "2026-10-05", {})
        rows = first.read_text(encoding="utf-8-sig").splitlines()[1:]
        assert len(rows) == 2, rows                 # kept the morning row, no repeat
        assert "1 Sample Dr" in rows[0] and "2 Sample Dr" in rows[1]
        # A rerun that finds nothing new leaves the day's file intact.
        writers.write_skiptrace_csv([], out, "TN", "2026-10-05", {})
        assert len(first.read_text(encoding="utf-8-sig").splitlines()) == 3


def test_states_can_be_repeated_comma_listed_or_all():
    from foreclosure_listings import run as r

    def states(*argv):
        ns = r.build_parser().parse_args(list(argv))
        return r.parse_states(",".join(ns.state or ["AL"]))

    assert states() == ["AL"]
    assert states("--state", "AL", "--state", "TN") == ["AL", "TN"]
    assert states("--state", "al,tn") == ["AL", "TN"]
    assert set(states("--state", "all")) >= {"AL", "TN"}
    assert r.combine_exit_codes([0, 1, 0]) == 1
    assert r.combine_exit_codes([3, 4]) == 4      # integrity outranks blocked
    try:
        r.parse_states("AL,ZZ")
    except ValueError:
        return
    raise AssertionError("an unknown state was accepted")


def _combined_sandbox():
    """Point the all-states folder at a temp dir; returns (tmpdir, restore)."""
    import tempfile, pathlib
    from foreclosure_listings import writers

    tmp = tempfile.TemporaryDirectory()
    old = writers.SKIPTRACE_ROOT
    writers.SKIPTRACE_ROOT = pathlib.Path(tmp.name) / "SkipTrace"

    def restore():
        writers.SKIPTRACE_ROOT = old
        tmp.cleanup()
    return restore


def _row(street, zipcode, state, county="Knox", flag=""):
    from foreclosure_listings import writers
    l = Listing(source="x", street=street, city="Town", state=state, zip=zipcode,
                county=county, sale_date=date(2026, 11, 3), case_number="C-1")
    flags = {id(l): flag} if flag else {}
    return writers.skiptrace_rows([l], state, {}, flags=flags)[0]


def _read(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def test_combined_files_are_named_for_the_day_in_mm_dd_yyyy():
    skip, review = writers.combined_paths("2026-10-13")
    assert skip.name == "All_States_Foreclosure_Skiptrace_10-13-2026.csv"
    assert review.name == "Need_review_10-13-2026.csv"
    assert skip.parent.name == review.parent.name == "SkipTrace"


def test_combined_splits_review_rows_out_and_accumulates_states():
    restore = _combined_sandbox()
    try:
        writers.append_combined([_row("1 Elm St", "37919", "TN"),
                                 _row("2 Oak St", "", "TN", flag="no ZIP")], "2026-10-13")
        info = writers.append_combined([_row("3 Pine St", "01040", "MA", "Hampden")],
                                       "2026-10-13")
        skip, review = _read(info["skiptrace_csv"]), _read(info["review_csv"])
        assert [r["Property State"] for r in skip] == ["TN", "MA"]
        assert len(review) == 1 and review[0]["Review Reason"] == "no ZIP"
        assert not review[0]["Notes"].startswith(writers.REVIEW_PREFIX)
        assert list(review[0].keys()) == writers.REVIEW_COLUMNS
        assert writers.REVIEW_COLUMNS[-2:] == ["APN", "Review Reason"]
        assert list(skip[0].keys()) == writers.SKIPTRACE_COLUMNS
        assert info["skiptrace_added"] == 1 and info["review_added"] == 0
    finally:
        restore()


def test_rerunning_a_state_never_duplicates_a_combined_row():
    restore = _combined_sandbox()
    try:
        rows = [_row("1 Elm St", "37919", "TN"), _row("2 Oak St", "", "TN", flag="no ZIP")]
        writers.append_combined(rows, "2026-10-13")
        info = writers.append_combined(rows, "2026-10-13")
        assert info["skiptrace_rows"] == 1 and info["review_rows"] == 1
        assert info["skiptrace_added"] == 0 and info["review_added"] == 0
    finally:
        restore()


def test_the_same_street_in_two_states_is_two_rows():
    restore = _combined_sandbox()
    try:
        writers.append_combined([_row("9 Main St", "", "TN", flag="no ZIP")], "2026-10-13")
        info = writers.append_combined([_row("9 Main St", "", "AL", "Mobile",
                                             flag="no ZIP")], "2026-10-13")
        assert info["review_rows"] == 2
    finally:
        restore()


def test_a_review_row_already_on_file_is_not_also_added_as_clean():
    """Once the operator has a row in the review file, a later run that now
    has a clean version of it must not put the house in both files."""
    restore = _combined_sandbox()
    try:
        writers.append_combined([_row("4 Ash St", "37919", "TN", flag="county mismatch")],
                                "2026-10-13")
        info = writers.append_combined([_row("4 Ash St", "37919", "TN")], "2026-10-13")
        assert info["skiptrace_rows"] == 0 and info["review_rows"] == 1
    finally:
        restore()


def test_the_combined_self_check_refuses_a_review_row_in_the_skiptrace_file():
    restore = _combined_sandbox()
    try:
        skip, _ = writers.combined_paths("2026-10-13")
        writers._write_rows(skip, writers.SKIPTRACE_COLUMNS,
                            [_row("2 Oak St", "", "TN", flag="no ZIP")])
        try:
            writers.check_skiptrace_csv(skip, {"TN", "AL"}, expected_rows=1, flagged=False)
        except writers.SkipTraceCheckFailed as exc:
            assert "REVIEW ADDRESS" in str(exc)
            return
        raise AssertionError("a review row passed the skip-trace file check")
    finally:
        restore()


def test_apn_column_carries_the_parcel_where_a_source_has_one():
    """APN is the last skip-trace column: the source's parcel, else SiftMap's,
    else blank. A "multiple parcels" label is not an APN."""
    def row(raw=None, siftmap=None):
        l = Listing(source="x", street="1 Elm St", city="Town", state="FL", zip="32301",
                    county="Leon", sale_date=date(2026, 11, 3), case_number="C-1",
                    raw=raw or {}, siftmap=siftmap or {})
        return writers.skiptrace_rows([l], "FL", {})[0]
    assert writers.SKIPTRACE_COLUMNS[-1] == "APN"
    assert row({"parcel_id": "41-01-50-00N-001.0"})["APN"] == "41-01-50-00N-001.0"
    assert row({}, {"apn": "095M B 08011"})["APN"] == "095M B 08011"
    assert row({"parcel_id": "MULTIPLE PARCELS"})["APN"] == ""
    assert row()["APN"] == ""


def test_a_same_day_file_written_before_the_apn_column_still_merges():
    restore = _combined_sandbox()
    try:
        skip, _ = writers.combined_paths("2026-10-13")
        legacy = [c for c in writers.SKIPTRACE_COLUMNS if c != "APN"]
        writers._write_rows(skip, legacy, [_row("1 Elm St", "37919", "TN")])
        info = writers.append_combined([_row("3 Pine St", "01040", "MA", "Hampden")],
                                       "2026-10-13")
        assert info["skiptrace_rows"] == 2
        assert list(_read(info["skiptrace_csv"])[0].keys()) == writers.SKIPTRACE_COLUMNS
    finally:
        restore()


def test_ma_logs_report_reads_its_own_columns():
    """The MA report's typed SALE_DATE is the CURRENT date, the case is
    CASE_FILE_NUMB, and addresses chain 'aka' units and '(Town)' qualifiers."""
    from foreclosure_listings.firms import logs_legal as firm
    from foreclosure_listings.states.ma import SOURCES
    from foreclosure_listings.states.ma.counties import INDEX

    spec = next(s for s in SOURCES if s.key == "logs_legal")
    impl = firm.LogsLegalSalesReport(spec, INDEX)
    nov2 = 1793577600000                    # 2026-11-02 00:00 UTC
    row = {"COUNTY_NAME": "Bristol", "Sale Date": "11/02/26", "SALE_DATE": nov2,
           "ORIGINAL_SALE_DATE": 1781481600000, "SALE_TIME": 1791806400000,
           "FULL_ADDRESS": "450 Somerset Avenue Unit No. 9 aka Unit No. 4-9 aka "
                           "Unit No. 409, Hyde Park (Boston), Massachusetts 02780",
           "CASE_FILE_NUMB": "25-050866", "STATUS_NAME": "DELAYED",
           "AUCTIONEER": "Baystate Auction Co., Inc", "CASE_TYPE_NAME": "Foreclosure"}
    l, code, detail = impl._to_listing(row, "sha", 0)
    assert l is not None, (code, detail)
    assert (l.street, l.unit, l.city, l.state, l.zip) == (
        "450 Somerset Avenue", "9", "Hyde Park", "MA", "02780")
    assert l.sale_date == date(2026, 11, 2) and l.case_number == "25-050866"
    assert not l.filter_reason

    dead = dict(row, STATUS_NAME="ON TERMINAL HOLD")
    assert "TERMINAL" in impl._to_listing(dead, "sha", 0)[0].filter_reason
    gone = dict(row, **{"Sale Date": "11/06/26 Cancelled"})
    assert "cancelled" in impl._to_listing(gone, "sha", 0)[0].filter_reason


def test_a_partial_rerun_keeps_the_other_sources_and_merges_the_summary():
    """--sources re-runs a few sources into today's folder. It must not wipe the other sources'
    files or the run-wide files, and the verdict has to describe every source."""
    import tempfile, pathlib
    from foreclosure_listings.models import RunResult, SourceResult
    head = "﻿Source,Case Number,Sale Date,County,Street,City,Reason\n"
    root = pathlib.Path(tempfile.mkdtemp())
    old_root = writers.ROOT
    writers.ROOT = root
    try:
        marked = writers.run_dir("PA", "2026-01-02", complete=False)
        marked.mkdir(parents=True)
        (marked / "alpha.csv").write_text("alpha rows\n", encoding="utf-8")
        (marked / "beta.csv").write_text("stale beta\n", encoding="utf-8")
        first = RunResult(state="PA", run_date="2026-01-02", out_dir=str(marked), sources=[
            SourceResult(key="alpha", status="ok", rows_seen=10, listings=9, new_listings=5),
            SourceResult(key="beta", status="blocked", detail="429")],
            deliverable={"new": 5, "known": 1})
        writers.write_manifest(first, marked)
        (marked / "_filtered.csv").write_text(
            head + "alpha,1,2026-02-01,X,1 A St,T,early\nbeta,2,2026-02-01,X,2 B St,T,old beta\n",
            encoding="utf-8")
        prior = writers.load_prior(marked)
        out = writers.prepare_run_dir("PA", "2026-01-02", ["beta"], partial=True)
        assert out == writers.run_dir("PA", "2026-01-02", complete=True)
        assert (out / "alpha.csv").read_text(encoding="utf-8") == "alpha rows\n"   # untouched
        assert not (out / "beta.csv").exists()                                      # stale, cleared
        assert (out / "run_manifest.json").exists() and (out / "_filtered.csv").exists()
        second = RunResult(state="PA", run_date="2026-01-02", out_dir=str(out), sources=[
            SourceResult(key="beta", status="ok", rows_seen=4, listings=3, new_listings=2)],
            deliverable={"new": 2, "known": 0})
        (out / "_filtered.csv").write_text(head + "beta,3,2026-02-01,X,3 B St,T,new beta\n",
                                           encoding="utf-8")
        writers.merge_partial(second, out, prior, {"beta"})
        assert [s.key for s in second.sources] == ["alpha", "beta"]
        assert second.complete, "beta is ok now, so the whole folder is complete"
        assert second.deliverable["new"] == 7
        rows = list(csv.DictReader(open(out / "_filtered.csv", encoding="utf-8-sig")))
        assert [r["Reason"] for r in rows] == ["early", "new beta"], rows   # old beta row replaced
    finally:
        writers.ROOT = old_root


def test_unit_no_is_not_the_unit():
    from foreclosure_listings import normalize
    assert normalize.extract_unit("79 High Pine Circle Unit No.79") == (
        "79 High Pine Circle", "79")
    assert normalize.extract_unit("11 River Road Unit 11") == ("11 River Road", "11")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
