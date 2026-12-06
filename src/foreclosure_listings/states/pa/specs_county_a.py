"""Pennsylvania county sheriff sites, group A (probed 2026-12-06).

Each county publishes its own list, so each is its own source. Pennsylvania sheriffs sell the
mortgage and judgment foreclosures (and, in Allegheny, the tax-lien sales brought by the
county) for the whole month in one list. Floors are provisional, set under the first live
observation.

Counties from the same CSV that are NOT in this group and NOT built here:
``blair`` runs a CountySuite ``Sheriff.SaleListing`` portal (sheriffsale.blairco.org), which
belongs to the CountySuite family module, so it is deliberately not registered here.
"""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

SPECS = [
    SourceSpec(
        key="allegheny_sheriff", name="Allegheny County Sheriff", state=STATE,
        common_url="https://sheriffalleghenycounty.com/sheriffs-sales/", transport="http", trust=80,
        expected_min_rows=50, expected_max_rows=3000,
        notes="One monthly CountySuite print PDF (the page's 'Sale Listings' link), 92 pages and 411 "
              "cards for the 2026-12-07 sale. One card per case, one 'tract' per property; each tract "
              "is a row. About half the cards are 'Sci Fa Sur Tax Lien' sales (the county's tax-lien "
              "foreclosures), the rest mortgage foreclosures; both ship, the type is in raw. Only "
              "'Active' cards ship; Postponed/Stayed/Cancelled are filtered, as are vacant-land tracts. "
              "The PDF lists a single sale day (the first Monday), so the file is replaced monthly.",
    ),
    SourceSpec(
        key="bucks_sheriff", name="Bucks County Sheriff", state=STATE,
        common_url="https://www.buckscounty.gov/1977/Sheriff-Sales-Listings", transport="http", trust=75,
        expected_min_rows=10, expected_max_rows=1000,
        notes="The page links one PDF per upcoming sale month (4 on 2026-12-06: 56, 69, 38 and 17 "
              "entries). Each PDF is a single text run with the line-break spaces missing, so it is "
              "rebuilt from glyph positions (_pdf_lines). Entries carry the street and the postal "
              "community but no ZIP. 'Off' and 'Adjourned to D' are filtered; 'From D Sale' is a "
              "postponed sale that is live on this date.",
    ),
    SourceSpec(
        key="mercer_sheriff", name="Mercer County Sheriff", state=STATE,
        common_url="https://www.mercercountypa.gov/sheriff/divisions/realestate.htm",
        transport="http", trust=75, expected_min_rows=3, expected_max_rows=300,
        notes="One PDF ('Download Current Listing', 24 writs on 2026-11-17) with street, city and ZIP. "
              "The PDF names no sale date; it is the next date in the page's own schedule table on or "
              "after the PDF's 'updated' date (2027-01-11 on 2026-12-06).",
    ),
    SourceSpec(
        key="lackawanna_sheriff", name="Lackawanna County Sheriff", state=STATE,
        common_url="https://www.lackawannacounty.org/government/elected_officials/sheriff/sheriff_sales.php",
        transport="http", trust=70, expected_min_rows=3, expected_max_rows=200,
        notes="One free-text PDF per sale ('Sheriff Sale - Nov. 6, 2026', 16 sales), written by a "
              "different law firm per entry, so the address is found by a ladder of patterns; an entry "
              "none of them reads is rejected, not guessed. The adapter always reads the newest "
              "posted list (even a past one, which proves the layout still parses) plus any future "
              "list. Lists are posted about 3 weeks before each sale (Feb, Mar, Jun, Jul, Oct, Nov).",
    ),
    SourceSpec(
        key="clarion_sheriff", name="Clarion County Sheriff", state=STATE,
        common_url="https://www.co.clarion.pa.us/government/elected_officials/sheriff/sheriff_sale.php",
        transport="http", trust=65, expected_min_rows=5, expected_max_rows=300,
        notes="Each sale is a link on the page whose own text is 'NAME - STREET, CITY, PA ZIP - DATE' "
              "(or POSTPONED / SOLD / CANCELED), pointing at the notice PDF; ~33 links 2026-12-06 of "
              "which ~9 are upcoming. Sold, cancelled, stayed and closed links are filtered. A "
              "POSTPONED link carries the new date and ships on it.",
    ),
    SourceSpec(
        key="cambria_sheriff", name="Cambria County Sheriff", state=STATE,
        common_url="https://www.cambriacountypa.gov/sheriff-office/", transport="http", trust=60,
        enabled=False,
        blocked_reason="The monthly 'Sheriff Sale Listings' PDF is a scanned image with no text layer "
                       "(verified 2026-12-06: pdfminer finds zero characters), so the addresses can "
                       "only be read by OCR, which is not reliable enough to ship an address",
        notes="Files list from the page's public wp-file-download AJAX (category 74); "
              "'Sheriff Sale December 11, 2026' is the current file. Enable only if the county posts "
              "a text PDF or a table.",
    ),
    SourceSpec(
        key="centre_sheriff", name="Centre County Sheriff", state=STATE,
        common_url="https://centrecountypa.gov/406/Sheriffs-Sale", transport="http", trust=60,
        enabled=False,
        blocked_reason="centrecountypa.gov resets the connection for every client from this network "
                       "(python requests with and without the legacy cipher adapter, curl, and a "
                       "Chromium page load that times out), so the page cannot be read at all; not "
                       "worked around",
        notes="Probed 2026-12-06. Retry from a different network before writing an adapter; robots.txt "
              "could not be fetched either.",
    ),
    SourceSpec(
        key="lawrence_sheriff", name="Lawrence County Sheriff (ArcGIS dashboard)", state=STATE,
        common_url="https://lawcopa.maps.arcgis.com/apps/dashboards/57921592f48a4fb1b42fae043d692e4d",
        transport="http", trust=60, enabled=False,
        blocked_reason="The dashboard's public layer (gis.leoc.net LAWRENCEGIS/SheriffSale MapServer/0, "
                       "47 points) has not been edited since 2025-10-02 and its newest sale date is "
                       "2025-11-12, so it is stale; Lawrence now sells on lawrence.pa.realforeclose.com, "
                       "which the RealForeclose family covers",
        notes="Fields: NAME, ADDRESS ('2410 S. Jefferson Street, New Castle, 16102'), PARCEL_, CASE_, "
              "DEBT, ORIGINALSALEDATE (the sheriff sale date; SALE_DATE is the parcel's last "
              "assessor sale). Query https://gis.leoc.net:6443/arcgis/rest/services/LAWRENCEGIS/"
              "SheriffSale/MapServer/0/query is public and needs no token.",
    ),
]
