"""Notes, Power BI decoding, cross-source merge, the ledger, and the CSV check.

These cover the parts of the pipeline where a bug produces a plausible-looking
wrong answer rather than a crash: a Notes line with the wrong auction date, a
Power BI column shifted by one row, an owner skip traced twice, a ledger that
hides a live listing.

No network. Run: python tests/test_foreclosure_listings_pipeline.py  (or pytest)
"""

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


def test_a_postponed_sale_is_an_update_not_a_new_lead():
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 15))],
                                  today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")

    ship, stats, _ = ledger_mod.apply(book, [L(sale_date=date(2026, 11, 12))],
                                      today=TODAY, run_date="2026-09-24")
    assert ship == [], "the owner has not changed; the contact was already bought"
    assert stats.rescheduled == 1
    assert stats.updates and stats.updates[0]["New Sale Date"] == date(2026, 11, 12)


def test_reemit_rescheduled_overrides_it():
    book = _ledger()
    _s, _st, v = ledger_mod.apply(book, [L(sale_date=date(2026, 10, 15))],
                                  today=TODAY, run_date="2026-09-22")
    ledger_mod.commit(book, v, run_date="2026-09-22")
    ship, _stats, _ = ledger_mod.apply(book, [L(sale_date=date(2026, 11, 12))],
                                       today=TODAY, run_date="2026-09-24",
                                       reemit_rescheduled=True)
    assert len(ship) == 1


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


def test_an_unverified_address_never_enters_the_ledger():
    """So the next run tries it again once the source publishes a better line."""
    book = _ledger()
    row = L(zip="")
    ship, stats, verdicts = ledger_mod.apply(
        book, [row], today=TODAY, run_date="2026-09-22",
        unverified={id(row): "no ZIP code"},
    )
    assert ship == [] and stats.unverified_skipped == 1
    ledger_mod.commit(book, verdicts, run_date="2026-09-22")
    assert book.entries == {}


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
        (d / "al_skiptrace_2026-01-02.csv").write_text("stale\n", encoding="utf-8")
        out = writers.prepare_run_dir("AL", "2026-01-02", ["foreclosure_hotline"])
        assert not (out / "foreclosure_hotline.csv").exists()
        assert not list(out.glob("*_skiptrace_*.csv"))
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
        "Property Zip Code", "Foreclosure Case Number"]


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


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
