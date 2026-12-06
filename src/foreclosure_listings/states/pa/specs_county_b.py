"""Pennsylvania county sheriff sites, group B (probed 2026-12-06).

Each county publishes its own list, so each is its own source. Floors are provisional, set
under the first live observation. Counties from the same CSV that are NOT here: Westmoreland
(left out on the user's instruction).
"""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

SPECS = [
    SourceSpec(
        key="chester_sheriff", name="Chester County Sheriff", state=STATE,
        common_url="http://sheriffsales.chesco.org/sheriffsales/SalesSearch.aspx",
        transport="http", trust=80, expected_min_rows=20, expected_max_rows=1000,
        notes="ASP.NET WebForms with one postback per sale date: the form's action is ./Main.aspx "
              "(posting to SalesSearch.aspx is a 500 'Invalid postback'), and the dropdown option "
              "values are '1/21/2027 12:00:00 AM', not the displayed text. Every date on or after the "
              "run date is fetched; each result page declares 'N Properties', asserted against the rows "
              "read (74, 24 and 17 on 2027-01-21, 02-18, 03-18). Address is 'STREET CITY, PA ZIP' with "
              "no comma before the city. FOR SALE ships; Stay/Stayed/Sold are filtered; a 'Continued ... "
              "TO <date>' row is filtered when that date's page is also fetched (it is listed there), "
              "else it ships with the new date.",
    ),
    SourceSpec(
        key="delaware_sheriff", name="Delaware County Sheriff", state=STATE,
        common_url="https://www.delcopa.gov/sheriffs-office/real-estate-department-sheriff-sales",
        transport="http", trust=70, expected_min_rows=30, expected_max_rows=500,
        notes="Two PDFs: 'List of Properties for Current Month' (/sheriff/pdf/list1.pdf) and 'Continued "
              "from Prior Months' (list2.pdf). Those URLs are Drupal media PAGES, not the PDF: the real "
              "file link (/sites/default/files/2026-11/list1_2.pdf) rotates monthly and is read from the "
              "media page each run. Table PDF read by x position (Location column = municipality line "
              "then street line; no ZIP, so the city is the municipality). Sale is the third Friday; the "
              "date is in the title ('Real Estate Sale for December 18, 2026'). Stayed/Sold are filtered; "
              "'CONTINUED TO <date>' ships with that date.",
    ),
    SourceSpec(
        key="fayette_sheriff", name="Fayette County Sheriff", state=STATE,
        common_url="https://www.fayettecountypa.org/789/SHERIFF-SALES", transport="http", trust=70,
        enabled=False,
        blocked_reason="Unreachable from this network on 2026-12-06: the TLS handshake to "
                       "www.fayettecountypa.org (207.38.72.241) times out for every protocol version and "
                       "with or without SNI, plain HTTP on port 80 returns nothing, and a headed browser "
                       "times out too. This is the host's edge refusing the connection, not a client "
                       "setting, and it is not worked around. Fayette is covered by the RealForeclose "
                       "source (fayette_realforeclose).",
        notes="Retry from another network before building.",
    ),
    SourceSpec(
        key="mifflin_sheriff", name="Mifflin County Sheriff", state=STATE,
        common_url="https://www.mifflincountypa.gov/sheriff/sheriff-sale-listings",
        transport="http", trust=75, expected_min_rows=1, expected_max_rows=200, may_be_empty=True,
        notes="The page lists one row per case (name, case number, 'Date: <weekday, Month D, YYYY>' or "
              "'Date: Postponed until ...') each linking a per-case notice PDF that carries the street, "
              "city, ZIP and parcel. The PDF's own sale date can be stale (a 2025 notice still reads "
              "June 24 2026 after a postponement), so the page's date wins. The server sends an incomplete "
              "certificate chain (GoDaddy intermediate omitted); fetched with the intermediate downloaded "
              "from certificates.godaddy.com and pinned by SHA-256, verification left on. A county this "
              "small can list nothing; the listing widget being present proves the page was read.",
    ),
    SourceSpec(
        key="montour_sheriff", name="Montour County Sheriff", state=STATE,
        common_url="https://www.montourcounty.gov/departments/sheriff/sheriff-sales",
        transport="http", trust=65, expected_min_rows=1, expected_max_rows=100, may_be_empty=True,
        notes="One PDF ('Montour County Sheriff Sale Listing', /getmedia/<guid>/Current-Sheriff-Sale-"
              "Listing.pdf, link read from the page). On 2026-12-06 it was last modified 2026-03-31 and "
              "every date in it (March to June 2026) is past, so it ships nothing until the county "
              "updates it; the rows still count as seen and are filtered by date. Street and city only "
              "('295 COLUMBIA HILL RD DANVILLE, PA'), no ZIP.",
    ),
    SourceSpec(
        key="northampton_sheriff", name="Northampton County Sheriff", state=STATE,
        common_url="https://web.northamptoncounty.org/SheriffSale/SheriffSale.html",
        transport="http", trust=75, expected_min_rows=15, expected_max_rows=1000,
        notes="The page is a knockout.js shell over the county's own public JSON API: "
              "api/Dates/GetThisYearDates/<date> lists the sale dates, api/Listings/GetSelListing/<date> "
              "the properties (street, municipality, parcel, disposition, debt). Every date on or after "
              "the run date is fetched. No ZIP is published, the city is the municipality. CURRENT and "
              "CONTINUED FROM ship; STAYED and SOLD are filtered; CONTINUED TO is filtered when the "
              "target date is also fetched (it is listed there). The server sends an incomplete "
              "certificate chain (Entrust intermediate omitted); same pinned-intermediate fix as Mifflin.",
    ),
    SourceSpec(
        key="washington_sheriff", name="Washington County Sheriff", state=STATE,
        common_url="https://www.washingtoncopa.gov/sheriff/sale",
        transport="http", trust=85, expected_min_rows=5, expected_max_rows=300,
        notes="Cloudflare-fronted but served to a plain client; robots.txt allows '*'. A table of months "
              "links 'Handbills' PDFs (cms.washingtoncopa.gov/uploads/...); the newest month is read. One "
              "writ per block with case, sale date, judgment, municipality, ADDRESS (street, city, state, "
              "ZIP), TAX # and attorney. Sales are held online on washington.pa.realforeclose.com. A "
              "'CONTINUED - FEB 5, 2027' (or bare date) after the attorney is the new sale date.",
    ),
    SourceSpec(
        key="wayne_sheriff", name="Wayne County Sheriff", state=STATE,
        common_url="https://www.waynecountypa.gov/508/Sheriff-Sales", transport="http", trust=70,
        enabled=False,
        blocked_reason="Unreachable from this network on 2026-12-06: the TLS handshake to "
                       "www.waynecountypa.gov (207.38.72.214, the same host block as Fayette) times out for "
                       "every protocol version and with or without SNI, port 80 returns nothing, and a "
                       "headed browser times out too. The host's edge refuses the connection; it is not "
                       "worked around.",
        notes="Retry from another network before building.",
    ),
    SourceSpec(
        key="wyoming_sheriff", name="Wyoming County Sheriff", state=STATE,
        common_url="https://wyomingcountypa.gov/sheriff/sales/", transport="http", trust=80,
        expected_min_rows=1, expected_max_rows=200, may_be_empty=True,
        notes="The page's own 'Download Spreadsheet of Current Sales' link is a Google Sheets CSV export "
              "(same sheet as the embedded viewer). The sheet has an 'ACTIVE SALES' block then "
              "'COMPLETED SALES-2026'; only the active block is read. Columns: Sale Date, Time, "
              "Defendant, Parcel_No, Address ('13 KARIN DRIVE TUNKHANNOCK PA 18657'), Municipality, "
              "Acres, Judgement, Attorney, Status. ACTIVE ships; Stayed/Sold/Back to bank are filtered. "
              "Tiny county: an empty active block is honest, the header row proves the sheet was read.",
    ),
]
