"""New York source pack: one source, the Column public-notice network.

New York has no statewide foreclosure-sale listing from a firm or a court.
Foreclosure sales are judicial and announced by referee's notice of sale, and
the notices are published in local newspapers, which post them on Column's
network at https://newyork.column.us/. So this pack reads the notices
themselves and extracts the property and the sale date from the text.

Only notices that state BOTH a property address and a sale date are kept. A
notice that gives only a case number or a tax-map parcel is filtered with that
reason; it is never guessed at.

Row-count floors are provisional (first look 2026-12-02: about 840 foreclosure
sale notices over 20 days, collapsing to roughly 330 distinct cases once each
weekly republication is folded into its case). Tighten after three clean runs.
"""

from foreclosure_listings.models import SourceSpec

STATE = "NY"

# The notices publish no parcel in SiftMap's shape, so listings are matched by address instead
# (siftmap_address.py): postal city, ZIP, unit, APN and SiftMap's own street come from there.
SIFTMAP_ADDRESS = True

SOURCES = [
    SourceSpec(
        key="column_ny",
        name="Column public notices (New York newspapers)",
        state=STATE,
        common_url="https://newyork.column.us/",
        transport="http",
        # Free text typed by a newspaper or an attorney, so addresses are the
        # least structured of any source; any firm table would outrank it.
        trust=55,
        expected_min_rows=60,
        expected_max_rows=5000,
        supports_server_date_filter=True,
        notes="newyork.column.us is a Next.js app over a public JSON API: POST "
              "https://api.column.us/v1/column/default/search/public-notices with "
              "{search, allFilters:[{publishedtimestamp:{from,to}},{state:[...]}], "
              "sort, pageSize:20, current}. No login, no cookie, no captcha. Each "
              "result carries the FULL notice text (PDF notices included, already "
              "text-extracted), county, publication timestamp and a pdfurl. The "
              "queries 'foreclosure', 'notice of sale' and 'referee' together cover "
              "every sale notice found in a keyword sweep of 1,813 notices; the "
              "noticetype field is useless as a filter because most foreclosure "
              "sales are filed as 'Legal Notice'. A notice is republished weekly, "
              "each time as a separate record, so publications are grouped by case "
              "(county + index number) which also yields the publication history "
              "and any change of sale date. Text is regex-parsed; what regex cannot "
              "read goes to the Claude review queue (review.py).",
    ),
]
