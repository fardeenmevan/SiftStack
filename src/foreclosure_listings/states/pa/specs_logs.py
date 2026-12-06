"""LOGS Legal Group LLP -- Pennsylvania (Power BI report, see firms/logs_legal_pa.py)."""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

SPECS = [
    SourceSpec(
        key="logs_legal", name="LOGS Legal Group LLP", state=STATE,
        common_url="https://www.logs.com/pa-sales-report.html", transport="http", trust=85,
        expected_min_rows=20, expected_max_rows=3000,
        notes="Embedded public Power BI report (entity 'web Upcoming Sales Report PA'), 63 rows in 21 "
              "counties on 2026-12-06. logs.com is behind a Cloudflare challenge, so the embed key is "
              "cached by `run.py --state PA --sources logs_legal --refresh-powerbi` (headed browser) and "
              "a blocked page falls back to it. No case number is published. ON HOLD rows are filtered.",
    ),
]
