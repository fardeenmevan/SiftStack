"""Florida source pack, built county by county.

Florida's clerks run their online sales on one platform (RealAuction), so every
county is a row in ``REALAUCTION`` below and a ten-line wrapper over
``foreclosure_listings.firms.realauction``. Hosts come from
``FL_RealForeclose_RealTaxDeed_Counties_Websites.csv`` (Fardeen, 2026-11-28).

**Which hosts to fetch is a per-county fact, not a pattern.** Probed 2026-11-28:
Miami-Dade is the only county whose realforeclose and realtaxdeed hostnames are
one backend (``mirror``). Everywhere else they are two backends (foreclosures
only on one, tax deeds only on the other), except Baker, Brevard, Calhoun and
Charlotte, where the CSV lists a single host that carries both. Verify a new
county before adding it; do not assume.

Counties whose sale calendar can honestly be empty (a small county with nothing
scheduled) set ``may_be_empty``; the adapter proves the calendar page was read
by counting its day cells, so a broken page still fails. Big counties leave it
off, so an empty read there is a failure.

Row-count floors are **uncalibrated** (0) except Miami-Dade, which was set from
one observation. The runner compares against the trailing median once a few
runs exist. Tighten after three clean runs.

Citrus foreclosures are on Bid4Assets, a different platform, and have their own
source (``citrus_bid4assets``, public pages, no login needed). Not built:
foreclosures in Hendry, Hernando and Highlands (no RealForeclose site).
"""

from foreclosure_listings.models import SourceSpec

STATE = "FL"

# key -> how to reach the county. ``mirror`` = fetch fc_host in full and only
# COMPARE td_host's calendar (Miami-Dade). Otherwise every distinct host is
# fetched in full.
REALAUCTION = {
    "miami_dade": {"county": "Miami-Dade", "fc_host": "miami-dade.realforeclose.com",
                   "td_host": "miami-dade.realtaxdeed.com", "mirror": True},
    "alachua": {"county": "Alachua", "fc_host": "alachua.realforeclose.com",
                "td_host": "alachua.realtaxdeed.com"},
    "baker": {"county": "Baker", "fc_host": "baker.realforeclose.com",
              "td_host": "baker.realforeclose.com"},
    "bay": {"county": "Bay", "fc_host": "bay.realforeclose.com",
            "td_host": "bay.realtaxdeed.com"},
    "brevard": {"county": "Brevard", "fc_host": "brevard.realforeclose.com",
                "td_host": "brevard.realforeclose.com"},
    "broward": {"county": "Broward", "fc_host": "broward.realforeclose.com",
                "td_host": "broward.realtaxdeed.com"},
    "calhoun": {"county": "Calhoun", "fc_host": "calhoun.realforeclose.com",
                "td_host": "calhoun.realforeclose.com"},
    "charlotte": {"county": "Charlotte", "fc_host": "charlotte.realforeclose.com",
                  "td_host": "charlotte.realforeclose.com"},
    "citrus": {"county": "Citrus", "fc_host": "", "td_host": "citrus.realtaxdeed.com"},
    "clay": {"county": "Clay", "fc_host": "clay.realforeclose.com",
             "td_host": "clay.realtaxdeed.com"},
    "duval": {"county": "Duval", "fc_host": "duval.realforeclose.com",
              "td_host": "duval.realtaxdeed.com"},
    "escambia": {"county": "Escambia", "fc_host": "escambia.realforeclose.com",
                 "td_host": "escambia.realtaxdeed.com"},
    "flagler": {"county": "Flagler", "fc_host": "flagler.realforeclose.com",
                "td_host": "flagler.realtaxdeed.com"},
    "gilchrist": {"county": "Gilchrist", "fc_host": "gilchrist.realforeclose.com",
                  "td_host": "gilchrist.realtaxdeed.com"},
    "gulf": {"county": "Gulf", "fc_host": "gulf.realforeclose.com",
             "td_host": "gulf.realtaxdeed.com"},
    "hendry": {"county": "Hendry", "fc_host": "", "td_host": "hendry.realtaxdeed.com"},
    "hernando": {"county": "Hernando", "fc_host": "", "td_host": "hernando.realtaxdeed.com"},
    "highlands": {"county": "Highlands", "fc_host": "", "td_host": "highlands.realtaxdeed.com"},
    "hillsborough": {"county": "Hillsborough", "fc_host": "hillsborough.realforeclose.com",
                     "td_host": "hillsborough.realtaxdeed.com"},
    "indian_river": {"county": "Indian River", "fc_host": "indian-river.realforeclose.com",
                     "td_host": "indian-river.realtaxdeed.com"},
    "jackson": {"county": "Jackson", "fc_host": "jackson.realforeclose.com",
                "td_host": "jackson.realtaxdeed.com"},
    "lake": {"county": "Lake", "fc_host": "", "td_host": "lake.realtaxdeed.com"},
    "lee": {"county": "Lee", "fc_host": "lee.realforeclose.com", "td_host": "lee.realtaxdeed.com"},
    "leon": {"county": "Leon", "fc_host": "leon.realforeclose.com", "td_host": "leon.realtaxdeed.com"},
    "manatee": {"county": "Manatee", "fc_host": "manatee.realforeclose.com", "td_host": "manatee.realforeclose.com"},
    "marion": {"county": "Marion", "fc_host": "marion.realforeclose.com", "td_host": "marion.realtaxdeed.com"},
    "martin": {"county": "Martin", "fc_host": "martin.realforeclose.com", "td_host": "martin.realtaxdeed.com"},
    "monroe": {"county": "Monroe", "fc_host": "", "td_host": "monroe.realtaxdeed.com"},
    "nassau": {"county": "Nassau", "fc_host": "nassau.realforeclose.com", "td_host": "nassau.realtaxdeed.com"},
    "okeechobee": {"county": "Okeechobee", "fc_host": "okeechobee.realforeclose.com", "td_host": "okeechobee.realforeclose.com"},
    "orange": {"county": "Orange", "fc_host": "myorangeclerk.realforeclose.com", "td_host": "orange.realtaxdeed.com"},
    "osceola": {"county": "Osceola", "fc_host": "", "td_host": "osceola.realtaxdeed.com"},
    "palm_beach": {"county": "Palm Beach", "fc_host": "palmbeach.realforeclose.com", "td_host": "palmbeach.realtaxdeed.com"},
    "pasco": {"county": "Pasco", "fc_host": "pasco.realforeclose.com", "td_host": "pasco.realtaxdeed.com"},
    "pinellas": {"county": "Pinellas", "fc_host": "pinellas.realforeclose.com", "td_host": "pinellas.realtaxdeed.com"},
    "polk": {"county": "Polk", "fc_host": "polk.realforeclose.com", "td_host": "polk.realtaxdeed.com"},
    "putnam": {"county": "Putnam", "fc_host": "putnam.realforeclose.com", "td_host": "putnam.realtaxdeed.com"},
    "st_johns": {"county": "St. Johns", "fc_host": "saintjohns.realforeclose.com", "td_host": ""},
    "st_lucie": {"county": "St. Lucie", "fc_host": "stlucie.realforeclose.com", "td_host": "stlucie.realforeclose.com"},
    "santa_rosa": {"county": "Santa Rosa", "fc_host": "santarosa.realforeclose.com", "td_host": "santarosa.realtaxdeed.com"},
    "sarasota": {"county": "Sarasota", "fc_host": "sarasota.realforeclose.com", "td_host": "sarasota.realtaxdeed.com"},
    "seminole": {"county": "Seminole", "fc_host": "seminole.realforeclose.com", "td_host": "seminole.realtaxdeed.com"},
    "suwannee": {"county": "Suwannee", "fc_host": "", "td_host": "suwannee.realtaxdeed.com"},
    "volusia": {"county": "Volusia", "fc_host": "volusia.realforeclose.com", "td_host": "volusia.realtaxdeed.com"},
    "walton": {"county": "Walton", "fc_host": "walton.realforeclose.com", "td_host": "walton.realforeclose.com"},
    "washington": {"county": "Washington", "fc_host": "washington.realforeclose.com", "td_host": "washington.realtaxdeed.com"},
}

# Counties where "no sale on the calendar" is a normal answer.
_MAY_BE_EMPTY = {"lake", "martin", "monroe", "nassau", "okeechobee", "osceola", "putnam",
                 "st_johns", "santa_rosa", "suwannee", "walton", "washington", "baker", "bay", "calhoun", "citrus", "clay", "flagler", "gilchrist", "gulf",
                 "hendry", "hernando", "highlands", "indian_river", "jackson"}

# What each county looked like on 2026-11-28, for the spec notes.
_OBSERVED = {
    "alachua": "FC 35 / TD 15 active; FC items carry no parcel or address yet.",
    "baker": "one host serves both types; 6 active.",
    "bay": "FC 22 / TD 6 active; TD includes legal descriptions ('22 1N 12W').",
    "brevard": "one host serves both types; 185 active, about 4 in 22 sampled FC lack an address.",
    "broward": "FC 258 / TD 73 active; city line has NO state ('WILTON MANORS, 33305'); "
               "parcel is plain text; about half of sampled FC lack an address.",
    "calhoun": "no sale on the calendar on 2026-11-28; the calendar page is valid.",
    "charlotte": "one host serves both types; 91 active.",
    "citrus": "tax deeds only on RealTaxDeed (56 active, one sale day); the parcel label is "
              "'Alternate Key' and the city line has no state. Foreclosures are on Bid4Assets.",
    "clay": "FC 22 / TD 5 active; a TD address with house number 0.",
    "duval": "FC 159 / TD 175 active; about half of sampled FC lack an address.",
    "escambia": "FC 58 / TD 44 active; TD street has the ZIP appended.",
    "flagler": "FC 16 / TD 1 active; house number run into the street name ('20ROXANNE LN').",
    "gilchrist": "TD only 12 active; no FC on the calendar.",
    "gulf": "no sale on the calendar on 2026-11-28; the calendar page is valid.",
    "hendry": "tax deeds only, 11 active; no RealForeclose site.",
    "hernando": "tax deeds only, 10 active; parcel label 'Parcel Key'; bare road names with no number.",
    "highlands": "tax deeds only, 171 active across 6 sale days; no RealForeclose site.",
    "hillsborough": "FC 245 / TD 37 active; about half of sampled FC lack an address; TD has a "
                    "street but NO city or ZIP, and the parcel as a link.",
    "indian_river": "FC 16 / TD 3 active; house number run into the street ('78021ST CT').",
    "jackson": "FC 6 / TD 18 active.",
    "lake": 'tax deeds only, 57 active; bare road names with no house number.',
    "lee": "FC 226 / TD 186 active; about 3 in 5 sampled FC lack an address; TD has 'ACCESS UNDETERMINED'.",
    "leon": 'FC 43 active; TD host has no sale on the calendar.',
    "manatee": 'one host serves both types; 81 active.',
    "marion": "FC 74 / TD 133 active; TD has 'NO SITUS' placeholders.",
    "martin": "FC 9 / TD 19 active; 'UNASSIGNED' and 'NOT ASSIGNED' placeholders.",
    "monroe": 'tax deeds only; nothing on the calendar on 2026-11-28 (the calendar page is valid).',
    "nassau": 'FC 9 / TD 2 active; a TD street has the city glued on and no city line.',
    "okeechobee": 'one host serves both types; 7 active.',
    "orange": 'FC 323 / TD 50 active. The FC host is myorangeclerk.realforeclose.com and uses a different markup (labeled div pairs, no Auction Type row), which the parser reads; its city line has no state.',
    "osceola": 'tax deeds only, 26 active; bare road names.',
    "palm_beach": 'FC 212 / TD 97 active.',
    "pasco": "FC 57 / TD 33 active; city line has no state; TD 'UNKNOWN' addresses.",
    "pinellas": 'FC 85 / TD 31 active.',
    "polk": "FC 206 / TD 36 active; about half of sampled FC lack an address; a '0 ...' house number.",
    "putnam": "FC 22 / TD 120 active; '00 UNASSIGNED LOCATION RE'.",
    "st_johns": 'foreclosures only (no tax deed host in the CSV), 28 active; host is saintjohns.',
    "st_lucie": 'one host serves both types; 87 active; host is stlucie.',
    "santa_rosa": "FC 15 / TD 31 active; 'NO ADDRESS ON TAX ROLL'.",
    "sarasota": 'FC 53 active; TD host has no sale on the calendar; city line has no state.',
    "seminole": 'FC 45 / TD 15 active.',
    "suwannee": 'tax deeds only; nothing on the calendar on 2026-11-28 (the calendar page is valid).',
    "volusia": "FC 169 / TD 47 active; more than half of sampled TD lack a street ('NO STREET').",
    "walton": 'one host serves both types; 8 active.',
    "washington": 'FC 1 / TD 54 active; bare road names.',
}


def _spec(key, cfg):
    name = f"{cfg['county']} County Clerk (RealForeclose + RealTaxDeed)" if cfg["fc_host"] and cfg["td_host"] \
        else f"{cfg['county']} County Clerk (RealTaxDeed)"
    hosts = [h for h in dict.fromkeys((cfg["fc_host"], cfg["td_host"])) if h]
    if key == "miami_dade":
        notes = ("Verified 2026-11-28. miami-dade.realforeclose.com and "
                 "miami-dade.realtaxdeed.com are ONE backend: identical calendars "
                 "(FC and TD mixed on both) and identical item ids per date, so only "
                 "realforeclose is fetched and the taxdeed calendar is compared as a "
                 "tripwire. Every Notes URL is the realtaxdeed sale-date page. The calendar "
                 "declared count matched the items read on all 15 in-window dates (317 "
                 "items). The clerk publishes the address and parcel only ~3-4 weeks "
                 "before the sale: 236 of 310 foreclosures had neither, so those are "
                 "filtered as 'no address yet' and ship the day an address appears. Item "
                 "detail pages need a login.")
    else:
        notes = (f"Hosts: {', '.join(hosts)}. Observed 2026-11-28: {_OBSERVED.get(key, '')} "
                 "Each distinct host is fetched in full (the two hostnames are separate "
                 "backends outside Miami-Dade); see firms/realauction.py.")
    return SourceSpec(
        key=key,
        name=name,
        state=STATE,
        common_url=f"https://{cfg['fc_host'] or cfg['td_host']}/",
        transport="http",
        # The clerk's own data: street, city, ZIP and parcel straight from the court.
        trust=85,
        expected_min_rows=40 if key == "miami_dade" else 0,
        expected_max_rows=5000,
        supports_server_date_filter=True,
        may_be_empty=key in _MAY_BE_EMPTY,
        notes=notes,
    )


SOURCES = [_spec(k, c) for k, c in REALAUCTION.items()] + [
    SourceSpec(
        key="citrus_bid4assets",
        name="Citrus County Clerk foreclosures (Bid4Assets)",
        state=STATE,
        common_url="https://www.bid4assets.com/CitrusFLForeclosures/calendar",
        transport="http",
        trust=85,
        expected_min_rows=0,
        expected_max_rows=2000,
        notes="Citrus sells foreclosures on Bid4Assets (its tax deeds are the `citrus` "
              "RealTaxDeed source). Verified 2026-11-28, all public, no login: POST "
              "/sheriffsales/landingpagesearch returns the whole list as JSON in a Kendo "
              "grid with its own count (37 auctions, 35 Preview + 2 Stayed); each live "
              "auction's /auction/index/{id} page is fetched for the full Location "
              "(street, city, ZIP) and Parcel ID, because the grid's Address is often "
              "street-only or city-only. Stayed and postponed auctions are filtered with "
              "their status as the reason.",
    ),
    SourceSpec(
        key="collier",
        name="Collier County Clerk foreclosure sales (ShowCase calendar) + Property Appraiser parcels",
        state=STATE,
        common_url="https://cms.collierclerk.com/ShowCaseWeb/",
        transport="http",
        # The address is NOT published by the clerk: it is inferred by matching the
        # defendants to the appraiser's owner roll, so this ranks below a clerk that
        # prints the address itself (85) and above nothing it could be mistaken for.
        trust=70,
        expected_min_rows=0,
        expected_max_rows=500,
        may_be_empty=True,
        notes="Collier runs no RealForeclose site. Verified 2026-11-29: ShowCaseWeb is an "
              "Angular app over a JSON API that needs only an anonymous 'Public' token "
              "(POST sci/account/authenticate, no captcha: captchaEnabled=0). Calendar: "
              "sci/calendar/summary (event type 77 = Foreclosure Sale, location 60 = "
              "Naples Multi-Purpose Room) gives the sale days and a per-day count; "
              "sci/calendar/details gives the case numbers (the count equals the DISTINCT "
              "case numbers, a case can repeat as several event rows); sci/case/{sid}/parties "
              "gives plaintiff and defendants. NO address anywhere on the clerk side. "
              "Address comes from the Property Appraiser's free bulk file int_parcels_csv "
              "(owner 'LAST, FIRST' + site address + UseCode), downloaded at most ONCE per "
              "day per the appraiser's llms.txt and cached under _state/collier. The "
              "appraiser's Property Search is deliberately NOT scripted: its robots.txt and "
              "llms.txt cap automated use at one parcel per 10 seconds and send automated "
              "clients to the bulk files. A case whose defendants match no improved parcel, "
              "or match more than one, is filtered with the reason, never guessed.",
    ),
    SourceSpec(
        key="lake_clerk",
        name="Lake County Clerk foreclosure sales (Foreclosure Sales Calendar) + DOR tax roll owners",
        state=STATE,
        common_url="https://www.lakecountyclerkfl.gov/departments/courts-management/civil/real-property-mortgage-foreclosure/foreclosure-sales-calendar/",
        transport="http",
        # Like Collier, the address is INFERRED (defendants -> owner roll), not published.
        trust=70,
        expected_min_rows=0,
        expected_max_rows=500,
        may_be_empty=True,
        notes="Verified 2026-12-04. The clerk's page embeds foreclosurecalendar.lakecountyclerkfl.gov: "
              "90 rows, 86 cases, 10 cancelled, 'Tue, 12/8' with no year (year = the one whose weekday "
              "matches). Parties come from the clerk's ShowCase court records (anonymous user "
              "'public', lower case), case/search?CaseNumber= then case/{sid}/parties. No address "
              "anywhere on the clerk side. The Property Appraiser's site is behind a Cloudflare "
              "challenge (403 even for robots.txt) and is NOT worked around; owners and site "
              "addresses come from the Florida DOR NAL tax roll for Lake (county 45, ~216k parcels), "
              "downloaded at most once per 30 days. Sales already handled by hand on 2026-12-04 are "
              "seeded in _state/lake_clerk/covered_cases.json and not shipped again; a postponed "
              "date ships as new. Ambiguous or unmatched cases are filtered with the reason.",
    ),
    SourceSpec(
        key="okaloosa",
        name="Okaloosa County Clerk foreclosures (Bid4Assets)",
        state=STATE,
        common_url="https://www.bid4assets.com/OkaloosaFL/calendar",
        transport="http",
        trust=80,
        expected_min_rows=0,
        expected_max_rows=500,
        may_be_empty=True,
        notes="Same Bid4Assets platform as Citrus (POST /sheriffsales/landingpagesearch returns the "
              "whole list as JSON with its own count). Verified 2026-11-29: 21 auctions, 17 Preview + "
              "4 Stayed. Unlike Citrus the grid Address is unreliable (a party-name title, a street "
              "with boilerplate glued on, or a street with no city), so every live auction's own "
              "page is read and its Location block cleaned. No parcel number is published. Some "
              "auctions publish NO address at all (a 'LENDER vs. BORROWER' title and a legal "
              "description); those are filtered as 'no address published', not guessed.",
    ),
    SourceSpec(
        key="sumter",
        name="Sumter County Clerk foreclosure sales",
        state=STATE,
        common_url="https://www.sumterclerk.com/courts/foreclosures/foreclosure-sales/",
        transport="http",
        trust=85,
        expected_min_rows=0,
        expected_max_rows=500,
        may_be_empty=True,
        notes="One static page of cards (Status, Sale Date, Case Number, Judgement Amount, Parties, "
              "Address). Verified 2026-11-29: 41 cards from 07/2026 forward, 34 scheduled and 7 "
              "cancelled; 38 carry an address, 3 do not. Addresses are 'STREET, CITY, FL ZIP' except "
              "two with no commas ('1258 NILES COURT THE VILLAGES FL  32162'), split on a known "
              "Sumter city. Sales are at the courthouse, 10:00am. robots.txt allows '*' (content "
              "signal search=yes, ai-train=no) and names specific AI crawlers, which this client is "
              "not; it reads one public page per run.",
    ),
    SourceSpec(
        key="sumter_tax_deeds",
        name="Sumter County Clerk tax deed sales",
        state=STATE,
        common_url="https://www.sumterclerk.com/public-records/tax-deeds/tax-deed-sales/",
        transport="http",
        trust=85,
        expected_min_rows=0,
        expected_max_rows=500,
        may_be_empty=True,
        notes="A Vue shell: the sales are a JSON array in the :taxdeeds attribute of a "
              "<tax-deed-sales> component (cert, file, parcel, owner, opening_bid, cert_holder, "
              "status, iso_sale_date, link, notes). Verified 2026-11-29: 10 sales, all scheduled "
              "2027-01-07. NO street address is published, only parcel + owner, so each is "
              "emitted street-less with its parcel and resolved through SiftMap (land is dropped). "
              "A missing component is a shape error, not an empty month (a plain read of the "
              "cards first mistook this page for empty).",
    ),
]
