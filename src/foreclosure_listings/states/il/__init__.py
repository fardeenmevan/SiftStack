"""Illinois source pack: foreclosure sales from the publishers that allow it.

Illinois is judicial foreclosure, so sales are run by the sheriff or a court-appointed
selling officer and listed by the selling corporations (TJSC, Intercounty), the sheriffs
themselves, and the plaintiff firms.

**Deliberately NOT built, each with the reason in the run summary:**

- publicnoticeillinois.com: its Terms of Use forbid scraping and set damages of $100 per
  notice; the address is behind a challenge. Same platform as Alabama's.
- ROUP (roup.com and the ~25 ``*.roup.com`` county sheriff sites): Terms of Use forbid any
  scraper, bot or automated process.

Row-count floors are provisional, set well under the first observation (2026-12-03).
"""

from foreclosure_listings.models import SourceSpec

STATE = "IL"

# Kane, Adams, Will, DuPage and the Cook/Lake pages publish no ZIP (or no parcel in SiftMap's shape),
# so every addressed listing is matched BY ADDRESS in SiftMap (siftmap_address.py): postal city, ZIP,
# unit and APN come from there. Turned on 2026-12-03 (Fardeen). First uncached pass is slow
# (~3 s per listing); hits are cached for good, misses for a day.
SIFTMAP_ADDRESS = True

SOURCES = [
    SourceSpec(
        key="tjsc", name="The Judicial Sales Corporation", state=STATE,
        common_url="https://www.tjsc.com/Sales/UpcomingSales", transport="http", trust=88,
        expected_min_rows=100, expected_max_rows=5000,
        notes="One static table, 595 rows 2026-12-03, address/city/county/ZIP already split. "
              "Selling officer for Cook and many downstate counties.",
    ),
    SourceSpec(
        key="ijsc", name="Intercounty Judicial Sales Corporation", state=STATE,
        common_url="https://intercountyjudicialsales.com/sales/", transport="http", trust=85,
        expected_min_rows=100, expected_max_rows=5000,
        notes="One footable HTML table, 571 rows 2026-12-03, no pagination. Address is one "
              "string with city, state and ZIP. Status column marks Cancelled / To Plaintiff / "
              "Third Party (already sold), which are filtered with that reason.",
    ),
    SourceSpec(
        key="cook_sheriff", name="Cook County Sheriff", state=STATE,
        common_url="https://foreclosure.ccsheriff.org/", transport="http", trust=80,
        expected_min_rows=5, expected_max_rows=2000,
        notes="Upcoming Real Estate Auctions list. Address is 'STREET CITY ZIP' with no comma "
              "(addr.split_street_city).",
    ),
    SourceSpec(
        key="lake_civilview", name="Lake County Sheriff (Civilview)", state=STATE,
        common_url="https://salesweb.civilview.com/Sales/SalesSearch?countyId=58",
        transport="http", trust=80, expected_min_rows=5, expected_max_rows=2000,
        notes="Civilview sales listing, ~79 rows 2026-12-03; address 'STREET CITY IL ZIP'.",
    ),
    SourceSpec(
        key="will_sheriff", name="Will County Sheriff", state=STATE,
        common_url="https://willcosheriff.org/foreclosures/index.php/upcoming-sales",
        transport="http", trust=80, expected_min_rows=3, expected_max_rows=2000,
        notes="Joomla Fabrik list, paged.",
    ),
    SourceSpec(
        key="dupage_sheriff", name="DuPage County Sheriff", state=STATE,
        common_url="https://www.dupagesheriff.org/foreclosureListings", transport="http",
        trust=80, expected_min_rows=3, expected_max_rows=2000,
        notes="Next.js page. The listings are not in the DOM table but in the escaped JSON "
              "payload of the HTML itself (title + a content blob: Sale Date, Case Number, "
              "Opening Bid, Property Address), so no browser is needed. Address is "
              "'STREET [APT n] CITY ZIP' with no comma.",
    ),
    SourceSpec(
        key="kane_sheriff", name="Kane County Sheriff", state=STATE,
        common_url="https://applications.kanecountyil.gov/foreclosures/foreclosures.pdf",
        transport="http", trust=75, expected_min_rows=3, expected_max_rows=2000,
        notes="One PDF table (Sale Yr, Sales Date, Chancery#, Sheriff's#, Property Address, "
              "Judgment Amt); rows are rebuilt by y position (_pdf.rows). Street and city share "
              "a cell, no ZIP.",
    ),
    SourceSpec(
        key="dekalb_sheriff", name="DeKalb County Sheriff", state=STATE,
        common_url="https://dekalbcountyilsheriff.org/sheriffs-sale/", transport="http",
        trust=75, expected_min_rows=1, expected_max_rows=500, may_be_empty=True,
        notes="The page links a schedule PDF whose filename changes monthly, so the link is "
              "read from the page. Blocks under a 'Month D, YYYY at 1:00 p.m.' heading; "
              "'Cont. to MM/DD/YY' marks a continuance.",
    ),
    SourceSpec(
        key="mchenry_sheriff", name="McHenry County Sheriff", state=STATE,
        common_url="https://www.mchenrysheriff.org/wp-content/uploads/pdf-uploads/ForeclosureList.pdf",
        transport="http", trust=75, expected_min_rows=0, expected_max_rows=500,
        may_be_empty=True,
        notes="PDF list with a stable URL. EMPTY on 2026-12-03 (only the header and a "
              "'Last Updated' line). The adapter proves the header is present, so a quiet "
              "list passes and a layout change fails.",
    ),
    SourceSpec(
        key="adams_sheriff", name="Adams County Sheriff", state=STATE,
        common_url="https://www.adamscountyil.gov/government/departments/sheriff-jail/sheriff-sales/sheriff-sales-listings/",
        transport="http", trust=70, expected_min_rows=0, expected_max_rows=200,
        may_be_empty=True,
        notes="One small table: Sale Date, Case #, Defendant, Address ('422 York St, Quincy, IL', no ZIP).",
    ),
    SourceSpec(
        key="carroll_sheriff", name="Carroll County Sheriff", state=STATE,
        common_url="https://www.carrollcountyil.gov/departments/sheriff/sheriff_sales.php",
        transport="http", trust=65, expected_min_rows=0, expected_max_rows=200,
        may_be_empty=True,
        notes="Table of Date, Case #, 'Address / Plaintiff vs. Defendant', Status. The county "
              "page was last edited in early 2026 (every row is a past date on 2026-12-03), so "
              "this normally ships nothing; it is kept so a refresh is noticed.",
    ),
    SourceSpec(
        key="ogle_sheriff", name="Ogle County Sheriff", state=STATE,
        common_url="https://www.oglecountyil.gov/departments/sheriff/sheriff_sales_2026.php",
        transport="http", trust=70, expected_min_rows=0, expected_max_rows=200,
        may_be_empty=True,
        notes="Table: Date, Number, 'Plaintiff v. Defendant, street, city, IL zip [CONTINUED|CANCELLED]'. "
              "The URL names the year, so it needs updating each January.",
    ),
    SourceSpec(
        key="peoria_sheriff", name="Peoria County Sheriff", state=STATE,
        common_url="https://www.peoriacounty.gov/890/Foreclosure-Sales", transport="http",
        trust=70, expected_min_rows=0, expected_max_rows=200, may_be_empty=True,
        notes="CivicPlus calendar, read from its iCalendar feed (catID=35), which lists every "
              "upcoming sale; the HTML list shows only one month. SUMMARY is "
              "'case; plaintiff VS defendant; street, city, IL zip'.",
    ),
    SourceSpec(
        key="foreclosure_hotline", name="Foreclosure Hotline (Illinois)", state=STATE,
        common_url="https://www.foreclosurehotline.net/Foreclosure.aspx", transport="http",
        trust=70, expected_min_rows=1, expected_max_rows=5000,
        notes="Same site and column-major layout as Alabama; State=IL.",
    ),
    SourceSpec(
        key="logs_legal", name="LOGS Legal Group LLP", state=STATE,
        common_url="https://www.logs.com/il-sales-report.html", transport="http", trust=70,
        expected_min_rows=1, expected_max_rows=3000,
        notes="Same public Power BI design as AL/TN/MA (firms/logs_legal.py). logs.com is "
              "behind Cloudflare, so the report key is read from _state/powerbi_embeds.json; "
              "seeded 2026-12-03 and re-read with `run.py --state IL --sources logs_legal "
              "--refresh-powerbi` (headed browser).",
    ),
    SourceSpec(
        key="vermilion_sheriff", name="Vermilion County Sheriff", state=STATE,
        common_url="https://www.vercounty.org/sheriff/sheriff-sale/", transport="http",
        trust=60, enabled=False,
        blocked_reason="the sale list is a PDF whose columns (case, plaintiff, defendant, "
                       "attorney, address) do not extract in row order, so rows cannot be "
                       "paired without guessing; needs a hand-verified layout rule.",
    ),
    SourceSpec(
        key="whiteside_sheriff", name="Whiteside County Sheriff", state=STATE,
        common_url="https://whitesidecountyil.gov/246/Sheriff-Sales", transport="http",
        trust=60, enabled=False,
        blocked_reason="whitesidecountyil.gov resets every connection from this client "
                       "(2026-12-03, with and without www); not worked around. Retry later "
                       "or supply a screenshot.",
    ),
    SourceSpec(
        key="il_public_notices", name="Public Notice Illinois", state=STATE,
        common_url="https://www.publicnoticeillinois.com/", transport="playwright", trust=30,
        enabled=False,
        blocked_reason="Terms of Use forbid screen scraping ($100 per notice liquidated "
                       "damages) and a challenge guards the detail page; needs a Smart "
                       "Search account or a press association feed.",
    ),
    SourceSpec(
        key="roup", name="ROUP (roup.com and county sheriff subdomains)", state=STATE,
        common_url="https://roup.com/Auctions", transport="playwright", trust=60,
        enabled=False,
        blocked_reason="ROUP's Terms of Use prohibit any scraper, bot, crawler or automated "
                       "process. Covers about 25 county sheriffs (Bond, Champaign, De Witt, "
                       "Grundy, Jefferson, Kendall, Madison, Winnebago, ...).",
    ),
]
