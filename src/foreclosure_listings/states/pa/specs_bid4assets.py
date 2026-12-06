"""Pennsylvania sheriff sales sold on Bid4Assets: 15 county storefronts.

All public (calendar + auction pages, no login, no registration). Verified live
2026-12-06. The reading logic is ``firms.bid4assets``; each county is one row in
``BID4ASSETS`` below and a ten-line wrapper in ``sources/<county>_bid4assets.py``.

Every storefront answers ``POST /sheriffsales/landingpagesearch`` with its whole
list in one call plus its own ``total`` (no paging, Philadelphia included), so
a county costs 2 requests plus one auction page per live row whose list address
cannot be split into street, city and ZIP by itself. Measured on 2026-12-06:

=============  =====  ======================================  ==================
county         rows   list Address form                       detail pages needed
=============  =====  ======================================  ==================
Adams            53   street only                             live rows (50)
Armstrong        25   ``ST, CITY PA ZIP`` (one ``PR`` typo)   0
Beaver           78   street only                             live rows (75)
Bedford          27   ``ST, CITY PA ZIP``                     0
Bradford         12   street only                             live rows (12)
Cameron           0   (no auctions; total 0)                  0
Carbon           66   ``ST, CITY, PA ZIP``                    0
Chester         109   ``ST, CITY PA ZIP``                     0
Columbia         14   ``ST , CITY, PA ZIP``                   0
Elk               7   street only                             live rows (7)
Franklin         64   ``ST, CITY, PA ZIP``                    0
Monroe          159   street only (some a/k/a)                live rows (131)
Montgomery      233   ``ST CITY PA ZIP`` (no comma)           live rows (176)
Philadelphia    969   ``ST PHILADELPHIA PA ZIP``              0 (fixed city)
Schuylkill      125   street only                             live rows (119)
=============  =====  ======================================  ==================

About 570 auction pages in total, all on ``www.bid4assets.com``: with a
pack-level ``RATE_LIMITS = {"bid4assets.com": 1.0}`` a full fetch of the family
is roughly 10 minutes; at 0.5 s roughly 5. The measured need is one request per
second, which is also what the site is comfortable with.

Row-count floors: observed rows include closed sales (Sold, Sold to Plaintiff)
that stay listed for a while, so the floor is set at about a third of the
2026-12-06 count (a collapse alarm, not a quiet-day alarm) and the ceiling at
about four times it. Uncalibrated until three clean runs exist.
"""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

# key prefix -> storefront slug, canonical county, rows observed 2026-12-06, may_be_empty, fixed_city
BID4ASSETS = {
    "adams": {"county": "Adams", "slug": "adamscountysheriffsales", "seen": 53},
    "armstrong": {"county": "Armstrong", "slug": "armstrongpasheriffsales", "seen": 25},
    "beaver": {"county": "Beaver", "slug": "beavercountypasheriffsales", "seen": 78},
    "bedford": {"county": "Bedford", "slug": "BedfordPASheriffSales", "seen": 27},
    "bradford": {"county": "Bradford", "slug": "BradfordPASheriffSales", "seen": 12},
    "cameron": {"county": "Cameron", "slug": "CameronPASheriffSales", "seen": 0},
    "carbon": {"county": "Carbon", "slug": "CarbonPASheriffSales", "seen": 66},
    "chester": {"county": "Chester", "slug": "chestercopasheriffsales", "seen": 109},
    "columbia": {"county": "Columbia", "slug": "ColumbiaPASheriffSales", "seen": 14},
    "elk": {"county": "Elk", "slug": "elksheriffsales", "seen": 7},
    "franklin": {"county": "Franklin", "slug": "franklincountypasheriffsales", "seen": 64},
    "monroe": {"county": "Monroe", "slug": "monroecountysheriffsales", "seen": 159},
    "montgomery": {"county": "Montgomery", "slug": "MontcoPASheriff", "seen": 233},
    "philadelphia": {"county": "Philadelphia", "slug": "philaforeclosures", "seen": 969,
                     "fixed_city": "Philadelphia"},
    "schuylkill": {"county": "Schuylkill", "slug": "SchuylkillSheriffSales", "seen": 125},
}

# Small counties where a month with nothing scheduled is a normal answer.
_MAY_BE_EMPTY = {"cameron", "elk", "bradford", "columbia", "armstrong", "bedford"}

_NOTES = {
    "adams": "Address is the street only; city and ZIP come from each auction page. 3 of 53 stayed.",
    "armstrong": "Address 'ST, CITY PA ZIP'; one row writes the state as 'PR' (read as PA, warned).",
    "beaver": "Address is the street only; parcel can hold two ids separated by ';' (first is used).",
    "bedford": "Address 'ST, CITY PA ZIP'; 3 postponed; parcels like 'G.09-B.05-012', two ids joined by '&' on some.",
    "bradford": "Address is the street only; no parcel number published.",
    "cameron": "No auctions on 2026-12-06 (total 0). An empty storefront is accepted only because the "
               "calendar page, landing id and an empty Data array with total 0 were all read.",
    "carbon": "Address 'ST, CITY, PA ZIP'; 18 of 66 postponed; no parcel number published.",
    "chester": "Address 'ST, CITY PA ZIP'; city sometimes 'X AKA Y' (first name kept); parcel is 'Unknown' "
               "on every row (treated as none).",
    "columbia": "Address 'ST , CITY, PA ZIP' (stray space); parcel is padded with spaces.",
    "elk": "Address is the street only; the page's mailing city can differ from the township.",
    "franklin": "Address 'ST, CITY, PA ZIP'; parcel like '21-0N06.-135.-000000'.",
    "monroe": "Address is the street only, some with 'A/K/A' (primary kept; the aka is used when the "
              "primary has no house number); 159 rows include 11 already sold and 15 stayed.",
    "montgomery": "Address 'ST CITY PA ZIP' with NO comma, so each live row's auction page supplies the "
                  "street/city boundary; a 'Unit 13' can sit in front of the city. 233 rows include 13 sold.",
    "philadelphia": "Address 'ST PHILADELPHIA PA ZIP' (city fixed, so no auction pages are fetched). "
                    "969 rows: 733 Preview, 94 postponed, 94 sold to plaintiff, 33 stayed, 15 sold. "
                    "Sales run the first Tuesday of the month. Parcel is the 9-digit OPA number.",
    "schuylkill": "Address is the street only; the auction page supplies city and ZIP.",
}


def _spec(prefix, cfg):
    seen = cfg["seen"]
    return SourceSpec(
        key=f"{prefix}_bid4assets",
        name=f"{cfg['county']} County Sheriff sales (Bid4Assets)",
        state=STATE,
        common_url=f"https://www.bid4assets.com/{cfg['slug']}/calendar",
        transport="http",
        trust=80,
        expected_min_rows=max(1, seen // 3) if seen else 0,
        expected_max_rows=max(300, seen * 4),
        may_be_empty=prefix in _MAY_BE_EMPTY or seen == 0,
        notes=("Bid4Assets storefront, public, no login. Verified 2026-12-06: " + _NOTES[prefix]
               + f" ({seen} rows on that day.) See firms/bid4assets.py."),
    )


SPECS = [_spec(k, c) for k, c in BID4ASSETS.items()]
