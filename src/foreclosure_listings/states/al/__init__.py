"""Alabama source pack: eight foreclosure sale publishers.

Every source is registered here from day one, including the ones not yet
built. A source that is off carries the reason why, and the runner prints it
in every summary -- so "we still owe ServiceLink" is impossible to forget, and
nobody has to remember that the list of eight was ever a list of two.

Row-count floors are **provisional**. Each is set well under a single
observation taken 2026-09-22 and exists only to catch a collapse; the runner
additionally compares against the trailing median of recent runs, which is
what catches slow decay. Tighten these after three clean runs and update the
note with the date.
"""

from foreclosure_listings.models import SourceSpec

STATE = "AL"

SOURCES = [
    SourceSpec(
        key="halliday_watkins",
        name="Halliday, Watkins & Mann",
        state=STATE,
        common_url="https://www.halliday-watkins.com/live/AL/bids.htm",
        transport="http",
        # Publishes street and city only -- no state, no ZIP -- so it loses
        # every merge tiebreak against a source carrying a full address.
        trust=40,
        expected_min_rows=15,
        expected_max_rows=400,
        notes="Static HTML, no pagination. 54 rows observed 2026-09-22. "
              "Header declares 8 columns; data rows emit 7 (Sale Status omitted).",
    ),
    SourceSpec(
        key="brock_scott",
        name="Brock & Scott, PLLC",
        state=STATE,
        common_url="https://www.brockandscott.com/foreclosure-sales/?_sft_foreclosure_state=al",
        transport="http",
        trust=78,
        expected_min_rows=10,
        expected_max_rows=2000,
        supports_server_date_filter=True,
        notes="WordPress + Search & Filter Pro, 20 rows/page via /page/N/. "
              "34 AL rows unfiltered, 21 with a 2026-10-15 floor, verified "
              "2026-09-22. Declares its own total ('Showing 20 of 34'), which "
              "the pagination loop asserts against.",
    ),
    SourceSpec(
        key="tiffany_bosco",
        name="Tiffany & Bosco, P.A.",
        state=STATE,
        common_url="https://fs.tblaw.com/Sales/PendingSalesAl.aspx",
        transport="http",
        trust=80,
        expected_min_rows=60,
        expected_max_rows=3000,
        supports_server_date_filter=True,
        notes="ASP.NET WebForms; ViewState POST with ddlNumRows=300, then the "
              "ListView pager for the rest. 322 rows over the site's own "
              "9/22-1/22 range, verified 2026-09-22 -- which is why pagination "
              "is not optional here. Results are a ListView, not a table: no "
              "header row, so the shape contract is the element-name set.",
    ),
    SourceSpec(
        key="foreclosure_hotline",
        name="Foreclosure Hotline",
        state=STATE,
        common_url="https://www.foreclosurehotline.net/Foreclosure.aspx",
        transport="http",
        trust=75,
        expected_min_rows=40,
        expected_max_rows=3000,
        notes="ASP.NET; a plain GET returns nothing, the State then County "
              "dropdowns must be posted back. 130 rows verified 2026-09-22. "
              "THE DATA IS COLUMN-MAJOR: six <td> cells each holding a whole "
              "column, records matched by vertical position, so the adapter "
              "asserts every column has an identical line count before it will "
              "parse. Opening Bid is often an Auction.com link, not a number. "
              "The State dropdown also offers GA, IL, MS and TX, so this "
              "adapter is reusable for those states almost verbatim.",
    ),
    SourceSpec(
        key="aldridge_pite",
        name="Aldridge Pite, LLP",
        state=STATE,
        common_url="https://aldridgepite.com/sale-day-listings-selection/foreclosure-listings-alabama/",
        transport="playwright",
        # Publishes a complete address: street, city, state, ZIP and county.
        trust=82,
        expected_min_rows=30,
        expected_max_rows=3000,
        notes="Needs a browser for two independent reasons: Sucuri CloudProxy "
              "answers a plain fetch with a 307 JS challenge, and the table is "
              "built client-side by Posts Table Pro. 107 rows verified "
              "2026-09-22. DataTables paints 25 at a time, so its API is driven "
              "to draw all rows and its recordsTotal is asserted against. The "
              "date column is labelled DATE LISTED but holds the SALE date.",
    ),
    SourceSpec(
        key="logs_legal",
        name="LOGS Legal Group LLP",
        state=STATE,
        common_url="https://www.logs.com/al-sales-report.html",
        transport="http",
        trust=70,
        expected_min_rows=40,
        expected_max_rows=3000,
        notes="The HTML page carries zero rows; the data is in an embedded "
              "public Power BI report, queried over REST with the resourceKey "
              "from the iframe's r= parameter. 151 rows verified 2026-09-22 -- "
              "the site's own visual shows only 13 because it filters to a "
              "rolling 10-day window. SALES_DATE holds the ORIGINAL date and a "
              "postponement appears only in SALE_DATE's prose, so the effective "
              "date is parsed from the text. No usable case number: "
              "CASE_COURT_NUMB is null on every row observed.",
    ),
    SourceSpec(
        key="servicelink",
        name="ServiceLink Auction",
        state=STATE,
        common_url="https://www.servicelinkauction.com/foreclosures/alabama",
        transport="http",
        # Complete addresses on every row (street, city, state, ZIP, county)
        # plus a real per-listing URL, so it outranks most of the pack.
        trust=85,
        expected_min_rows=25,
        expected_max_rows=100,
        supports_server_date_filter=True,
        notes="Plain JSON API at /api/listingsvc/v1/listings -- no auth, no "
              "cookies, no headers needed. 92 rows verified 2026-09-22. THE "
              "ONLY AGGREGATOR: its records name the foreclosing firm and cover "
              "14 of them, so this is what exercises the cross-source merge. "
              "limit caps at exactly 100 (101 is a 400) and NO pagination "
              "parameter works -- pageNum/pageSize/offset/skip/from/start/page "
              "all return the identical first page -- so a count over the cap is "
              "partitioned into date windows. AuctionStartDate and "
              "AuctionEndDate are ignored unless BOTH are sent.",
    ),
    SourceSpec(
        key="al_public_notices",
        name="Alabama Public Notices",
        state=STATE,
        common_url="https://www.alabamapublicnotices.com/",
        transport="playwright",
        # Free-text notices with LLM-extracted fields: the least structured
        # source, so it never wins a merge against a firm's own table.
        trust=30,
        expected_min_rows=0,
        expected_max_rows=5000,
        enabled=False,
        blocked_reason=("the site's Terms of Use prohibit automated collection, "
                        "and a challenge enforces it on every notice; needs a "
                        "Smart Search account or an Alabama Press Association feed"),
        notes="Investigated 2026-09-22. SEARCH is open and needs no credential: "
              "a ViewState POST with a built-in 'Foreclosures' search, or the "
              "EXACT phrase 'notice of mortgage foreclosure sale', which returns "
              "54 pages (~1,080 notices) for one month. Results are paged at "
              "20-50 and each row links to Details.aspx?SID=<session>&ID=<id>. "
              "BUT the detail page -- the only place the property address "
              "appears, since the grid snippet is truncated to the mortgagor and "
              "lender -- states 'I may not engage in any unauthorized screen "
              "scraping, database scraping, or spidering ... You must complete "
              "the challenge in order to continue', and carries reCAPTCHA and "
              "Turnstile markers. That is an explicit prohibition plus a control "
              "enforcing it, which none of the other seven sources have. The "
              "legitimate route is a Smart Search account, which is exactly how "
              "src/scraper.py reaches the same vendor's Tennessee site "
              "(TN_USERNAME / TN_PASSWORD).",
    ),
]
