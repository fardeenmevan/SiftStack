"""Florida source pack (Miami-Dade, RealAuction platform), offline.

Every fixture is SYNTHETIC: it reproduces the exact markup and call behaviour
the live site served on 2026-11-28, quirks included, with invented addresses and
case numbers. The repo is public, and a captured page of real foreclosures is a
list of real owners' homes.

Each quirk that changed a line of adapter code has a test here:

- The page is an empty shell; items come from a STATEFUL LOAD call that answers
  for whichever date the session last previewed, so a preview must precede every
  load or a date silently returns the previous date's items.
- The reply is token-compressed HTML inside JSON with leading blank lines.
- Ten items to a page; running past the last page returns the last page AGAIN,
  so the loop must stop on "no new ids", never on an empty page.
- The calendar declares each day's active count; a read that falls short is a
  failure (pagination stopped early), a read that runs over is only a note.
- The clerk publishes the address ~3-4 weeks before a sale. Address-less items
  are FILTERED with their own reason, not rejected: 236 of 310 foreclosures were
  in that state on day one and counting them as rejects trips the shape alarm.
- A tax deed can be parcel-only (city line, no street), and one foreclosure
  listed MULTIPLE PARCELS.
- Condo units are a bare trailing number after the street suffix, including the
  hyphenated "3-14" form.
- realforeclose and realtaxdeed are one backend; if their calendars ever
  disagree, half the sales would go missing, so that is a loud failure.

Run: python tests/test_foreclosure_listings_fl.py   (or pytest)
"""

import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from foreclosure_listings import registry, snapshots  # noqa: E402
from foreclosure_listings.firms import realauction as ra  # noqa: E402
from foreclosure_listings.models import FetchContext, ParseContext  # noqa: E402

WINDOW = date(2026, 12, 5)
CTX = ParseContext(state="FL", run_date="2026-11-28", window_start=WINDOW)
SPEC = registry.load_state_pack("FL")[0]
ADAPTER = registry.load_adapter(SPEC)
FIRM = ADAPTER._IMPL


# ── fixture builders ───────────────────────────────────────────────────


def encode(decoded: str) -> str:
    """The site's compression, in the order its own script undoes it."""
    for tok, text in ra.TOKENS:
        decoded = decoded.replace(text, tok)
    return decoded


def _row(label, value, *, link=None):
    cell = value
    if link is not None:
        cell = (f' <a href="https://example.test/pa/#/?folio={link}" '
                f'onClick = "return showExitPopup();" target="_blank">{value}</a>')
    return (f'<tr><td tabindex="0" class="AD_LBL" scope="row">{label}</td>'
            f'<td tabindex="0" class="AD_DTA">{cell}</td></tr>')


def item(item_id, *, atype="FORECLOSURE", case="2026-000001-CA-01", amount="$100,000.00",
         parcel="30-4909-011-0380", folio="3049090110380", street="1 TEST ST",
         city_line="MIAMI, FL- 33194", assessed="$200,000.00", cert=None,
         omit_address=False, parcel_label="Parcel ID:"):
    amount_label = "Final Judgment Amount:" if atype == "FORECLOSURE" else "Opening Bid:"
    rows = [_row("Auction Type:", atype), _row("Case #:", " " + case)]
    if cert:
        rows.append(_row("Certificate #:", cert))
    rows.append(_row(amount_label, amount))
    rows.append(_row(parcel_label, parcel, link=folio))     # folio=None: plain text, as in most counties
    if not omit_address:
        if street:
            rows.append(_row("Property Address:", street))
            rows.append('<tr><td class="AD_LBL" scope="row"></td>'
                        f'<td tabindex="0" class="AD_DTA">{city_line}</td></tr>')
        else:
            rows.append(_row("Property Address:", city_line))
        rows.append(_row("Assessed Value:", assessed))
    if atype == "FORECLOSURE":
        rows.append(_row("Plaintiff Max Bid:", "Hidden"))
    return (f'<div id="AITEM_{item_id}" aria-label="Auction Details" class="AUCTION_ITEM PREVIEW" '
            f'aid="{item_id}" rem="0" isset="0"><div class="AUCTION_STATS" tabindex="0"></div>'
            f'<div class="AUCTION_DETAILS"><table class="ad_tab"><tbody>{"".join(rows)}'
            '</tbody></table></div></div><div class="AUCTION_ITEM_SPACER">&nbsp;</div>')


def payload(*items_html):
    body = json.dumps({"retHTML": encode("".join(items_html)), "rlist": ""})
    return "\n\n\t   \n" + body        # the live reply opens with blank lines


def cal_cell(d, label, act, sched, code, when="09:00 AM ET"):
    # Note the double space in "<span  class": it is on the live page.
    return (f"<div tabindex='0' role=\"link\" aria-label='x' class='CALBOX CALW5 CALSELF ' "
            f"aria-label=' ' dayid='{d:%m/%d/%Y}' ><span  class='CALNUM'>{d.day}</span> "
            f"<span tabindex='0' class='CALTEXT'>{label}<br><span class='CALMSG'>"
            f"<span class=\"CALACT\">{act}</span> / <span  class=\"CALSCH\">{sched}</span> {code}<br>"
            f"</span><span class=\"CALTIME\"> {when}</span></span> <span style='color:#FFF'></span></div>\r\n")


def calendar(*cells):
    """A month page. Every real calendar draws a cell for EVERY day, sale or not
    (the adapter relies on that to tell a quiet county from a broken page)."""
    blank = "".join(
        f"<div tabindex='0' aria-label='x' class='CALBOX CALW5 ' aria-label=' ' >"
        f"<span class='CALNUM'>{n}</span> <span style='color:#FFF'></span></div>" for n in range(1, 29))
    return '<html><div class="CALDAYBOX" >' + blank + "".join(cells) + "</div></html>"


def doc(key, body, *, kind="html", seq=0, **request):
    d = snapshots.make_doc(key, kind, f"https://example.test/{key}", body.encode("utf-8"), seq=seq)
    d.request.update(request)
    return d


def cal_doc(html, month, *, role="calendar", seq=0, host=None):
    host = host or (FIRM.cross_host if role == "cross_check" else FIRM.hosts[0])
    return doc("miami_dade", html, seq=seq, role=role, host=host, calendar_month=month)


def items_doc(sale, page, *items_html, seq=0, host=None):
    return doc("miami_dade", payload(*items_html), kind="json", seq=seq, role="items",
               host=host or FIRM.hosts[0], auction_date=sale, page=page)


D1, D2 = date(2026, 12, 7), date(2026, 12, 10)


def _basic_docs():
    """Dec 7 (foreclosures, one of every address shape) and Dec 10 (tax deeds).

    The calendar declares 11 active: 8 foreclosures and 3 tax deeds."""
    cal = calendar(cal_cell(D1, "Foreclosure", 8, 9, "FC"),
                   cal_cell(D2, "Tax Deed", 3, 3, "TD", "02:00 PM ET"))
    fc = [
        item(1, case="2025-000101-CA-01", amount="$372,260.06", street="15357 SW 12 TER",
             city_line="MIAMI, FL- 33194"),
        item(2, case="2025-000102-CA-01", street="1500 OCEAN DR 1201",
             city_line="MIAMI BEACH, FL- 33139"),
        item(3, case="2025-000103-CA-01", street="10015 NW 9 STREET CIR 3-14",
             city_line="MIAMI, FL- 33172"),
        item(4, case="2025-000104-CA-01", street="2 OPA ST", city_line="OPA-LOCKA, FL- 33054"),
        # published with no parcel and no address yet
        item(5, case="2026-000105-CA-01", parcel="Property Appraiser", folio="",
             omit_address=True),
        item(6, case="2026-000106-CA-01", parcel="Property Appraiser", folio="",
             omit_address=True),
        item(7, case="2026-000107-CA-01", parcel="MULTIPLE PARCELS", folio="MULTIPLE PARCELS",
             omit_address=True),
        item(8, case="2025-000108-CA-01", street="9 OUTOFSTATE RD", city_line="ATLANTA, GA- 30301"),
    ]
    td = [
        item(21, atype="TAXDEED", case="2026A00184", cert="787", amount="$271,567.39",
             street="1736 NW 55 TER", city_line="MIAMI, FL- 33142-0000"),
        item(22, atype="TAXDEED", case="2026A00196", cert="27282", amount="$2,265.57",
             street="", city_line="MIAMI, FL- 33035"),
        item(23, atype="TAXDEED", case="2026A00197", cert="1", amount="$500.00",
             street="3 WALNUT AVE", city_line="HOMESTEAD, FL- 33030-0000"),
    ]
    return [
        cal_doc(cal, "2026-12-01", seq=0),
        items_doc("2026-12-07", 1, *fc, seq=1),
        items_doc("2026-12-10", 1, *td, seq=2),
    ]


# ── pure pieces ────────────────────────────────────────────────────────


def test_decode_roundtrips_and_payload_survives_leading_blank_lines():
    html = item(1) + item(2)
    assert ra.decode(encode(html)) == html
    assert "@A" in encode(html) and "@E" in encode(html)    # it really is compressed
    assert ra.item_ids(ra.decode(ra.load_payload(payload(html))["retHTML"])) == ["1", "2"]


def test_load_payload_rejects_a_login_page_instead_of_returning_nothing():
    for bad in ("<html>please log in</html>", '{"nope": 1}', ""):
        try:
            ra.load_payload(bad)
        except Exception as exc:
            assert "LOAD response" in str(exc)
        else:
            raise AssertionError(f"{bad!r} should not parse as a LOAD payload")


def test_calendar_parse_reads_counts_time_and_skips_days_with_no_sale():
    cal = calendar(cal_cell(D1, "Foreclosure", 83, 84, "FC"),
                   cal_cell(D2, "Tax Deed", 5, 5, "TD", "02:00 PM ET"))
    days = ra.parse_calendar(cal)
    assert sorted(days) == [D1, D2]                    # the blank day has no dayid
    assert days[D1]["entries"] == [("Foreclosure", 83, 84, "FC")]
    assert ra.active_count(days[D1]) == 83
    assert days[D2]["time"] == "02:00 PM ET"
    assert ra.calendar_ok(cal) and not ra.calendar_ok("<html>Sign in</html>")


def test_calendar_with_two_sale_types_in_one_day_sums_the_active_count():
    cell = cal_cell(D1, "Foreclosure", 3, 3, "FC").replace(
        "</div>\r\n", "") + cal_cell(D1, "Tax Deed", 2, 2, "TD").split(">", 1)[1]
    day = ra.parse_calendar(calendar(cell))[D1]
    assert ra.active_count(day) == 5


def test_trailing_unit_is_split_only_behind_a_suffix_or_directional():
    split = ra.split_trailing_unit
    assert split("5300 NW 87 AVE 1406") == ("5300 NW 87 AVE", "1406")
    assert split("825 BRICKELL BAY DR 851") == ("825 BRICKELL BAY DR", "851")
    assert split("10015 NW 9 STREET CIR 3-14") == ("10015 NW 9 STREET CIR", "3-14")
    assert split("11905 NE 2 AVE C301") == ("11905 NE 2 AVE", "C301")
    # numbered streets must not lose their number: the token before it is a name
    assert split("5300 NW 87") == ("5300 NW 87", "")
    assert split("15357 SW 12 TER") == ("15357 SW 12 TER", "")
    assert split("100 NW 12 ST") == ("100 NW 12 ST", "")
    assert split("NW 87 AVE") == ("NW 87 AVE", "")        # no house number


# ── parse ──────────────────────────────────────────────────────────────


def test_parse_buckets_every_address_shape_and_balances():
    out = ADAPTER.parse(_basic_docs(), CTX)
    assert not out.shape_errors, out.shape_errors
    assert out.balanced
    assert out.rows_seen == 11 and out.declared_total == 11

    by_case = {l.case_number: l for l in out.listings}
    # the parcel-only tax deed (2026A00196) is KEPT for the SiftMap parcel lookup
    assert set(by_case) == {"2025-000101-CA-01", "2025-000102-CA-01", "2025-000103-CA-01",
                            "2025-000104-CA-01", "2026A00184", "2026A00196", "2026A00197"}

    a = by_case["2025-000101-CA-01"]
    assert (a.street, a.unit, a.city, a.state, a.zip) == ("15357 SW 12th TER", "", "Miami", "FL", "33194")
    assert a.county == "Miami-Dade" and a.sale_date == D1 and a.sale_time == "09:00 AM ET"
    assert a.opening_bid == "372260.06" and a.sale_type == ""
    # ONE url form for every row: the broader sale-date page on the realtaxdeed host
    assert a.listing_url == ("https://miami-dade.realtaxdeed.com/index.cfm?zaction=AUCTION"
                             "&Zmethod=PREVIEW&AUCTIONDATE=12/07/2026")

    assert (by_case["2025-000102-CA-01"].street, by_case["2025-000102-CA-01"].unit) == ("1500 OCEAN DR", "1201")
    assert by_case["2025-000103-CA-01"].unit == "3-14"
    assert by_case["2025-000103-CA-01"].street == "10015 NW 9th STREET CIR"
    assert by_case["2025-000104-CA-01"].city == "Opa-Locka"          # upper case folded, hyphen kept

    td = by_case["2026A00184"]
    assert td.zip == "33142" and td.sale_time == "02:00 PM ET"       # ZIP+4 "-0000" dropped
    assert td.sale_type == "Tax Deed Sale"
    assert td.listing_url.startswith("https://miami-dade.realtaxdeed.com/")
    assert td.raw["auction_type"] == "TAXDEED" and td.raw["certificate"] == "787"

    land = by_case["2026A00196"]                                       # city line only, but a parcel
    assert land.street == "" and land.raw["needs_apn_lookup"] is True and land.zip == "33035"

    reasons = sorted(l.filter_reason.split(":")[0].split(" (")[0] for l in out.filtered)
    assert reasons == ["multiple parcels, no single street address to market",
                       "no address yet", "no address yet"]
    assert [r.reason_code for r in out.rejects] == ["WRONG_STATE"]
    assert any("2 item(s) are still case-number only" in n for n in out.notes)


def test_a_street_without_a_house_number_is_set_aside_for_the_parcel_check():
    cal = calendar(cal_cell(D1, "Foreclosure", 3, 3, "FC"))
    page = [
        item(1, case="2026-000201-CA-01", street="OLD DAIRY RD", city_line="HOMESTEAD, FL- 33031"),
        item(2, case="2026-000202-CA-01", street="OLD DAIRY RD", city_line="HOMESTEAD, FL- 33031",
             parcel="Property Appraiser", folio=""),
        item(3, case="2026-000203-CA-01", street="7 REAL ST", city_line="MIAMI, FL- 33131"),
    ]
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page, seq=1)], CTX)
    assert not out.shape_errors and out.balanced
    by_case = {l.case_number: l for l in out.listings}
    assert set(by_case) == {"2026-000201-CA-01", "2026-000203-CA-01"}
    held = by_case["2026-000201-CA-01"]
    assert held.street == "" and held.raw["needs_apn_lookup"] and held.raw["street_without_number"] == "OLD DAIRY RD"
    # with no parcel there is nothing to check it against: filtered as likely land
    assert [l.case_number for l in out.filtered] == ["2026-000202-CA-01"]
    assert "likely vacant land" in out.filtered[0].filter_reason


def test_grid_streets_get_the_usps_ordinal_the_county_leaves_off():
    o = ra.add_grid_ordinal
    assert o("5300 NW 87 AVE") == "5300 NW 87th AVE"
    assert o("230 174 ST") == "230 174th ST"
    assert (o("1 NW 11 ST"), o("1 NW 12 ST"), o("1 NW 21 ST"), o("1 NW 22 ST"),
            o("1 NW 83 ST"), o("1 NW 112 ST")) == (
        "1 NW 11th ST", "1 NW 12th ST", "1 NW 21st ST", "1 NW 22nd ST", "1 NW 83rd ST", "1 NW 112th ST")
    # the house number and a bare number with no suffix after it are never touched
    assert o("5300 NW 87") == "5300 NW 87" and o("1210 KASIM ST") == "1210 KASIM ST"


def test_tax_deed_notes_say_tax_deed_sale_and_foreclosures_do_not():
    from foreclosure_listings import notes

    out = ADAPTER.parse(_basic_docs(), CTX)
    by_case = {l.case_number: l for l in out.listings}
    td = notes.build_note(by_case["2026A00184"])
    fc = notes.build_note(by_case["2025-000101-CA-01"])
    assert td == ("Miami-Dade County, FL Tax Deed Sale 12-10-2026, Auction URL miami-dade.realtaxdeed.com/"
                  "index.cfm?zaction=AUCTION&Zmethod=PREVIEW&AUCTIONDATE=12/10/2026")
    assert fc.startswith("Miami-Dade County, FL Foreclosure Sale 12-07-2026, Auction URL ")


def test_the_file_self_check_accepts_a_tax_deed_note_and_still_rejects_nonsense():
    from foreclosure_listings import writers
    from foreclosure_listings.models import Listing

    def listing(sale_type):
        return Listing(source="miami_dade", county="Miami-Dade", sale_date=D1, street="1 Test St",
                       city="Miami", state="FL", zip="33131", case_number="2026A1",
                       sale_type=sale_type, listing_url="https://miami-dade.realtaxdeed.com/x")

    with tempfile.TemporaryDirectory() as tmp:
        path = writers.write_skiptrace_csv([listing("Tax Deed Sale"), listing("")], Path(tmp), "FL",
                                           "2026-11-28", {"miami_dade": "x"})
        text = path.read_text(encoding="utf-8-sig")
        assert "Tax Deed Sale 12-07-2026" in text and "Foreclosure Sale 12-07-2026" in text
        try:
            writers.write_skiptrace_csv([listing("Auction Sale")], Path(tmp), "FL", "2026-11-29",
                                        {"miami_dade": "x"})
        except writers.SkipTraceCheckFailed as exc:
            assert "Notes does not match the agreed form" in str(exc)
        else:
            raise AssertionError("an unknown sale type must fail the self-check")


def test_address_less_items_are_never_rejects_and_do_not_collapse_into_one_duplicate():
    # 40 items, all with no address, on one date: they share a blank street and
    # ZIP, so routing them through the duplicate check would reject 39 of them.
    pend = [item(i, case=f"2026-{i:06d}-CA-01", parcel="Property Appraiser", folio="",
                 omit_address=True) for i in range(100, 140)]
    cal = calendar(cal_cell(D1, "Foreclosure", 40, 40, "FC"))
    docs = [cal_doc(cal, "2026-12-01")] + [
        items_doc("2026-12-07", n + 1, *pend[n * 10:(n + 1) * 10], seq=n + 1) for n in range(4)]
    out = ADAPTER.parse(docs, CTX)
    assert not out.shape_errors and out.balanced
    assert (len(out.listings), len(out.rejects), len(out.filtered)) == (0, 0, 40)


def test_the_repeated_last_page_does_not_double_count():
    page = [item(i, case=f"2026-{i:06d}-CA-01", street=f"{i} TEST ST") for i in range(1, 4)]
    cal = calendar(cal_cell(D1, "Foreclosure", 3, 3, "FC"))
    docs = [cal_doc(cal, "2026-12-01"),
            items_doc("2026-12-07", 1, *page, seq=1),
            items_doc("2026-12-07", 2, *page, seq=2)]      # the site served page 1 again
    out = ADAPTER.parse(docs, CTX)
    assert not out.shape_errors and out.rows_seen == 3 and len(out.listings) == 3


def test_a_short_read_fails_loudly_and_names_the_date():
    page = [item(i, case=f"2026-{i:06d}-CA-01", street=f"{i} TEST ST") for i in range(1, 11)]
    cal = calendar(cal_cell(D1, "Foreclosure", 23, 24, "FC"))
    docs = [cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page, seq=1)]
    out = ADAPTER.parse(docs, CTX)
    assert out.shape_errors and "2026-12-07" in out.shape_errors[0]
    assert "calendar says 23 active, only 10 read" in out.shape_errors[0]


def test_reading_more_than_the_calendar_declares_is_a_note_not_a_failure():
    page = [item(i, case=f"2026-{i:06d}-CA-01", street=f"{i} TEST ST") for i in range(1, 4)]
    cal = calendar(cal_cell(D1, "Foreclosure", 2, 3, "FC"))
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page, seq=1)], CTX)
    assert not out.shape_errors and len(out.listings) == 3
    assert any("cancellation likely landed mid-run" in n for n in out.notes)


def test_diverging_hosts_are_a_shape_error():
    page = [item(1, street="1 TEST ST")]
    fc_cal = calendar(cal_cell(D1, "Foreclosure", 1, 1, "FC"), cal_cell(D2, "Tax Deed", 1, 1, "TD"))
    # the tax deed host starts showing tax deeds only
    td_cal = calendar(cal_cell(D2, "Tax Deed", 1, 1, "TD"))
    docs = [cal_doc(fc_cal, "2026-12-01", seq=0), cal_doc(td_cal, "2026-12-01", role="cross_check", seq=1),
            items_doc("2026-12-07", 1, *page, seq=2),
            items_doc("2026-12-10", 1, item(2, atype="TAXDEED", case="2026A1", street="2 X ST"), seq=3)]
    out = ADAPTER.parse(docs, CTX)
    assert out.shape_errors and "no longer agree" in out.shape_errors[0]
    assert "2026-12-07" in out.shape_errors[0]


def test_matching_hosts_pass_the_cross_check():
    cal = calendar(cal_cell(D1, "Foreclosure", 1, 1, "FC"))
    docs = [cal_doc(cal, "2026-12-01", seq=0), cal_doc(cal, "2026-12-01", role="cross_check", seq=1),
            items_doc("2026-12-07", 1, item(1, street="1 TEST ST"), seq=2)]
    out = ADAPTER.parse(docs, CTX)
    assert not out.shape_errors and len(out.listings) == 1


def test_a_changed_item_layout_fails_the_source_instead_of_shipping_blanks():
    # the case-number row disappears from most items: a contract change
    broken = item(1, street="1 TEST ST").replace("Case #:", "Docket:")
    items_ = [broken.replace('AITEM_1"', f'AITEM_{i}"') for i in range(1, 8)]
    cal = calendar(cal_cell(D1, "Foreclosure", 7, 7, "FC"))
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *items_, seq=1)], CTX)
    assert out.shape_errors and "case #:" in out.shape_errors[0]


def test_an_unknown_auction_type_is_rejected_not_filed_as_a_foreclosure():
    cal = calendar(cal_cell(D1, "Foreclosure", 1, 1, "FC"))
    page = [item(1, atype="TAXLIEN", street="1 TEST ST")]
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page, seq=1)], CTX)
    assert out.shape_errors == [] and out.listings == []
    assert [r.reason_code for r in out.rejects] == ["SHAPE_MISMATCH"]


def test_a_calendar_that_is_not_a_calendar_fails_instead_of_reading_zero_sales():
    out = ADAPTER.parse([], CTX)
    assert out.shape_errors == ["no documents fetched"]


# ── fetch against a fake site ──────────────────────────────────────────


class FakeHttp:
    """Behaves like the site where it matters: the LOAD answer depends on the
    date last previewed, pages are ten wide, and the last page repeats."""

    def __init__(self, sales, *, taxdeed_sales=None, short_first_read=None):
        self.sales = sales                    # date -> list of item html
        self.td_sales = sales if taxdeed_sales is None else taxdeed_sales
        self.preview = {}
        self.calls = []
        self.short_first_read = short_first_read or {}   # date -> items to drop on 1st read
        self._reads = {}

    def get(self, source_key, url, *, params=None, seq=0, kind="html", **kw):
        params = params or {}
        host = url.split("/")[2]
        self.calls.append((host, dict(params)))
        z = (params.get("zaction") or "").lower()
        if z == "user":
            ts = params["selCalDate"]
            first = date.fromisoformat(ts.split("'")[1].split(" ")[0])
            src = self.td_sales if "taxdeed" in host else self.sales
            cells = [cal_cell(d, "Foreclosure", len(v), len(v), "FC")
                     for d, v in sorted(src.items()) if (d.year, d.month) == (first.year, first.month)]
            return snapshots.make_doc(source_key, kind, url, calendar(*cells).encode(), seq=seq)
        if (params.get("Zmethod") or "").upper() == "PREVIEW":
            self.preview[host] = params["AUCTIONDATE"]
            self._reads[params["AUCTIONDATE"]] = self._reads.get(params["AUCTIONDATE"], 0) + 1
            return snapshots.make_doc(source_key, kind, url, b"<html>preview</html>", seq=seq)
        assert params.get("FNC") == "LOAD"
        m, d, y = (int(x) for x in self.preview[host].split("/"))
        sale = date(y, m, d)
        items_ = list(self.sales[sale])
        n = self.short_first_read.get(sale, 0)
        if n and self._reads.get(self.preview[host]) == 1:     # only the first preview of the date
            items_ = items_[:-n]
        pages = [items_[i:i + 10] for i in range(0, len(items_), 10)]
        page = pages[min(params["bypassPage"], len(pages)) - 1]       # last page repeats
        return snapshots.make_doc(source_key, kind, url, payload(*page).encode(), seq=seq)


def _site(counts):
    sales = {}
    n = 1000
    for d, c in counts.items():
        sales[d] = []
        for _ in range(c):
            n += 1
            sales[d].append(item(n, case=f"2026-{n:06d}-CA-01", street=f"{n} TEST ST"))
    return sales


def _fctx(http):
    return FetchContext(state="FL", run_date="2026-11-28", window_start=WINDOW, http=http, max_pages=50)


def test_fetch_previews_each_date_before_loading_it_and_skips_past_dates():
    sales = _site({date(2026, 12, 2): 4, D1: 23, D2: 9})       # Dec 2 is inside the lead window
    http = FakeHttp(sales)
    docs = FIRM.fetch(_fctx(http))

    seq_calls = [(h, p) for h, p in http.calls if p.get("FNC") == "LOAD" or p.get("Zmethod") == "PREVIEW"]
    last_preview = None
    for _h, p in seq_calls:
        if p.get("Zmethod") == "PREVIEW":
            last_preview = p["AUCTIONDATE"]
        else:
            assert last_preview is not None, "a LOAD ran before any PREVIEW"
    previews = [p["AUCTIONDATE"] for _h, p in seq_calls if p.get("Zmethod") == "PREVIEW"]
    assert previews == ["12/07/2026", "12/10/2026"]            # Dec 2 is before the window

    item_docs = [d for d in docs if d.request["role"] == "items"]
    by_date = {}
    for d in item_docs:
        by_date.setdefault(d.request["auction_date"], []).append(d.request["page"])
    assert by_date == {"2026-12-07": [1, 2, 3], "2026-12-10": [1]}
    # a short last page ends a date with no extra request (a FULL last page costs one: next test)
    assert len([1 for _h, p in seq_calls if p.get("FNC") == "LOAD"]) == 4

    out = ADAPTER.parse(docs, CTX)
    assert not out.shape_errors, out.shape_errors
    assert out.rows_seen == 32 and out.declared_total == 32 and len(out.listings) == 32


def test_a_day_ending_on_a_page_boundary_needs_no_confirmation_request():
    http = FakeHttp(_site({D1: 20}))                           # exactly two full pages
    docs = FIRM.fetch(_fctx(http))
    loads = [p["bypassPage"] for _h, p in http.calls if p.get("FNC") == "LOAD"]
    assert loads == [1, 2]                                     # the declared 20 is met on page 2
    assert len([d for d in docs if d.request["role"] == "items"]) == 2


def test_a_site_holding_fewer_items_than_declared_stops_on_the_repeat_and_fails_loudly():
    sales = _site({D1: 23})
    http = FakeHttp(sales)
    real_get = http.get

    def lying_calendar(source_key, url, **kw):
        res = real_get(source_key, url, **kw)
        if (kw.get("params") or {}).get("zaction") == "user":
            body = res.text.replace('CALACT">23<', 'CALACT">25<').replace('CALSCH">23<', 'CALSCH">25<')
            return snapshots.make_doc(source_key, "html", url, body.encode(), seq=kw.get("seq", 0))
        return res

    http.get = lying_calendar
    docs = FIRM.fetch(_fctx(http))
    loads = [p["bypassPage"] for _h, p in http.calls if p.get("FNC") == "LOAD"]
    assert loads.count(3) >= 1 and max(loads) <= 4             # it terminated, it did not spin
    out = ADAPTER.parse(docs, CTX)
    assert out.shape_errors and "calendar says 25 active, only 23 read" in out.shape_errors[0]


def test_fetch_rereads_a_date_whose_count_disagrees_with_the_calendar():
    http = FakeHttp(_site({D1: 23}), short_first_read={D1: 3})
    docs = FIRM.fetch(_fctx(http))
    previews = [p["AUCTIONDATE"] for _h, p in http.calls if p.get("Zmethod") == "PREVIEW"]
    assert previews == ["12/07/2026", "12/07/2026"]            # read, disagree, read again
    out = ADAPTER.parse(docs, CTX)
    assert not out.shape_errors and out.rows_seen == 23


def test_fetch_walks_months_until_an_empty_one_and_cross_checks_the_taxdeed_host():
    http = FakeHttp(_site({D1: 2, date(2027, 1, 11): 3}))
    docs = FIRM.fetch(_fctx(http))
    cal = [(h, p["selCalDate"][5:12]) for h, p in http.calls if (p.get("zaction") or "") == "user"]
    assert cal == [("miami-dade.realforeclose.com", "2026-12"), ("miami-dade.realtaxdeed.com", "2026-12"),
                   ("miami-dade.realforeclose.com", "2027-01"), ("miami-dade.realtaxdeed.com", "2027-01"),
                   ("miami-dade.realforeclose.com", "2027-02"), ("miami-dade.realtaxdeed.com", "2027-02")]
    assert {d.request["role"] for d in docs} == {"calendar", "cross_check", "items"}
    assert not ADAPTER.parse(docs, CTX).shape_errors


def test_fetch_then_parse_catches_a_taxdeed_host_that_stops_matching():
    sales = _site({D1: 2, D2: 2})
    http = FakeHttp(sales, taxdeed_sales={D2: sales[D2]})      # the other host lost Dec 7
    out = ADAPTER.parse(FIRM.fetch(_fctx(http)), CTX)
    assert out.shape_errors and "no longer agree" in out.shape_errors[0]


# ── snapshots and the pack ─────────────────────────────────────────────


def test_replay_restores_the_per_document_tags_the_parser_depends_on():
    sales = _site({D1: 12, D2: 2})
    docs = FIRM.fetch(_fctx(FakeHttp(sales)))
    direct = ADAPTER.parse(docs, CTX)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for d in docs:
            snapshots.write(d, root, "FL", "2026-11-28")
        snapshots.write_manifest(docs, root, "FL", "miami_dade", "2026-11-28")
        replayed = snapshots.load_run(root, "FL", "miami_dade", "2026-11-28")
    again = ADAPTER.parse(replayed, CTX)
    assert not again.shape_errors
    assert [(l.case_number, l.sale_date) for l in again.listings] == \
           [(l.case_number, l.sale_date) for l in direct.listings]
    assert again.rows_seen == direct.rows_seen == 14


def test_florida_pack_loads_with_67_counties_and_matches_miami_dade_spellings():
    from foreclosure_listings.states.fl.counties import COUNTIES, canonical

    assert len(COUNTIES) == 67
    assert canonical("Miami-Dade County") == canonical("Miami Dade") == "Miami-Dade"
    assert canonical("Saint Johns") == "St. Johns" and canonical("Dade") == ""
    assert "FL" in registry.available_states()
    assert SPEC.state == "FL" and SPEC.enabled and SPEC.supports_server_date_filter


def test_every_registered_florida_county_has_an_adapter_hosts_and_a_real_county_name():
    from foreclosure_listings.states.fl import REALAUCTION
    from foreclosure_listings.states.fl.counties import INDEX

    specs = registry.load_state_pack("FL")
    assert [s.key for s in specs] == list(REALAUCTION) + ["citrus_bid4assets", "collier", "lake_clerk", "okaloosa", "sumter", "sumter_tax_deeds"]
    assert len(specs) == len(REALAUCTION) + 6 == 52
    for spec in specs[:-6]:
        impl = registry.load_adapter(spec)._IMPL
        assert INDEX.canonical(REALAUCTION[spec.key]["county"]), spec.key
        assert impl.hosts and all(h.endswith((".realforeclose.com", ".realtaxdeed.com")) for h in impl.hosts)
    by = {s.key: registry.load_adapter(s)._IMPL for s in specs[:-6]}
    assert callable(registry.load_adapter(specs[-1]).fetch)
    # Miami-Dade alone mirrors; everywhere else every distinct host is fetched in full
    assert by["miami_dade"].cross_host == "miami-dade.realtaxdeed.com" and len(by["miami_dade"].hosts) == 1
    assert by["broward"].hosts == ("broward.realforeclose.com", "broward.realtaxdeed.com")
    assert by["broward"].cross_host == ""
    # one host serving both types is fetched once, not twice
    assert by["brevard"].hosts == ("brevard.realforeclose.com",)
    # tax-deed-only counties have no foreclosure host to fetch
    assert by["hernando"].hosts == ("hernando.realtaxdeed.com",)
    # big counties must not be allowed to read empty; small ones may
    keyed = {s.key: s for s in specs}
    assert not keyed["miami_dade"].may_be_empty and not keyed["broward"].may_be_empty
    assert keyed["gulf"].may_be_empty and keyed["calhoun"].may_be_empty


# ── counties that are not Miami-Dade ───────────────────────────────────


class FakeHosts:
    """Several hosts, each with its own calendar and its own sales, like the real
    separate backends. ``sites``: host -> (calendar code, {date: [item html]})."""

    def __init__(self, sites):
        self.sites, self.preview, self.calls = sites, {}, []

    def get(self, source_key, url, *, params=None, seq=0, kind="html", **kw):
        params = params or {}
        host = url.split("/")[2]
        self.calls.append((host, dict(params)))
        code, sales = self.sites[host]
        label = "Foreclosure" if code == "FC" else "Tax Deed"
        if (params.get("zaction") or "").lower() == "user":
            first = date.fromisoformat(params["selCalDate"].split("'")[1].split(" ")[0])
            cells = [cal_cell(d, label, len(v), len(v), code)
                     for d, v in sorted(sales.items()) if (d.year, d.month) == (first.year, first.month)]
            return snapshots.make_doc(source_key, kind, url, calendar(*cells).encode(), seq=seq)
        if (params.get("Zmethod") or "").upper() == "PREVIEW":
            self.preview[host] = params["AUCTIONDATE"]
            return snapshots.make_doc(source_key, kind, url, b"<html>preview</html>", seq=seq)
        m, d, y = (int(x) for x in self.preview[host].split("/"))
        items_ = sales[date(y, m, d)]
        pages = [items_[i:i + 10] for i in range(0, len(items_), 10)]
        page = pages[min(params["bypassPage"], len(pages)) - 1]
        return snapshots.make_doc(source_key, kind, url, payload(*page).encode(), seq=seq)


def _county(hosts, key="broward", county="Broward"):
    from foreclosure_listings.states.fl.counties import INDEX

    return ra.RealAuction(SPEC, INDEX, county=county, hosts=hosts)


def test_separate_backends_are_each_fetched_in_full_and_link_to_their_own_host():
    fc_items = [item(i, case=f"CACE-26-{i:06d}", street=f"{i} TEST ST", folio=None,
                     parcel=f"4942263002{i:02d}") for i in range(1, 4)]
    td_items = [item(10 + i, atype="TAXDEED", case=f"2026-{i}", cert=str(i), amount="$900.00",
                     street=f"{20 + i} TD AVE", folio=None, parcel=f"5142300802{i:02d}") for i in range(1, 3)]
    fake = FakeHosts({"x.realforeclose.com": ("FC", {D1: fc_items}),
                      "x.realtaxdeed.com": ("TD", {D2: td_items})})
    impl = _county(("x.realforeclose.com", "x.realtaxdeed.com"))
    docs = impl.fetch(_fctx(fake))
    out = impl.parse(docs, CTX)
    assert not out.shape_errors, out.shape_errors
    assert out.rows_seen == out.declared_total == 5 and len(out.listings) == 5
    by_case = {l.case_number: l for l in out.listings}
    assert by_case["CACE-26-000001"].listing_url.startswith("https://x.realforeclose.com/")
    assert by_case["CACE-26-000001"].sale_type == ""
    assert by_case["2026-1"].listing_url.startswith("https://x.realtaxdeed.com/")
    assert by_case["2026-1"].sale_type == "Tax Deed Sale"
    previews = [(h, p["AUCTIONDATE"]) for h, p in fake.calls if p.get("Zmethod") == "PREVIEW"]
    assert previews == [("x.realforeclose.com", "12/07/2026"), ("x.realtaxdeed.com", "12/10/2026")]
    # no cross-check calendar is pulled for a county that is not a mirror
    assert {d.request["role"] for d in docs} == {"calendar", "items"}


def test_the_same_item_id_on_two_hosts_is_two_items_not_a_duplicate():
    a = item(7, case="CASE-A", street="1 ALPHA ST", folio=None)
    b = item(7, atype="TAXDEED", case="CASE-B", street="2 BETA ST", folio=None)
    fake = FakeHosts({"x.realforeclose.com": ("FC", {D1: [a]}), "x.realtaxdeed.com": ("TD", {D1: [b]})})
    impl = _county(("x.realforeclose.com", "x.realtaxdeed.com"))
    out = impl.parse(impl.fetch(_fctx(fake)), CTX)
    assert not out.shape_errors and out.rows_seen == 2
    assert sorted(l.case_number for l in out.listings) == ["CASE-A", "CASE-B"]


def test_a_tax_deed_only_county_fetches_just_its_one_host():
    items_ = [item(1, atype="TAXDEED", case="2026-1TD", street="5 OAK AVE", folio=None,
                   parcel="1260965", parcel_label="Alternate Key:", city_line="DUNNELLON, 34433",
                   cert="9", amount="$1,000.00")]
    fake = FakeHosts({"c.realtaxdeed.com": ("TD", {D1: items_})})
    impl = _county(("c.realtaxdeed.com",), key="citrus", county="Citrus")
    out = impl.parse(impl.fetch(_fctx(fake)), CTX)
    assert not out.shape_errors and len(out.listings) == 1
    got = out.listings[0]
    assert (got.zip, got.city, got.state) == ("34433", "Dunnellon", "FL")     # no state in the city line
    assert got.raw["parcel_id"] == "1260965"                                  # Alternate Key read as the parcel


def test_a_quiet_county_is_ok_only_where_allowed_and_a_broken_calendar_never_is():
    from foreclosure_listings import run
    from dataclasses import replace

    impl = _county(("q.realforeclose.com",), key="gulf", county="Gulf")
    fake = FakeHosts({"q.realforeclose.com": ("FC", {})})              # a real calendar, no sale days
    docs = impl.fetch(_fctx(fake))
    out = impl.parse(docs, CTX)
    assert not out.shape_errors and out.rows_seen == 0 and out.balanced

    strict = replace(SPEC, may_be_empty=False)
    lenient = replace(SPEC, may_be_empty=True)
    assert run._assess(strict, out, [])[0] == "empty"                    # the doctrine for big counties
    status, _detail, warnings, _ = run._assess(lenient, out, [])
    assert status == "ok" and any("quiet county" in w for w in warnings)

    # a login page or an error page is NOT a quiet county, however the spec is set
    class Broken:
        def get(self, source_key, url, **kw):
            return snapshots.make_doc(source_key, "html", url, b"<html>please sign in</html>")

    try:
        impl.fetch(_fctx(Broken()))
    except Exception as exc:
        assert "not a calendar page" in str(exc)
    else:
        raise AssertionError("a page with no calendar cells must fail the fetch")
    doc_ = cal_doc("<html>please sign in</html>", "2026-12-01", host="q.realforeclose.com")
    assert impl.parse([doc_], CTX).shape_errors


def _orange_item(item_id, *, case, street, city_line, parcel):
    """Orange's foreclosure site: labeled div pairs instead of table rows, no Auction Type row,
    and the case number and parcel as links. Values are invented; the structure is the live one."""
    def pair(label, value):
        return (f'<div tabindex="0"class="AD_LBL" style="float:left;">{label}</div>'
                f'<div tabindex="0"class="AD_DTA">{value}</div>')
    body = (pair("Proof of Publication:", "Received")
            + pair("Case #:", f'<a href="https://example.test/doc" target="_blank">{case}</a> ')
            + pair("Final Judgment Amount:", "$250,000.00")
            + pair("Parcel ID:", f'<a href="https://example.test/parcel/{parcel}" target="_blank">{parcel}</a> ')
            + pair("Property Address:", street) + pair("", city_line)
            + pair("Assessed Value:", "$300,000.00") + pair("Plaintiff Max Bid:", "Hidden"))
    return (f'<div id="AITEM_{item_id}" aria-label="Auction Details" class="AUCTION_ITEM PREVIEW" '
            f'aid="{item_id}" rem="0" isset="0"><div class="AUCTION_DETAILS"><div class="ad_tab">{body}</div>'
            '</div></div><div class="AUCTION_ITEM_SPACER">&nbsp;</div>')


def test_orange_foreclosures_use_a_div_layout_with_no_type_row_and_still_parse():
    page = [_orange_item(1, case="2025-CA-012054-O", street="7744 RIFFLE LN",
                         city_line="ORLANDO, 32818", parcel="282202755701250")]
    cal = calendar(cal_cell(D1, "Foreclosure", 1, 1, "FC"))
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page, seq=1)], CTX)
    assert not out.shape_errors and out.balanced, out.shape_errors
    got = out.listings[0]
    assert (got.street, got.city, got.zip) == ("7744 RIFFLE LN", "Orlando", "32818")
    assert got.case_number == "2025-CA-012054-O" and got.raw["parcel_id"] == "282202755701250"
    assert got.sale_type == "" and got.raw["auction_type"] == "FORECLOSURE"   # inferred from the realforeclose host
    assert got.opening_bid == "250000.00"


def test_the_div_layout_type_inference_never_overrides_a_real_type_row():
    # a table-layout item with its own Auction Type keeps it, whatever the host
    page = [item(1, atype="TAXDEED", case="2026-1", cert="1", street="5 OAK AVE", folio=None,
                 amount="$100.00")]
    cal = calendar(cal_cell(D1, "Tax Deed", 1, 1, "TD"))
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page, seq=1)], CTX)
    assert out.listings[0].raw["auction_type"] == "TAXDEED" and out.listings[0].sale_type == "Tax Deed Sale"


def test_placeholder_addresses_from_the_new_counties_are_all_treated_as_no_house_number():
    placeholders = ["NO SITUS", "NOT ASSIGNED", "UNASSIGNED", "UNKNOWN", "ACCESS UNDETERMINED",
                    "NO ADDRESS ON TAX ROLL", "NO STREET", "N/A", "00 UNASSIGNED LOCATION RE",
                    "0 CARPENTERS WAY", "TABASCO RD FERNANDINA BEACH", "ESMT OFF CR 108 YULEE"]
    page = [item(i + 1, case=f"PH-{i}", street=ph, city_line="", folio=None, parcel=f"00-11-22-{i:03d}")
            for i, ph in enumerate(placeholders)]
    cal = calendar(cal_cell(D1, "Foreclosure", 12, 12, "FC"))
    out = ADAPTER.parse([cal_doc(cal, "2026-12-01"), items_doc("2026-12-07", 1, *page[:10], seq=1),
                         items_doc("2026-12-07", 2, *page[10:], seq=2)], CTX)
    assert not out.shape_errors and out.balanced, out.shape_errors
    assert len(out.listings) == len(placeholders)
    assert all(l.street == "" and l.raw["needs_apn_lookup"] for l in out.listings)   # none shipped as a street


def test_county_address_quirks_are_each_handled():
    page = [
        # Broward / Citrus: the city line carries no state
        item(1, case="B-1", street="2217 NE 14 AVE", city_line="WILTON MANORS, 33305", folio=None),
        # Hillsborough tax deed: a street and NO city or ZIP, parcel as a link
        item(2, case="H-1", street="7710 GRAY MOSS LN", city_line="", folio="0440480000", parcel="0440480000"),
        # Escambia: the ZIP is appended to the street and must not become a unit
        item(3, case="E-1", street="3559 NOBLES ST 32514", city_line="PENSACOLA, FL- 32514", folio=None),
        item(11, case="E-2", street="2521 GULF BREEZE AVE 32507", city_line="", folio=None),
        item(12, case="E-3", street="100 BEULAH RD", city_line="PENSACOLA BEULAH RD 32514", folio=None),
        item(13, case="E-4", street="55 MAIN ST 12345", city_line="", folio=None),
        # Flagler / Indian River: house number run into the street name
        item(4, case="F-1", street="20ROXANNE LN", city_line="PALM COAST, FL- 32164", folio=None),
        item(5, case="I-1", street="78021ST CT", city_line="VERO BEACH, FL- 32962", folio=None),
        # Clay: house number 0 means land
        item(6, case="C-1", street="0 COUNTY ROAD 214", city_line="KEYSTONE HEIGHTS, FL- 32656", folio=None,
             parcel="12-34-56"),
        # Bay: a township-range legal description, not an address
        item(7, case="Y-1", street="22 1N 12W", city_line="FOUNTAIN, FL- 32438", folio=None,
             parcel="01372-000-000"),
        # Hernando: a bare road name, parcel under a different label
        item(8, case="N-1", street="PAPERCRAFT AVE", city_line="WEEKI WACHEE, FL- 34614", folio=None,
             parcel="01428734", parcel_label="Parcel Key:"),
        # a county placeholder instead of a parcel number
        item(9, case="P-1", street="", city_line="", folio=None, parcel="Property Appraiser",
             omit_address=True),
    ]
    out = ADAPTER.parse([cal_doc(calendar(cal_cell(D1, "Foreclosure", 9, 9, "FC")), "2026-12-01"),
                         items_doc("2026-12-07", 1, *page, seq=1)], CTX)
    assert not out.shape_errors and out.balanced, out.shape_errors
    by = {l.case_number: l for l in out.listings}

    b = by["B-1"]
    assert (b.street, b.city, b.zip, b.state) == ("2217 NE 14th AVE", "Wilton Manors", "33305", "FL")

    h = by["H-1"]
    assert (h.street, h.city, h.zip) == ("7710 GRAY MOSS LN", "", "")   # the SiftMap stage supplies these

    e = by["E-1"]
    assert (e.street, e.unit) == ("3559 NOBLES ST", "")
    e2 = by["E-2"]                                  # no city line at all: the appended ZIP IS the ZIP
    assert (e2.street, e2.unit, e2.zip) == ("2521 GULF BREEZE AVE", "", "32507")
    assert by["E-3"].zip == "32514" and by["E-3"].street.endswith("BEULAH RD")   # "RD 32514" is not a state
    assert by["E-4"].unit == "12345" and by["E-4"].zip == ""   # a non-Florida 5-digit token is a unit, not a ZIP

    assert by["F-1"].raw["review_reason"].startswith("the county's address looks malformed")
    assert "malformed" in by["I-1"].raw["review_reason"]
    assert "review_reason" not in b.raw

    for case in ("C-1", "Y-1", "N-1"):                                  # land-like: set aside for the parcel check
        assert by[case].street == "" and by[case].raw["needs_apn_lookup"] is True, case
    assert by["C-1"].raw["street_without_number"] == "0 COUNTY ROAD 214"
    assert by["N-1"].raw["parcel_id"] == "01428734"

    assert [l.case_number for l in out.filtered] == ["P-1"]
    assert out.filtered[0].filter_reason.startswith("no address yet")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
