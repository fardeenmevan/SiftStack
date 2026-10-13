"""Massachusetts source pack: three foreclosure sale publishers.

All three (ServiceLink, Brock & Scott, LOGS Legal) are firms Alabama and
Tennessee already pull from; their logic lives once in
``foreclosure_listings.firms`` and is bound to Massachusetts here.

Massachusetts forecloses by power of sale, so the sale is a public auction
usually held "at the premises" rather than at a courthouse door, and the
publishing firms are the only place the schedule is collected.

Row-count floors are **provisional**, set well under the first observation
(2026-10-13) to catch a collapse only. Tighten after three clean runs.
"""

from foreclosure_listings.models import SourceSpec

STATE = "MA"

SOURCES = [
    SourceSpec(
        key="servicelink",
        name="ServiceLink Auction",
        state=STATE,
        common_url="https://www.servicelinkauction.com/foreclosures/massachusetts",
        transport="http",
        trust=85,
        expected_min_rows=5,
        expected_max_rows=1000,
        supports_server_date_filter=True,
        notes="Same JSON API as Alabama (firms/servicelink.py). 21 rows "
              "verified 2026-10-13, one call, under the 100-row cap. Mostly "
              "Harmon Law Offices sales.",
    ),
    SourceSpec(
        key="brock_scott",
        name="Brock & Scott, PLLC",
        state=STATE,
        common_url="https://www.brockandscott.com/foreclosure-sales/?_sft_foreclosure_state=ma",
        transport="http",
        trust=78,
        expected_min_rows=1,
        expected_max_rows=2000,
        supports_server_date_filter=True,
        notes="Same site as Alabama (firms/brock_scott.py).",
    ),
    SourceSpec(
        key="logs_legal",
        name="LOGS Legal Group LLP",
        state=STATE,
        common_url="https://www.logs.com/ma-sales-report.html",
        transport="http",
        trust=70,
        expected_min_rows=1,
        expected_max_rows=3000,
        notes="Same public Power BI design as Alabama (firms/logs_legal.py), its "
              "own report and entity 'web Upcoming Sales Report MA'.",
    ),
]
