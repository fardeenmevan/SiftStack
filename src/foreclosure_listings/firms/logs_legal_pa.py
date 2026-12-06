"""LOGS Legal Group LLP -- the Pennsylvania report, a fourth column set.

Measured 2026-12-06 against the live PA report (entity ``web Upcoming Sales Report PA``,
63 rows, 21 counties). Every column name below was probed one at a time, because one bad
column fails the whole query with CouldNotResolveSemanticQueryDefinition:

- ``SALE_DATE`` is the typed CURRENT sale date (an epoch value, not prose), so there is no
  postponement text to parse.
- There is NO case number, plaintiff, ``SALES_DATE``, ``BID_AMNT``, ``SALE_TIME`` or
  ``CASE_TYPE_NAME`` in this dataset; the bid is ``BID_AMOUNT`` (null on 62 of 63 rows) and
  the time ``MOST_RECENT_SALE_TIME``.
- ``MOST_RECENT_SALE_RESULTS`` describes the PREVIOUS attempt ("Sale Invalid", "Postponed"),
  not the date on the row, so it is kept as a warning and never filters a sale.
- ``STATUS_NAME`` is ACTIVE / DELAYED (postponed to the date shown, still live) / ON HOLD.
  ON HOLD rows also carry ``Foreclosure Status`` = "On Hold": the sale is not going ahead on
  that date, so they are filtered with that reason rather than marketed.
- Addresses spell the state out ("1069 Osage Drive, Pittsburgh, Pennsylvania 15235").
"""

from foreclosure_listings import powerbi
from foreclosure_listings.firms.logs_legal import LogsLegal

PENNSYLVANIA_COLUMNS = [
    "COUNTY_NAME", "SALE_DATE", "FULL_ADDRESS", "BID_AMOUNT", "MOST_RECENT_SALE_TIME",
    "MOST_RECENT_SALE_RESULTS", "Foreclosure Status", "STATUS_NAME",
]


class LogsLegalUpcomingPA(LogsLegal):
    columns = PENNSYLVANIA_COLUMNS
    dead_statuses = frozenset({"ON HOLD", "ON TERMINAL HOLD", "CANCELLED", "CANCELED"})

    def _read(self, row: dict) -> dict:
        status = row.get("STATUS_NAME") or ""
        if not status and (row.get("Foreclosure Status") or "").strip().lower() == "on hold":
            status = "ON HOLD"
        return {
            "typed": powerbi.epoch_ms_to_date(row.get("SALE_DATE")),
            "sale_text": "",
            "address": row.get("FULL_ADDRESS") or "",
            "results": "",           # the previous attempt's outcome: see the module docstring
            "status": status,
            "county": row.get("COUNTY_NAME") or "",
            "case": "",
            "bid": str(row.get("BID_AMOUNT") or ""),
            "time": row.get("MOST_RECENT_SALE_TIME"),
        }
