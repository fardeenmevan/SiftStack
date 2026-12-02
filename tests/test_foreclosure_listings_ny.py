"""New York source pack, offline.

Every notice below is SYNTHETIC: it reproduces the wording, line-breaking and
layout quirks the live notices had on 2026-12-02, with invented people and
addresses. The repo is public and a captured notice is a real owner's home.

Quirks pinned here, each of which changed a line of extraction code:

- Newspapers hyphenate across columns ("Ref- eree", "De- cember").
- The courthouse and the law firm have street addresses in the same notice,
  and "located at" introduces the COURTHOUSE (a Queens notice shipped the
  courthouse as the property until strong cues were ranked above weak ones).
- "Park" and "Forest" are street suffixes AND street names ("2454 Forest Avenue").
- "(Town of Eastchester)" between the city and the state hid the city.
- A summons mentions a mortgaged premises and sells nothing.
- Each notice is republished weekly as its own record; a sale that moves shows
  up as a later republication with a different date. That is the whole
  publication-history requirement.
- A paper prints "E2025" where another prints "E2025-1360CV".
- A verdict changes a notice's street, so it must not change its group.

Run: python tests/test_foreclosure_listings_ny.py   (or pytest)
"""

import json
import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import snapshots  # noqa: E402
from foreclosure_listings.models import ParseContext  # noqa: E402
from foreclosure_listings.states.ny import extract as ex  # noqa: E402
from foreclosure_listings.states.ny import history, review  # noqa: E402
from foreclosure_listings.states.ny.counties import COUNTIES, canonical, first_county_in  # noqa: E402
from foreclosure_listings.states.ny.sources import column_ny as mod  # noqa: E402

CTX = ParseContext(state="NY", run_date="2026-12-02", window_start=date(2026, 12, 9))


def _notice(county="Dutchess", street="12 Maple Lane, Poughkeepsie, NY 12601", sale="December 17, 2026",
            index="2024-50001", pub="2026-11-20", nid="n1", extra="", head=None):
    head = head or f"REFEREE'S NOTICE OF SALE IN FORECLOSURE SUPREME COURT - COUNTY OF {county.upper()}"
    text = (f"{head} EXAMPLE BANK, N.A., Plaintiff - against - JANE DOE, et al Defendant(s). "
            f"Pursuant to a Judgment of Foreclosure and Sale entered on April 18, 2025, I, the undersigned "
            f"Referee will sell at public auction at the {county} County Courthouse, 1 Court Street, "
            f"Somewhere, NY 10000 on {sale} at 2:00 PM. Premises known as {street}. "
            f"Approximate amount of lien $71,503.12. Index No. {index}. {extra}")
    d = datetime.strptime(pub, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return {"id": nid, "text": text, "publishedtimestamp": int(d.timestamp() * 1000),
            "county": county, "noticetype": "Legal Notice", "newspapername": "Example Gazette",
            "pdfurl": "", "state": "New York"}


def _docs(notices, verdicts=None, prior=None, scope="2026-11-13"):
    payload = {"scope_start": scope, "fetch_start": "2026-10-16", "end": "2026-12-02",
               "per_query": {}, "results": notices}
    return [
        snapshots.make_doc("column_ny", "json", mod.URL_NOTICES, json.dumps(payload).encode()),
        snapshots.make_doc("column_ny", "json", mod.URL_HISTORY, json.dumps({"properties": prior or {}}).encode()),
        snapshots.make_doc("column_ny", "json", mod.URL_REVIEW, json.dumps(verdicts or {}).encode()),
    ]


# ── extraction ─────────────────────────────────────────────────────────


def test_clean_joins_column_hyphenation():
    t = ex.clean("the undersigned Ref- eree will sell on De- cember 9, 2026 at the Court- house")
    assert "Referee" in t and "December 9, 2026" in t and "Courthouse" in t


def test_clean_keeps_real_hyphens():
    assert "Plaintiff - against" in ex.clean("Plaintiff - against JANE DOE")
    assert "2024-50001" in ex.clean("Index No. 2024-50001")


def test_basic_address_and_date():
    e = ex.extract(_notice(street="52 Crestview Drive West, Pine City, NY 14871")["text"])
    assert (e["street"], e["city"], e["zip"]) == ("52 Crestview Drive West", "Pine City", "14871")
    assert e["sale_date"] == date(2026, 12, 17) and e["sale_time"] == "2:00 PM"
    assert e["index_no"] == "2024-50001" and not e["missing"]


def test_sale_date_is_not_the_judgment_date():
    # The judgment ("entered on April 18, 2025") always comes first in the text.
    assert ex.extract(_notice()["text"])["sale_date"] == date(2026, 12, 17)


def test_strong_cue_beats_courthouse_located_at():
    text = ("NOTICE OF SALE SUPREME COURT QUEENS COUNTY Pursuant to a Judgment of Foreclosure and Sale "
            "I will sell at public auction at the Queens County Courthouse located at 88-11 Example Boulevard, "
            "Jamaica, NY 11435 on December 11, 2026 at 10:00 AM, premises known as 12408 7th Avenue, "
            "College Point, NY 11356. Index No. 700001/2020")
    e = ex.extract(text)
    assert e["street"] == "12408 7th Avenue" and e["city"] == "College Point"


def test_suffix_that_is_also_a_street_name():
    e = ex.extract(_notice(street="2454 Forest Avenue, Niagara Falls, NY 14301")["text"])
    assert e["street"] == "2454 Forest Avenue"
    e = ex.extract(_notice(street="201 Park Drive, Eastchester, (Town of Eastchester) NY 10709")["text"])
    assert (e["street"], e["city"], e["zip"]) == ("201 Park Drive", "Eastchester", "10709")


def test_route_unit_and_manhattan():
    assert ex.extract(_notice(street="671 State Route 49, Constantia, NY 13028")["text"])["street"] == "671 State Route 49"
    e = ex.extract(_notice(street="130 Example Street 5b, New York, NY 10038")["text"])
    assert e["street"].endswith("5b") and e["city"] == "New York"
    e = ex.extract(_notice(street="46 Example Street, UNIT 4W, NEW YORK, NY 10013")["text"])
    assert e["city"].title() == "New York" and e["zip"] == "10013"


def test_suffix_word_inside_the_street_name():
    e = ex.extract(_notice(street="9 Lake Region Boulevard, Monroe, NY 10950")["text"])
    assert (e["street"], e["city"], e["zip"]) == ("9 Lake Region Boulevard", "Monroe", "10950")
    e = ex.extract(_notice(street="15 Mill Pond Road West, Warwick, NY 10990")["text"])
    assert e["street"] == "15 Mill Pond Road West"


def test_street_with_no_suffix_after_a_strong_cue():
    e = ex.extract(_notice(street="5763 Sodus Shores, Sodus, NY 14551")["text"])
    assert (e["street"], e["city"], e["zip"]) == ("5763 Sodus Shores", "Sodus", "14551")
    # but never from a weak cue: that is how the courthouse gets picked up
    weak = ("NOTICE OF SALE Judgment of Foreclosure and Sale will sell at public auction on December 9, 2026 at the "
            "hall located at 54 Broad, Lyons, NY 14489")
    assert "street" in ex.extract(weak)["missing"]


def test_alias_is_stepped_over_for_the_city():
    e = ex.extract(_notice(street="97 Route 139 a/k/a 97 Example Street, Somers, NY 10536")["text"])
    assert e["street"] == "97 Route 139" and e["city"] == "Somers" and e["zip"] == "10536"


def test_summons_is_not_a_sale():
    summons = ("SUPREME COURT OF THE STATE OF NEW YORK COUNTY OF MONROE SUMMONS Plaintiff designates Monroe as the "
               "place of trial based on the location of the mortgaged premises in this action. action to foreclose "
               "a mortgage")
    assert not ex.is_sale_notice(summons)
    assert ex.is_sale_notice(_notice()["text"])
    assert not ex.is_sale_notice("Garagemans Lien sale 12/7/26 at 3:00PM 1 Example Rd Newburgh NY a 2016 sedan")


def test_cooperative_is_flagged():
    t = ("NOTICE OF PUBLIC AUCTION - FORECLOSURE SALE OF COOPERATIVE APARTMENT BY VIRTUE OF A DEFAULT in a Security "
         "Agreement; foreclosure sale of 100 shares of stock and a Proprietary Lease for apartment 4L, will sell at "
         "public auction on December 14, 2026 at 1:00 PM")
    assert "cooperative" in ex.extract(t)["flags"]


def test_case_number_with_spaces_around_hyphen():
    assert ex.index_number("Index No. E2025 - 1360CV. Dated") == "E2025-1360CV"


def test_missing_street_is_reported_not_guessed():
    t = ("NOTICE OF SALE SUPREME COURT COUNTY OF ULSTER Pursuant to a Judgment of Foreclosure and Sale I will sell "
         "at public auction on December 9, 2026. Premises situate in the Town of X known and designated as "
         "Section 230.9 Block 2 Lot 44.")
    e = ex.extract(t)
    assert "street" in e["missing"] and e["sale_date"] == date(2026, 12, 9)


# ── counties ───────────────────────────────────────────────────────────


def test_sixty_two_counties_and_boroughs():
    assert len(COUNTIES) == 62
    assert canonical("Brooklyn") == "Kings" and canonical("Manhattan") == "New York"
    assert canonical("QUEENS COUNTY") == "Queens" and canonical("St Lawrence") == "St. Lawrence"
    assert first_county_in("Genesee, Orleans County, Wyoming County") == "Genesee"
    assert canonical("Glendale") == ""


# ── parse: the accounting identity, scope, filters ─────────────────────


def test_parse_balances_and_ignores_other_notice_types():
    liquor = {"id": "x", "text": "Notice is hereby given that license number NA-1 has been applied for to sell liquor",
              "publishedtimestamp": 1795000000000, "county": "Erie", "noticetype": "Legal Notice"}
    out = mod.parse(_docs([_notice(), liquor]), CTX)
    assert out.balanced and out.rows_seen == 1 and len(out.listings) == 1
    assert out.listings[0].street == "12 Maple Lane" and out.listings[0].county == "Dutchess"
    assert out.listings[0].listing_url.endswith("?activeNotice=n1")
    assert any("1 are foreclosure sales" in n for n in out.notes)


def test_zero_notices_is_a_failure_not_a_quiet_day():
    out = mod.parse(_docs([]), CTX)
    assert out.shape_errors


def test_no_address_is_filtered_with_a_reason_and_queued():
    n = _notice(street="Section 230.9 Block 2 Lot 44")
    out = mod.parse(_docs([n]), CTX)
    assert out.balanced and not out.listings and len(out.filtered) == 1
    assert "no property address" in out.filtered[0].filter_reason
    assert len(out.ny_review_queue) == 1 and out.ny_review_queue[0]["id"] == "n1"


def test_sale_before_the_lead_window_is_filtered():
    out = mod.parse(_docs([_notice(sale="December 4, 2026")]), CTX)
    assert out.balanced and not out.listings and len(out.filtered) == 1


def test_out_of_scope_case_is_read_for_history_only():
    old = _notice(pub="2026-10-20", nid="old")
    out = mod.parse(_docs([old], scope="2026-11-13"), CTX)
    assert out.rows_seen == 0 and not out.listings
    assert len(out.ny_history) == 1           # still remembered, for first-published


# ── publication history: the point of this feature ─────────────────────


def test_weekly_republications_fold_into_one_listing_with_history():
    ns = [_notice(pub=d, nid=f"n{i}") for i, d in enumerate(["2026-11-17", "2026-11-24", "2026-12-01"])]
    out = mod.parse(_docs(ns), CTX)
    assert out.balanced and len(out.listings) == 1
    raw = out.listings[0].raw
    assert raw["first_published"] == "2026-11-17" and raw["last_published"] == "2026-12-01"
    assert raw["publication_dates"] == ["2026-11-17", "2026-11-24", "2026-12-01"]
    assert raw["publication_count"] == 3 and raw["sale_date_changed"] is False


def test_first_published_reaches_back_before_the_scope():
    ns = [_notice(pub="2026-10-27", nid="a"), _notice(pub="2026-11-17", nid="b")]
    out = mod.parse(_docs(ns, scope="2026-11-13"), CTX)
    assert out.listings[0].raw["first_published"] == "2026-10-27"   # before the scope start


def test_sale_date_change_is_recorded_with_when_it_was_announced():
    ns = [_notice(pub="2026-11-17", sale="December 14, 2026", nid="a"),
          _notice(pub="2026-11-24", sale="December 14, 2026", nid="b"),
          _notice(pub="2026-12-01", sale="December 21, 2026", nid="c")]
    out = mod.parse(_docs(ns), CTX)
    l = out.listings[0]
    assert l.sale_date == date(2026, 12, 21)                       # the most recent notice wins
    assert l.raw["sale_date_changed"] is True
    assert l.raw["sale_date_history"] == [{"sale_date": "2026-12-14", "first_published": "2026-11-17"},
                                          {"sale_date": "2026-12-21", "first_published": "2026-12-01"}]
    assert any("moved 2026-12-14 -> 2026-12-21" in w and "2026-12-01" in w for w in l.warnings)


def test_a_date_that_comes_back_is_flagged_as_a_conflict():
    ns = [_notice(pub="2026-11-12", sale="December 9, 2026", nid="a"),
          _notice(pub="2026-11-25", sale="December 16, 2026", nid="b"),
          _notice(pub="2026-11-27", sale="December 9, 2026", nid="c")]
    out = mod.parse(_docs(ns), ParseContext(state="NY", run_date="2026-12-02", window_start=date(2026, 12, 1)))
    l = out.listings[0]
    assert l.sale_date == date(2026, 12, 9) and any("CONFLICT" in w for w in l.warnings)


def test_history_survives_across_runs():
    # Run 1 saw the first two publications; run 2's short window sees only the third.
    first = mod.parse(_docs([_notice(pub="2026-11-17", nid="a"), _notice(pub="2026-11-24", nid="b")]), CTX)
    saved = first.ny_history
    assert len(saved) == 1
    out = mod.parse(_docs([_notice(pub="2026-12-01", nid="c")], prior=saved), CTX)
    raw = out.listings[0].raw
    assert raw["first_published"] == "2026-11-17" and raw["publication_count"] == 3


def test_a_moved_sale_survives_across_runs():
    run1 = mod.parse(_docs([_notice(pub="2026-11-17", sale="December 14, 2026", nid="a")]), CTX)
    run2 = mod.parse(_docs([_notice(pub="2026-12-01", sale="December 21, 2026", nid="c")],
                           prior=run1.ny_history), CTX)
    assert run2.listings[0].raw["sale_date_changed"] is True
    assert run2.listings[0].raw["sale_date_history"][0] == {"sale_date": "2026-12-14", "first_published": "2026-11-17"}


def test_rerunning_the_same_notices_adds_no_history():
    ns = [_notice(pub="2026-11-17", nid="a"), _notice(pub="2026-11-24", nid="b")]
    once = mod.parse(_docs(ns), CTX).ny_history
    twice = mod.parse(_docs(ns, prior=once), CTX).ny_history
    assert once == twice


def test_case_number_prefix_folds_two_spellings_into_one_case():
    ns = [_notice(index="E2025", pub="2026-11-17", nid="a"),
          _notice(index="E2025-1360CV", pub="2026-11-24", nid="b")]
    out = mod.parse(_docs(ns), CTX)
    assert out.balanced and len(out.listings) == 1 and not out.rejects
    assert out.listings[0].raw["publication_count"] == 2


# ── the Claude review lane ─────────────────────────────────────────────


def test_a_verdict_settles_the_whole_case_even_when_it_changes_the_street():
    coop = ("NOTICE OF PUBLIC AUCTION FORECLOSURE SALE OF COOPERATIVE APARTMENT BY VIRTUE OF A DEFAULT in a Security "
            "Agreement, will sell the 100 shares of stock and a Proprietary Lease for the apartment at public auction "
            "on December 14, 2026 at 1:00 PM at the courthouse located at 1 Court Street, White Plains, NY 10601, "
            "apartment 745 in the building known as 11 Example Drive, Yonkers, NY 10710")
    ns = [dict(_notice(county="Westchester", pub="2026-11-24", nid="a"), text=coop),
          dict(_notice(county="Westchester", pub="2026-11-30", nid="b"), text=coop)]
    before = mod.parse(_docs(ns), CTX)
    assert not before.listings and len(before.ny_review_queue) == 1
    verdict = {"b": {"status": "ok", "street": "11 Example Drive Apt 745", "city": "Yonkers", "zip": "10710",
                     "sale_date": "2026-12-14", "sale_time": "1:00 PM"}}
    after = mod.parse(_docs(ns, verdicts=verdict), CTX)
    assert after.balanced and len(after.listings) == 1 and not after.ny_review_queue
    l = after.listings[0]
    assert l.street == "11 Example Drive" and l.unit == "745" and l.raw["publication_count"] == 2


def test_verdict_can_close_a_notice_as_not_a_sale():
    n = _notice(street="Section 230.9 Block 2 Lot 44")
    out = mod.parse(_docs([n], verdicts={"n1": {"status": "no_property_address"}}), CTX)
    assert out.balanced and not out.ny_review_queue
    assert "reviewed" in out.filtered[0].filter_reason


def test_verdict_validation_refuses_what_regex_would_also_refuse():
    ok = {"id": "x", "status": "ok", "street": "12 Maple Lane", "sale_date": "2026-12-17", "zip": "12601"}
    assert review.validate(ok, today=date(2026, 12, 2)) == ""
    assert "house number" in review.validate({**ok, "street": "Aney Road"}, today=date(2026, 12, 2))
    assert "courthouse" in review.validate({**ok, "street": "1 Court House Square"}, today=date(2026, 12, 2))
    assert "implausible" in review.validate({**ok, "sale_date": "2031-01-01"}, today=date(2026, 12, 2))
    assert "YYYY-MM-DD" in review.validate({**ok, "sale_date": "12/17/2026"}, today=date(2026, 12, 2))
    assert "5 digits" in review.validate({**ok, "zip": "1260"}, today=date(2026, 12, 2))
    assert review.validate({"id": "x", "status": "no_property_address"}) == ""
    assert review.validate({"id": "x", "status": "maybe"})


def test_history_csv_columns_and_change_flag():
    e = history.build_entry(None, [
        {"published": date(2026, 11, 17), "sale_date": date(2026, 12, 14), "id": "a"},
        {"published": date(2026, 12, 1), "sale_date": date(2026, 12, 21), "id": "b"}])
    e.update({"street": "12 Maple Lane", "city": "Poughkeepsie", "zip": "12601", "county": "Dutchess",
              "index_no": "1", "url": "u", "status": "listed"})
    row = history._row(e)
    assert list(row) == history.CSV_COLUMNS
    assert row["First Published"] == "2026-11-17" and row["Sale Date Changed"] == "YES"
    assert row["Current Sale Date"] == "2026-12-21" and row["Publication Count"] == 2


# ── fetch: the API's 2,000-result cap ──────────────────────────────────


class _FakeHttp:
    """Serves a day-indexed corpus through the same search shape as the API."""

    def __init__(self, per_day, cap=2000):
        self.per_day, self.cap, self.calls, self.pace = per_day, cap, 0, False

    def post(self, source_key, url, *, json_body=None, **kw):
        self.calls += 1
        f = json_body["allFilters"][0]["publishedtimestamp"]
        rows = []
        for day, n in self.per_day.items():
            ms = int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
            if f["from"] <= ms <= f["to"]:
                rows += [{"id": f"{day}-{i}", "text": "x", "publishedtimestamp": ms} for i in range(n)]
        page, size = json_body["current"], json_body["pageSize"]
        total = len(rows)
        window = rows[(page - 1) * size: page * size] if (page * size) <= self.cap else []
        body = json.dumps({"success": True, "results": window,
                           "page": {"current": page, "total_pages": -(-total // size), "total_results": total}})
        return snapshots.make_doc(source_key, "json", url, body.encode())


class _Ctx:
    def __init__(self, http):
        self.http, self.max_pages = http, 50


def test_search_over_the_cap_splits_by_day_without_reading_to_the_cap():
    per_day = {f"2026-11-{d:02d}": 150 for d in range(1, 21)}          # 3,000 in the window
    http = _FakeHttp(per_day)
    rows = mod._search_complete(_Ctx(http), "foreclosure", date(2026, 11, 1), date(2026, 11, 20), 0)
    assert len(rows) == 3000 and len({r["id"] for r in rows}) == 3000
    # one probe of the whole window, then 8 pages per day; reading to the cap would be 100+ pages
    assert http.calls == 1 + 20 * 8, http.calls


def test_search_under_the_cap_is_read_in_one_window():
    http = _FakeHttp({"2026-11-01": 30, "2026-11-02": 30})
    rows = mod._search_complete(_Ctx(http), "foreclosure", date(2026, 11, 1), date(2026, 11, 2), 0)
    assert len(rows) == 60 and http.calls == 3


def test_ny_is_not_the_tail_of_a_city_name():
    # "Stony Point, NY" read as city "Sto" and "Albany, NY" as "Alba": NY matched inside the word.
    for text, city in (("Stony Point, NY 10980", "Stony Point"), ("Albany, NY 12206", "Albany"),
                       ("Albany NY 12206", "Albany"), ("Rye, NY 10580", "Rye")):
        assert ex._AFTER.match(", " + text).group("city") == city, text


def test_alias_city_is_kept_apart_from_the_city():
    a = ex.extract_address("premises known as 6234 Main Rd aka 6234 Main Road, Stafford aka Town of Stafford, NY 14143.")
    assert a["city"] == "Stafford" and a["alias_city"] == "Stafford"
    a = ex.extract_address("premises known as 5 Margo Court, Suffern a/k/a Airmont, NY 10901 All that certain")
    assert (a["city"], a["alias_city"], a["zip"]) == ("Suffern", "Airmont", "10901")
    # an alias STREET before the city must not become the city
    a = ex.extract_address("premises known as 149-63 258th Street a/k/a Unit 149-63 258th Street, Unit 12, Rosedale, NY 11422")
    assert "a/k/a" not in a["city"].lower()


def test_upstate_and_federal_case_numbers():
    for text, want in (("filed Judgment Index #EFC-2025-1294", "EFC-2025-1294"),
                       ("Index No. EFCA2024-003478", "EFCA2024-003478"),
                       ("Index No. EFCA2025001839", "EFCA2025001839"),
                       ("filed Judgment Index #3 EF2025- 280591", "3EF2025-280591"),
                       ("Civil Action No. 2:25-cv-05951-AMD-ARL", "2:25-CV-05951-AMD-ARL"),
                       ("Index No. 62689/2024", "62689/2024"), ("Index #706472/2023", "706472/2023")):
        assert ex.index_number(text) == want, (text, ex.index_number(text))


def test_coop_notice_reads_the_shareholders_address_not_the_courthouse():
    a = ex.extract_address("NOTICE OF FORECLOSURE SALE White Oak Cooperative Housing Corp. Name: Sue Ellen Dentini "
                                "Address: Unit/Apt. 5C, 51 White Oak Street, New Rochelle, New York 10801 (the Premises) "
                                "Sale at 158 Grand Street, White Plains, NY 10601")
    assert (a["street"], a["city"], a["zip"]) == ("51 White Oak Street Apt 5C", "New Rochelle", "10801")
    b = ex.extract_address("security for 447 shares and the Proprietary Lease to 125 Bronx River Rd, #6M, Yonkers, NY 10704 Sale held")
    assert (b["street"], b["city"], b["zip"]) == ("125 Bronx River Rd Apt 6M", "Yonkers", "10704")


def test_polish_street_fixes_display_without_moving_the_ledger_key():
    P = ex.polish_street
    assert P("111 BEDFORD CENTER Rd") == "111 Bedford Center Rd"
    assert P("763E 217th St") == "763 E 217th St"
    assert P("1254 Co. Rt. 22") == "1254 County Route 22" and P("1685 County Rte. 37") == "1685 County Route 37"
    assert P("3105 NYS Route 9") == "3105 NYS Route 9" and P("108 W Green") == "108 W Green"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
