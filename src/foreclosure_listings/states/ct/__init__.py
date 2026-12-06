"""Connecticut source pack.

Connecticut forecloses judicially: a Superior Court orders a "foreclosure by
sale" and a court-appointed committee (an attorney) conducts the auction,
normally on the property, advertised in a local newspaper. There is no firm
list for most of it, so the main source reads those newspaper notices from
connecticutpublicnotices.com.

TOWNS ARE REPORTED AS COUNTIES (operator instruction, 2026-12-06)
-----------------------------------------------------------------
Connecticut's counties have had no governmental function since 1960 and
nobody uses them: courts, assessors, tax collectors and newspapers all work
by town. So for this state ``Listing.county`` holds the property's TOWN, as
published and in title case, and ``notes.build_note`` renders it with the
word "County" exactly as it does everywhere else:

    Waterford County, CT Foreclosure Sale 12-19-2026, Auction URL ...

That "Waterford County" is a town is deliberate and is not a bug. Two
consequences:

* ``SIFTMAP_ADDRESS`` is True (2026-12-06, Fardeen) so ZIPs and postal cities come from SiftMap. The stage
  normally requires SiftMap's county to equal the listing's, which a town never does, so every CT listing
  carries ``raw["county_is_town"]`` and the stage then matches on ZIP or city agreement only (the
  published village, e.g. Niantic, is tried as an alias city for its town, East Lyme).
* The county cross-check against Smarty and any county-keyed SiftMap/APN step
  would compare a town to a county; none of them runs for CT.

Sources
-------
ct_public_notices  live   connecticutpublicnotices.com (Blazor app, browser): court foreclosure
                          sales and municipal tax sales, 21 day lookback
brock_scott        live   Brock & Scott; publishes 0 CT rows as of 2026-12-06,
                          so the page is read and an empty list is accepted
ct_tax_sales       live   cttaxsales.com/upcoming-tax-sales/ (plain WordPress
                          page; municipal tax sale auctions)
ct_judicial        OFF    sso.eservices.jud.ct.gov, robots.txt disallows all

Row-count floors are provisional (first look 2026-12-06).
"""

from foreclosure_listings.models import SourceSpec

STATE = "CT"

# Listing.county is a town here; listings carry raw["county_is_town"] so the matcher skips county equality.
SIFTMAP_ADDRESS = True

SOURCES = [
    SourceSpec(
        key="ct_public_notices",
        name="Connecticut Public Notices (newspaper foreclosure and sheriff sale notices)",
        state=STATE,
        common_url="https://connecticutpublicnotices.com/",
        transport="playwright",
        # Free text typed by an attorney's office, so the least structured source; but it is the
        # only one that carries court foreclosure sales, so nothing outranks it for those.
        trust=55,
        expected_min_rows=5,
        expected_max_rows=2000,
        supports_server_date_filter=True,
        notes="Blazor Server app (Fluent web components): needs a real browser. The SignalR "
              "circuit connects only some of the time (the load balancer has no sticky "
              "sessions), so fetch retries with a fresh browser until the search form "
              "answers. The search first paints ALL notices, then ~1s later the keyword "
              "filter replaces them, so the count must be stable before reading. No "
              "robots.txt rule and no scraping prohibition in the privacy policy; search "
              "needs no login. Verified 2026-12-06.",
    ),
    SourceSpec(
        key="brock_scott",
        name="Brock & Scott, PLLC",
        state=STATE,
        common_url="https://www.brockandscott.com/foreclosure-sales/?_sft_foreclosure_state=ct",
        transport="http",
        trust=78,
        expected_min_rows=0,
        expected_max_rows=2000,
        may_be_empty=True,
        notes="Same site as AL/TN/MA (firms/brock_scott.py). The page declares "
              "'Showing 0 of 0 foreclosure sales in CT' (verified 2026-12-06): the firm "
              "publishes no Connecticut sales today. The declared count is what makes an "
              "empty list believable, and a page with no table and no declared count "
              "still fails.",
    ),
    SourceSpec(
        key="ct_tax_sales",
        name="Connecticut Tax Sales (municipal tax sale auctions)",
        state=STATE,
        common_url="https://cttaxsales.com/upcoming-tax-sales/",
        transport="http",
        trust=80,
        expected_min_rows=1,
        expected_max_rows=2000,
        may_be_empty=True,
        notes="One static WordPress page: a block per municipality with the auction date, "
              "location and one linked address per property (the link is that property's "
              "notice PDF). robots.txt allows the page (Disallow: /*? only) and asks for "
              "a 3 second crawl delay, which the HTTP transport's pacing honors.",
    ),
    SourceSpec(
        key="ct_judicial",
        name="CT Judicial Branch pending foreclosure sales by town",
        state=STATE,
        common_url="https://sso.eservices.jud.ct.gov/foreclosures/Public/PendPostbyTownList.aspx",
        transport="http",
        enabled=False,
        blocked_reason="robots.txt on sso.eservices.jud.ct.gov is 'User-agent: *  Disallow: /', "
                       "which forbids automated access. Not scraped. The same sales appear in "
                       "the newspaper notices read by ct_public_notices.",
        notes="Registered so it shows in every run summary. python requests is also "
              "connection-reset by that host (TLS), which is moot while it is disabled.",
    ),
]
