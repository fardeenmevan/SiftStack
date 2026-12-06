"""Pennsylvania county sheriffs that publish their sale list on CountySuite.

One firm class (``firms.countysuite``), one row per county in ``COUNTYSUITE`` below and a
ten-line wrapper in ``sources/<county>_sheriff.py``. Verified live 2026-12-06. Each county
costs one index request plus 3 to 6 sale-date lists (see the firm's docstring); the whole
family is about 60 requests, spread over 13 different hosts.

Measured rows are the lists on or after the lead window (today + 7 days), so a sale listed
for the coming days is not in the count:

============  =====  ===========================  ==============================
county        rows   skin                         notes
============  =====  ===========================  ==============================
Butler           47  ts                           parcel (UPI#) on every row
York            275  ts                           biggest list; 100 or so postponed carry-overs
Cumberland       77  ts                           parcel usually absent
Dauphin         130  ts                           extra municipality line in the address
Luzerne         109  ts                           parcel (UPI#) on every row
Erie             59  webforms                     "UPI#" slot holds a sale code, not a parcel
Berks           153  webforms                     14-digit UPI#, judgment blank
Greene           11  ts                           parcel (OPA/BRT#)
Perry            12  ts                           quarterly sale
Susquehanna      13  ts                           biweekly sales, few rows each
Venango           7  ts                           http only
============  =====  ===========================  ==============================

**Not enabled, and why:**

* ``crawford_sheriff``: its host's robots.txt is ``User-agent: *`` / ``Disallow: /`` (a
  block on all crawlers). The page itself serves fine to an ordinary browser, but the site
  has said it does not want automated reads, so it is not read.
* ``huntingdon_sheriff`` and ``snyder_sheriff``: the applications are down (Huntingdon:
  HTTP 503 from the app, 404 from the rest of the host; Snyder: HTTP 500 "Runtime Error"),
  repeatedly on 2026-12-06. Both are expected to be the same ``ts`` skin
  (Huntingdon's URL is ``/SaleListing``), but the structure is unverified, so they are off
  until a page can be read. Enable by flipping ``enabled`` once ``--dry-run`` shows rows.

Row floors are provisional (about a quarter of the first observation; ``may_be_empty``
where a sheriff can honestly have nothing listed for months). An empty list still proves
the page was read: every fetched sale date must return the table or the site's own "No
listings were found" row, otherwise the source fails.
"""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

# key prefix -> binding. ``url`` is the index page (redirects are followed).
COUNTYSUITE = {
    "butler": dict(county="Butler", skin="ts",
                   url="https://civil.co.butler.pa.us/Sheriff.SaleListing/PropertySales"),
    "york": dict(county="York", skin="ts",
                 url="https://attorneyportal.yorkcountypa.gov/Sheriff.SaleListing/PropertySales"),
    "crawford": dict(county="Crawford", skin="ts",
                     url="https://www2.crawfordcountypa.net/Sheriff.SaleListing/PropertySales"),
    "cumberland": dict(county="Cumberland", skin="ts",
                       url="https://sheriff.cumberlandcountypa.gov/Sheriff.SaleListing/PropertySales"),
    "dauphin": dict(county="Dauphin", skin="ts",
                    url="https://sheriffportal.dauphinc.org/SaleListing/PropertySales"),
    "erie": dict(county="Erie", skin="webforms",
                 url="https://public.eriecountypa.gov/sheriffsalelisting/"),
    "greene": dict(county="Greene", skin="ts",
                   url="https://www.greenecountypa.gov/SaleListing/PropertySales"),
    "luzerne": dict(county="Luzerne", skin="ts",
                    url="https://sheriffsale.luzernecounty.org/Sheriff.Salelisting/PropertySales"),
    "perry": dict(county="Perry", skin="ts",
                  url="https://portal.perry.pa.countysuite-azuregov.us/sheriff.salelisting/PropertySales"),
    "susquehanna": dict(county="Susquehanna", skin="ts",
                        url="https://sheriff.susqco.com/sheriff.salelisting/PropertySales"),
    "venango": dict(county="Venango", skin="ts",
                    url="http://sheriff.co.venango.pa.us/Sheriff.SaleListing/PropertySales"),
    "huntingdon": dict(county="Huntingdon", skin="ts",
                       url="http://salelisting.huntingdoncounty.net/salelisting"),
    "snyder": dict(county="Snyder", skin="ts",
                   url="https://sheriff.snydercounty.org/sheriff.salelisting/PropertySales"),
    "blair": dict(county="Blair", skin="ts",
                  url="https://sheriffsale.blairco.org/Sheriff.SaleListing/PropertySales"),
    "berks": dict(county="Berks", skin="webforms",
                  url="https://sheriffsale.countyofberks.com/"),
}


def _spec(prefix, lo, hi, note, *, may_be_empty=False, enabled=True, blocked_reason=""):
    cfg = COUNTYSUITE[prefix]
    return SourceSpec(
        key=f"{prefix}_sheriff", name=f"{cfg['county']} County Sheriff (CountySuite)", state=STATE,
        common_url=cfg["url"], transport="http", trust=85,
        expected_min_rows=lo, expected_max_rows=hi, may_be_empty=may_be_empty,
        enabled=enabled, blocked_reason=blocked_reason,
        notes=f"CountySuite '{cfg['skin']}' skin (firms/countysuite.py). {note}",
    )


SPECS = [
    _spec("butler", 10, 600, "47 rows over 2 lists 2026-12-06; sales every two months."),
    _spec("york", 40, 2000, "about 275 rows over 3 lists; Postponed rows repeat on the new date's list."),
    _spec("cumberland", 15, 1000, "77 rows over 3 lists; monthly sales."),
    _spec("dauphin", 20, 1500, "130 rows over 4 lists; address has an extra municipality line."),
    _spec("luzerne", 20, 1500, "109 rows on the next list; sales every two months."),
    _spec("erie", 10, 800, "59 rows over 2 lists. The UPI# slot carries a sale-order code, not a parcel."),
    _spec("berks", 25, 1500, "153 rows over 4 lists. UPI# is a 14-digit parcel; Judgment is blank."),
    _spec("blair", 5, 800, "Found via the blaircountypa.gov sheriff page, which links to it; no robots.txt (404)."),
    _spec("greene", 1, 200, "11 rows over 3 lists.", may_be_empty=True),
    _spec("perry", 1, 200, "12 rows; one sale a quarter.", may_be_empty=True),
    _spec("susquehanna", 1, 200, "13 rows over 4 biweekly lists.", may_be_empty=True),
    _spec("venango", 1, 200, "7 rows over 2 lists; plain http.", may_be_empty=True),
    _spec("crawford", 1, 200, "21 + 6 rows when read by hand.", may_be_empty=True, enabled=False,
          blocked_reason="www2.crawfordcountypa.net/robots.txt is 'User-agent: *' + 'Disallow: /' "
                         "(all crawlers blocked); not read."),
    _spec("huntingdon", 1, 200, "Structure unverified (app down).", may_be_empty=True, enabled=False,
          blocked_reason="the application is down: HTTP 503 on /salelisting, 404 elsewhere on the host "
                         "(2026-12-06, repeated); structure unverified."),
    _spec("snyder", 1, 200, "Structure unverified (app down).", may_be_empty=True, enabled=False,
          blocked_reason="the application is down: HTTP 500 'Runtime Error' on every path "
                         "(2026-12-06, repeated); structure unverified."),
]
