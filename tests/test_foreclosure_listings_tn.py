"""Tennessee source pack, offline.

Each fixture below is SYNTHETIC: it reproduces the exact markup or JSON shape
the live site served on 2026-10-03, quirks included, with invented addresses.
The repo is public, and a captured page of real foreclosures is a list of real
owners' homes, so the structure is copied and the people are not.

Every quirk that changed a line of adapter code has a test here:

- RAS writes "MEMPHIS, TN, 38125" (a comma before the ZIP), which used to make
  the city "TN"; it publishes the same file twice as an identical row; and its
  full-page postback must carry exactly the declared row count.
- Better Choice re-issues a postponed sale as a new notice under the same
  bcns_id, and packs portfolio foreclosures into one address field.
- Anchor puts two spaces before the ZIP, which the splitter reads as a break.
- NW Posting hides a postponed date in a <span>; Internet Postings writes "--".
- LOGS Tennessee uses a bare "09/22/26 Cancelled" with no "Until".
- A Better Choice row can carry a ZIP and no city, which the deliverable's
  self-check refuses, so Smarty must be asked for a city as well.

Run: python tests/test_foreclosure_listings_tn.py   (or pytest)
"""

import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import normalize, registry, smarty, snapshots  # noqa: E402
from foreclosure_listings.counties import CountyIndex  # noqa: E402
from foreclosure_listings.models import Listing, ParseContext  # noqa: E402

CTX = ParseContext(state="TN", run_date="2026-10-03", window_start=date(2026, 10, 10))


def _doc(key, body, *, kind="html", result_page=True, **request):
    raw = body if isinstance(body, bytes) else body.encode("utf-8")
    doc = snapshots.make_doc(key, kind, f"https://example.test/{key}", raw)
    if result_page:
        doc.request["result_page"] = 1
    doc.request.update(request)
    return doc


def _balanced(out):
    assert out.balanced, (out.rows_seen, len(out.listings), len(out.rejects), len(out.filtered))
    assert not out.shape_errors, out.shape_errors


# ── the pack itself ────────────────────────────────────────────────────


def test_pack_loads_and_every_enabled_source_has_an_adapter():
    specs = registry.load_state_pack("TN")
    assert {s.state for s in specs} == {"TN"}
    for spec in specs:
        if spec.enabled:
            mod = registry.load_adapter(spec)
            assert mod.SPEC is spec
        else:
            assert spec.blocked_reason, f"{spec.key} is off with no reason"
    assert [s.key for s in specs if not s.enabled] == ["altisource"]


def test_tennessee_counties():
    from foreclosure_listings.states.tn import counties

    assert len(counties.COUNTIES) == 95
    assert counties.canonical("Mc Minn") == "McMinn"
    assert counties.canonical("DEKALB COUNTY") == "DeKalb"
    assert counties.canonical("Van Buren") == "Van Buren"
    assert not counties.is_county("Craighead (Jonesboro)")   # an Arkansas county


def test_county_index_refuses_colliding_names():
    try:
        CountyIndex(["DeKalb", "De Kalb"])
    except ValueError:
        return
    raise AssertionError("two spellings of one county were accepted as two counties")


def test_shared_firms_bind_each_state_separately():
    from foreclosure_listings.states.al.sources import servicelink as al_sl
    from foreclosure_listings.states.tn.sources import servicelink as tn_sl
    from foreclosure_listings.states.al.sources import logs_legal as al_logs
    from foreclosure_listings.states.tn.sources import logs_legal as tn_logs

    assert al_sl._IMPL._params()["state"] == "AL"
    assert tn_sl._IMPL._params()["state"] == "TN"
    assert tn_logs._IMPL.page_url.endswith("/tn-sales-report.html")
    assert al_logs._IMPL.page_url.endswith("/al-sales-report.html")


# ── shared fixes ───────────────────────────────────────────────────────


def test_comma_between_state_and_zip_is_not_a_city():
    assert normalize.split_address_block("12 OAK LN, MEMPHIS, TN, 38125") == \
        ("12 OAK LN", "MEMPHIS", "TN", "38125")
    # The forms Alabama already relied on are unchanged.
    assert normalize.split_address_block("3 Elm Dr, Montgomery, AL 36109") == \
        ("3 Elm Dr", "Montgomery", "AL", "36109")


def test_logs_reads_a_bare_cancelled_date():
    from foreclosure_listings.firms.logs_legal import effective_date

    d, kind, warning = effective_date("09/22/26 Cancelled", date(2026, 9, 22))
    assert (d, kind, warning) == (date(2026, 9, 22), "cancelled", "")
    d, kind, _ = effective_date("12/15/26 Postponed Until 01/12", date(2026, 12, 15))
    assert (d, kind) == (date(2027, 1, 12), "postponed")


def test_a_missing_city_sends_the_row_to_smarty_and_then_to_review():
    row = Listing(source="better_choice", street="9 Test St", zip="38125",
                  county="Shelby", state="TN")
    assert smarty.needs_lookup(row) == "no city"
    assert smarty.unverified_reason(row).startswith("no city")
    row.city = "Memphis"
    assert smarty.needs_lookup(row) == ""
    assert smarty.unverified_reason(row) == ""


# ── RAS Crane ──────────────────────────────────────────────────────────

_RAS_HEAD = """
<table class="rgMasterTable" id="ctl00_MainContent_radActivateSales_ctl00_Header">
<thead><tr><th scope="col">File Number</th><th scope="col">Sale Scheduled Date</th>
<th scope="col">County</th><th scope="col">Property Address</th>
<th scope="col">Bid Amount</th><th scope="col">Sale Crier</th></tr></thead></table>"""


def _ras_page(rows, *, head=_RAS_HEAD):
    body = "".join(
        f'<tr class="{"rgRow" if i % 2 == 0 else "rgAltRow"}" '
        f'id="ctl00_MainContent_radActivateSales_ctl00__{i}">'
        + "".join(f"<td>{c}</td>" for c in r) + "</tr>"
        for i, r in enumerate(rows))
    return (f"<html><body>{head}"
            f'<table class="rgMasterTable" id="ctl00_MainContent_radActivateSales_ctl00">'
            f'<thead style="display:none;"><tr><th scope="col"></th></tr></thead>'
            f"<tbody>{body}</tbody></table></body></html>")


_RAS_ROWS = [
    ["25-000001", "10/29/2026", "Shelby", "12 OAK LN, MEMPHIS, TN, 38125", "$0.00", "Auction.com"],
    ["26-000002", "10/22/2026", "Bradley", "40 PINE ST NE, CLEVELAND, TN, 37311", "$0.00", "BCNS"],
    ["26-000002", "10/22/2026", "Bradley", "40 PINE ST NE, CLEVELAND, TN, 37311", "$0.00", "BCNS"],
    ["25-000003", "10/15/2026", "Monroe", "7 BROAD ST, SWEETWATER, TN, 37874", "$70019.58", "BCNS"],
    ["26-000004", "11/24/2026", "Obion", "5 MILL STREET, UNION CITY, TN, 38261", "N/A", "Auction.com"],
    ["24-000005", "10/01/2026", "Shelby", "9 GROVE RD, CORDOVA, TN, 38016", "$0.00", "BCNS"],
]


def test_ras_parses_the_grid_and_collapses_the_repeated_file():
    from foreclosure_listings.states.tn.sources import ras_crane

    doc = _doc("ras_crane", _ras_page(_RAS_ROWS), declared_total=len(_RAS_ROWS))
    out = ras_crane.parse([doc], CTX)
    _balanced(out)
    assert len(out.listings) == 4
    assert [r.reason_code for r in out.rejects] == ["DUP_WITHIN_SOURCE"]
    assert len(out.filtered) == 1                       # 10/01, before the window
    first = out.listings[0]
    assert (first.street, first.city, first.state, first.zip) == \
        ("12 OAK LN", "MEMPHIS", "TN", "38125")
    assert first.case_number == "25-000001" and first.county == "Shelby"
    bids = {l.case_number: l.opening_bid for l in out.listings}
    assert bids["25-000003"] == "70019.58" and bids["26-000004"] == ""


def test_ras_fails_when_the_page_size_postback_comes_back_short():
    from foreclosure_listings.states.tn.sources import ras_crane

    doc = _doc("ras_crane", _ras_page(_RAS_ROWS[:3]), declared_total=84)
    out = ras_crane.parse([doc], CTX)
    assert out.shape_errors and "84" in out.shape_errors[0]
    assert not out.listings


def test_ras_inserted_column_fails_the_source():
    from foreclosure_listings.states.tn.sources import ras_crane

    head = _RAS_HEAD.replace('<th scope="col">Bid Amount</th>',
                             '<th scope="col">Trustee</th><th scope="col">Bid Amount</th>')
    rows = [r[:4] + ["Someone"] + r[4:] for r in _RAS_ROWS]
    out = ras_crane.parse([_doc("ras_crane", _ras_page(rows, head=head),
                                declared_total=len(rows))], CTX)
    assert any("trustee" in e for e in out.shape_errors), out.shape_errors


def test_ras_fetch_asks_for_every_row_in_one_postback():
    from foreclosure_listings.states.tn.sources import ras_crane

    disclaimer = ('<form><input type="hidden" name="__VIEWSTATE" value="v1" />'
                  '<input id="cbDisclaimerAgreement" type="checkbox"></form>')
    page_one = (_ras_page(_RAS_ROWS[:2]).replace("</body>", "") +
                '<input type="hidden" name="__VIEWSTATE" value="v2" />'
                "Item <strong>1</strong> to <strong>15</strong> of <strong>84</strong></body>")

    class FakeHttp:
        def __init__(self):
            import requests
            self.session = requests.Session()
            self.posts = []

        def get(self, key, url, **kw):
            return _doc(key, disclaimer, result_page=False)

        def post(self, key, url, data=None, **kw):
            self.posts.append(dict(data))
            return _doc(key, page_one if len(self.posts) == 1 else _ras_page(_RAS_ROWS),
                        result_page=False)

    class Ctx:
        http = FakeHttp()
        state = "TN"

    docs = ras_crane.fetch(Ctx)
    accept, everything = Ctx.http.posts
    assert accept["__EVENTTARGET"] == "ctl00$MainContent$btnOk"
    assert accept["cbDisclaimerAgreement"] == "on" and accept["__VIEWSTATE"] == "v1"
    assert everything["__EVENTARGUMENT"].endswith(";PageSize;84")
    assert everything["__VIEWSTATE"] == "v2"
    assert docs[-1].request["declared_total"] == 84
    # The host-scoped TLS adapter is mounted, and only for this host.
    assert "https://rascranesalesinfo.com/" in Ctx.http.session.adapters


# ── Better Choice ──────────────────────────────────────────────────────


def _bcn(id_, bcns, address, sale, *, postponed=None, submitted="2026-09-01 10:00:00",
         county="Shelby", cancelled=None, status="Active"):
    return {"id": id_, "submitted": submitted, "county_name": county,
            "state_code": "TN", "property_address": address, "sale_date": sale,
            "postponed_sale_date": postponed, "law_firm_case_number": f"CASE-{bcns}",
            "bcns_id": bcns, "cancelled": cancelled, "customer_name": "Some Law LLC",
            "status_name": status, "is_postponement": int(bool(postponed)),
            "row_count": 0}


def test_better_choice_newest_notice_per_sale_wins():
    from foreclosure_listings.states.tn.sources import better_choice as bc

    rows = [
        _bcn(1, 900, "10 SAMPLE PINES DR", "2026-10-29", submitted="2026-09-24 18:00:00"),
        _bcn(2, 900, "10 SAMPLE PINES DR", "2026-10-29", postponed="2026-12-03",
             submitted="2026-10-02 13:00:00"),
        _bcn(3, 901, "22 Elm Street, Lawrenceburg, Tennessee 38464", "2026-11-05",
             county="Lawrence"),
        _bcn(4, 902, "8 Gone Rd, Memphis, TN 38118", "2026-11-05",
             cancelled="2026-10-02 19:44:12"),
        _bcn(5, 903, "1 A ST, 2 B AVE, 3 C CT, MEMPHIS, TN 38114", "2026-11-12"),
        _bcn(6, 904, "4 D ST, 5 E ST,", "2026-11-12"),
    ]
    for r in rows:
        r["row_count"] = len(rows)
    out = bc.parse([_doc("better_choice", json.dumps(rows), kind="json")], CTX)
    _balanced(out)

    assert [r.reason_code for r in out.rejects] == ["DUP_WITHIN_SOURCE"]
    assert "bcns_id 900" in out.rejects[0].detail
    pines = [l for l in out.listings if "SAMPLE PINES" in l.street]
    assert len(pines) == 1 and pines[0].sale_date == date(2026, 12, 3)
    assert pines[0].listing_url.endswith("/notice/2")

    lawrence = next(l for l in out.listings if l.county == "Lawrence")
    assert (lawrence.street, lawrence.city, lawrence.zip) == ("22 Elm Street", "Lawrenceburg", "38464")

    assert [f.filter_reason.split(" (")[0] for f in out.filtered] == \
        ["Better Choice marks this notice cancelled"]

    portfolio = sorted(l.street for l in out.listings if l.case_number == "CASE-903")
    assert portfolio == ["1 A ST", "2 B AVE", "3 C CT"]
    assert all(l.city == "MEMPHIS" and l.zip == "38114"
               for l in out.listings if l.case_number == "CASE-903")
    truncated = [l for l in out.listings if l.case_number == "CASE-904"]
    assert sorted(l.street for l in truncated) == ["4 D ST", "5 E ST"]
    assert all(not l.city and not l.zip for l in truncated)
    assert any("portfolio" in n for n in out.notes)


def test_split_portfolio_leaves_ordinary_addresses_alone():
    from foreclosure_listings.states.tn.sources.better_choice import split_portfolio

    assert split_portfolio("30 Sample Court, Nashville, TN 37216") == \
        [("30 Sample Court", "Nashville", "TN", "37216")]
    assert split_portfolio("10 SAMPLE PINES DR") == [("10 SAMPLE PINES DR", "", "", "")]


# ── Anchor ─────────────────────────────────────────────────────────────


def test_anchor_double_space_before_zip_keeps_the_city():
    from foreclosure_listings.states.tn.sources import anchor_posting

    def tr(*cells):
        return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"

    html = ('<table id="table_1"><thead><tr><th>Reference No.</th><th>County</th>'
            "<th>Sale Date</th><th>Sale Time</th><th>Address</th>"
            "<th>Postponed Sale Date</th></tr></thead><tbody>"
            '<div class="wdt-table-loader"><div>skeleton</div></div>'
            + tr("25-000001", "Dickson", "10/07/26", "02:00 PM", "1 Example Dr., Burns, TN  37029", "")
            + tr("26-000002", "Monroe", "10/15/26", "11:00 AM", "6 Maple St., Sweetwater, TN  37874", "")
            + tr("26-000003", "Shelby", "10/08/26", "12:00 PM", "16 Hester Road, Memphis, TN  38118", "11/19/26")
            + "</tbody></table>")
    out = anchor_posting.parse([_doc("anchor_posting", html, result_page=False)], CTX)
    _balanced(out)
    assert len(out.filtered) == 1          # 10/07 is before the window
    by_case = {l.case_number: l for l in out.listings}
    assert (by_case["26-000002"].street, by_case["26-000002"].city, by_case["26-000002"].zip) == \
        ("6 Maple St.", "Sweetwater", "37874")
    assert by_case["26-000003"].sale_date == date(2026, 11, 19)   # the postponed date wins


# ── NW Posting ─────────────────────────────────────────────────────────


def test_nw_posting_uses_the_postponed_date_and_the_document_link():
    from foreclosure_listings.states.tn.sources import nw_posting

    rows = [
        {"View": "<a href='/documents/ad/2100000001/pdf' target='_blank'>View</a>",
         "Street": "1 Sample Dr", "City": "Johnson City", "County": "Carter",
         "State": "TN", "Zip": "37601", "OriginalSaledate": "11/18/25",
         "NewSaledate": '<span class="postponed">10/15/26</span>'},
        {"View": "<a href='/documents/posting/126529' target='_blank'>View</a>",
         "Street": "3 Debus St", "City": "Lawrenceburg", "County": "Lawrence",
         "State": "TN", "Zip": "38464", "OriginalSaledate": "10/20/26", "NewSaledate": ""},
    ]
    out = nw_posting.parse([_doc("nw_posting", json.dumps(rows), kind="json")], CTX)
    _balanced(out)
    first, second = out.listings
    assert first.sale_date == date(2026, 10, 15)
    assert first.listing_url == "https://nwpostingservices.com/documents/ad/2100000001/pdf"
    assert any("postponed from 11/18/25" in w for w in first.warnings)
    assert second.sale_date == date(2026, 10, 20) and not second.warnings


# ── Internet Postings ──────────────────────────────────────────────────


def test_internet_postings_reads_dates_with_times_and_rejects_other_states():
    from foreclosure_listings.states.tn.sources import internet_postings as ip

    def tr(*cells):
        return ("<tr><td><span><a onclick=\"window.open('Document.ashx?p=x')\">View</a></span></td>"
                + "".join(f'<td align="center">{c}</td>' for c in cells) + "</tr>")

    html = ('<table class="control-grid" id="PageContent_gvItems"><tr>'
            '<th scope="col">&nbsp;</th><th scope="col">Address</th><th scope="col">City</th>'
            '<th scope="col">County</th><th scope="col">State</th><th scope="col">Zip</th>'
            '<th scope="col">Original Sale Date</th><th scope="col">New Sale Date</th></tr>'
            + tr("6 Sanmar Drive", "Spring Hill", "Williamson", "TN", "37174", "10/13/2026 10:00 AM", "--")
            + tr("4 Lakeview Circle", "Louisville", "Blount", "TN", "37777", "9/9/2026 11:00 AM", "10/27/2026 11:00 AM")
            + tr("2 Robinson Avenue", "Conway", "Faulkner", "AR", "72034", "10/15/2026 10:00 AM", "--")
            + tr("8 Greenwood Road", "Lebanon", "Wilson", "TN", "37090", "10/14/2026 2:00 PM", "--")
            + tr("9 Firewood Drive", "Knoxville", "Knox", "TN", "37918", "10/16/2026 2:00 PM", "--")
            + "</table>")
    out = ip.parse([_doc("internet_postings", html)], CTX)
    _balanced(out)
    assert [r.reason_code for r in out.rejects] == ["WRONG_STATE"]
    first = out.listings[0]
    assert (first.sale_date, first.sale_time) == (date(2026, 10, 13), "10:00 AM")
    moved = next(l for l in out.listings if l.county == "Blount")
    assert moved.sale_date == date(2026, 10, 27) and moved.warnings


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
