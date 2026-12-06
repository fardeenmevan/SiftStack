"""Ohio pack: parcel formats, the Ohio RealAuction markup, Stark. No network.

Run: python tests/test_foreclosure_listings_oh.py
"""

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from foreclosure_listings import registry  # noqa: E402
from foreclosure_listings.firms import realauction as ra  # noqa: E402
from foreclosure_listings.states.oh import apn_formats as fmt  # noqa: E402
from foreclosure_listings.states.oh.sources import stark  # noqa: E402

PAIRS = json.loads((ROOT / "src/foreclosure_listings/states/oh/apn_pairs.json").read_text(encoding="utf-8"))


def test_summit_example_from_the_brief():
    # 1397 Carey Ave, Akron: the auction says 6823603, SiftMap stores 68-23603.
    assert fmt.to_siftmap("Summit", "6823603") == "68-23603"
    assert fmt.to_siftmap("Summit", "0211206") == "02-11206"


def test_every_verified_pair_reproduces():
    # Two Clermont parcels carry a literal dot placeholder ("050117.608"); no rule is claimed.
    known_odd = {("clermont", "034446.010A"), ("clermont", "050117.608")}
    bad = [(k, a, s, fmt.to_siftmap(k, a)) for k, ps in PAIRS.items() for a, s in ps
           if (k, a) not in known_odd
           and (fmt.to_siftmap(k, a) or "").upper() != s.upper()]
    assert not bad, bad


def test_counties_whose_numbering_differs_are_not_guessed():
    assert fmt.to_siftmap("Warren", "0130451007") is None
    assert fmt.to_siftmap("Mercer", "41-010700.0000") is None


def test_special_rules():
    assert fmt.to_siftmap("Hamilton", "51-5-42") == "051-0005-0042-00"
    assert fmt.to_siftmap("Ross", "171408141") == "17-14-08-141.000"
    assert fmt.to_siftmap("Ross", "305446026704 E 2ND ST") == "30-54-46-026.000"
    assert fmt.to_siftmap("Stark", "02-15688") == "00-215688"
    assert fmt.to_siftmap("Clermont", "323018G092") == "32-30-18g-092"


def test_unknown_or_blank_parcels_are_left_alone():
    assert fmt.to_siftmap("Summit", "") is None
    assert fmt.to_siftmap("Belmont", "SEE SPECIAL NOTE") is None
    assert fmt.to_siftmap("Nowhere", "123456") is None


def test_every_county_has_a_source_and_a_rule_or_a_reason():
    specs = {s.key for s in registry.load_state_pack("OH")}
    assert len(specs) == 88
    for key in specs:
        registry.load_adapter(next(s for s in registry.load_state_pack("OH") if s.key == key))
    covered = set(fmt.FORMATS) | set(fmt.RULES) | fmt.NO_MAPPING
    assert specs <= covered, sorted(specs - covered)


CAL = ("<div class='CALBOX CALW5 CALSELF ' dayid='12/04/2026' ><span class='CALNUM'>4</span> "
       "<span tabindex='0' class='CALTEXT'><b>Foreclosure</b><br><span class='CALMSG'>"
       "<span class=\"CALACT\">8</span> / <span  class=\"CALSCH\">10</span> FC<br></span>"
       "<span class=\"CALTIME\"> 10:00 AM ET</span></span></div>")


def test_ohio_calendar_label_in_bold():
    cal = ra.parse_calendar(CAL)
    assert cal[date(2026, 12, 4)]["entries"] == [("Foreclosure", 8, 10, "FC")]


ITEM = ('<div tabindex="0"id="AITEM_57449" class="AUCTION_ITEM PREVIEW"><div class="AUCTION_DETAILS">'
        '<table class="ad_tab"><tbody>'
        '<tr><th class="AD_LBL">Case #:</th><td class="AD_DTA"> CV2025062593 (11313)</td></tr>'
        '<tr><th class="AD_LBL">Parcel ID:</th><td class="AD_DTA"> 43-005-14-16-011-000 &amp; 012-000</td></tr>'
        '<tr><th class="AD_LBL">Property Address:</th><td class="AD_DTA">2459 15TH STREET</td></tr>'
        '<tr><th class="AD_LBL"></th><td class="AD_DTA">{city}</td></tr>'
        '<tr><th class="AD_LBL">Opening Bid:</th><td class="AD_DTA">$100,000.00</td></tr>'
        '</tbody></table></div></div>')


def _listing(city_line):
    firm = ra.RealAuction.__new__(ra.RealAuction)
    firm.spec = type("S", (), {"key": "summit"})()
    firm.state, firm.county, firm.default_type = "OH", "Summit", "FORECLOSURE"
    firm.url_host, firm.cross_host, firm.hosts = "", "", ("summit.sheriffsaleauction.ohio.gov",)
    frag = ITEM.format(city=city_line)
    (item_id, part), = list(ra.RealAuction._split_items(frag))
    fields, rows = ra.RealAuction._fields(part)
    fields["auction type:"] = firm.default_type      # parse() fills this in: Ohio has no such row
    doc = type("D", (), {"sha256": "x"})()
    return firm._to_listing("summit.sheriffsaleauction.ohio.gov", item_id, "2026-12-04", doc,
                            fields, rows, 0, {})[0]


def test_ohio_item_markup_case_parcel_and_city_line():
    l = _listing("CUYAHOGA FALLS , 44223")
    assert (l.case_number, l.raw["sale_id"]) == ("CV2025062593", "11313")
    assert l.raw["parcel_id"] == "43-005-14-16-011-000"          # first of the pair
    assert l.raw["parcels_all"].endswith("012-000")
    assert (l.city, l.zip, l.state) == ("Cuyahoga Falls", "44223", "OH")


def test_zip_plus_four_without_a_dash_and_no_zip():
    assert _listing("CLEVELAND , 441030000").zip == "44103"
    l = _listing("Quincy , NO ZIP")
    assert (l.city, l.zip) == ("Quincy", "")


def test_unit_on_the_city_line_is_kept_not_dropped():
    # Berks PA, 1517 Hill Rd: the second line is "UNIT 4E, ADING" (truncated city).
    l = _listing("UNIT 4E, ADING")
    assert l.unit == "4E" and l.street.startswith("2459")
    assert ra.peel_unit_from_city_line("UNIT 4E, READING, PA 19602") == ("4E", "READING, PA 19602")
    assert ra.peel_unit_from_city_line("READING, PA 19602") == ("", "READING, PA 19602")
    assert _listing("UNIT 4E, AKRON, OH 44303").zip == "44303"


STARK_DATE = """<table id="_ctl0_ContentPlaceHolder1_dlSales"><tr>
<td class="detailStyle"><table><tr><td><span class="titleStyle">Case #:</span><br />2026CV00945</td>
<td><span class="titleStyle">Appraised</span><br />$198,000.00</td>
<td><span class="titleStyle">Start Bid</span><br />$132,000.00</td>
<td><span class="titleStyle">High Bid</span><br />Not Sold</td></tr>
<tr><td><span class="titleStyle">Parcels:</span><br />02-15688</td>
<td><span class="titleStyle">Address:</span><br />308 VALLEYVIEW AVENU...<br /></td>
<td><span class="titleStyle">City:</span><br />Canton</td></tr></table></td></tr></table>
<span id="_ctl0_ContentPlaceHolder1_lblTotalRecordCount">1 Record</span>"""


def test_stark_block_and_expanded_class():
    bl, count, _t, _b, _f = stark.blocks(STARK_DATE)
    assert count == 1 and bl[0]["fields"]["parcels:"] == "02-15688"
    assert bl[0]["fields"]["address:"].endswith("...")             # truncated until Details is read
    expanded = STARK_DATE.replace("detailStyle", "seletedDataStyle")
    assert len(stark.blocks(expanded)[0]) == 1                      # the pressed case's own class


def test_stark_pending_dates_skip_no_sale():
    html = ('<table id="_ctl0_ContentPlaceHolder1_dlPendingSales"><tr><td><a>12/7/2026</a></td>'
            '<td><a>1/18/2027</a><br>No Sale</td></tr></table>')
    assert stark.pending_dates(html) == [("12/7/2026", False), ("1/18/2027", True)]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
