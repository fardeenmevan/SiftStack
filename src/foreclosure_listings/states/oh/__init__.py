"""Ohio source pack: 87 counties on one platform, plus Stark on its own.

Ohio's sheriffs run their online sales on RealAuction's "Realauction-ohio" product at
``<county>.sheriffsaleauction.ohio.gov``. It is the same engine Florida's clerks use
(``firms.realauction``) with a different skin: the calendar label is wrapped in ``<b>``,
item rows use ``<th>`` for the label, there is no "Auction Type" row (it only sells
foreclosures), the city line has no state, and Cuyahoga writes ZIP+4 without a dash.
Each of those is handled in the shared firm, backward-compatibly with Florida.

Hosts come from ``OH_SheriffSaleAuction_Counties_2026-12-02.csv`` (Fardeen, 2026-12-02).
Stark (``sheriffsales.starkcountyohio.gov``) runs its own ASP.NET site and has its own source.

**Logan is on RealAuction too.** The CSV lists Logan's county web page
(``logancountyohio.gov/sheriff-sales.html``), but that page is only a landing page: its
"Current Sheriff Sales" PDF lists every sale as "online - logan.sheriffsaleauction.ohio.gov"
(verified 2026-12-02: the PDF's 5 sales for 12/16/2026 are the 5 on the auction site), so
Logan is read from its auction host like the other 86.

**The sites reject a short User-Agent.** ``Mozilla/5.0`` alone returns 403 from the load
balancer; the transport's full browser UA is answered normally.

**Parcel numbers are not in SiftMap's shape.** Summit's auction page says ``6823603`` and
SiftMap stores ``68-23603``. The per-county shape lives in ``apn_formats.py``.

Row-count floors are uncalibrated (0), as for every new pack; the runner compares against
the trailing median once a few runs exist.
"""

from foreclosure_listings.models import SourceSpec

STATE = "OH"

# key -> how to reach the county's sale site.
REALAUCTION = {
    "adams": {"county": "Adams", "host": "adams.sheriffsaleauction.ohio.gov"},
    "allen": {"county": "Allen", "host": "allen.sheriffsaleauction.ohio.gov"},
    "ashland": {"county": "Ashland", "host": "ashland.sheriffsaleauction.ohio.gov"},
    "ashtabula": {"county": "Ashtabula", "host": "ashtabula.sheriffsaleauction.ohio.gov"},
    "athens": {"county": "Athens", "host": "athens.sheriffsaleauction.ohio.gov"},
    "auglaize": {"county": "Auglaize", "host": "auglaize.sheriffsaleauction.ohio.gov"},
    "belmont": {"county": "Belmont", "host": "belmont.sheriffsaleauction.ohio.gov"},
    "brown": {"county": "Brown", "host": "brown.sheriffsaleauction.ohio.gov"},
    "butler": {"county": "Butler", "host": "butler.sheriffsaleauction.ohio.gov"},
    "carroll": {"county": "Carroll", "host": "carroll.sheriffsaleauction.ohio.gov"},
    "champaign": {"county": "Champaign", "host": "champaign.sheriffsaleauction.ohio.gov"},
    "clark": {"county": "Clark", "host": "clark.sheriffsaleauction.ohio.gov"},
    "clermont": {"county": "Clermont", "host": "clermont.sheriffsaleauction.ohio.gov"},
    "clinton": {"county": "Clinton", "host": "clinton.sheriffsaleauction.ohio.gov"},
    "columbiana": {"county": "Columbiana", "host": "columbiana.sheriffsaleauction.ohio.gov"},
    "coshocton": {"county": "Coshocton", "host": "coshocton.sheriffsaleauction.ohio.gov"},
    "crawford": {"county": "Crawford", "host": "crawford.sheriffsaleauction.ohio.gov"},
    "cuyahoga": {"county": "Cuyahoga", "host": "cuyahoga.sheriffsaleauction.ohio.gov"},
    "darke": {"county": "Darke", "host": "darke.sheriffsaleauction.ohio.gov"},
    "defiance": {"county": "Defiance", "host": "defiance.sheriffsaleauction.ohio.gov"},
    "delaware": {"county": "Delaware", "host": "delaware.sheriffsaleauction.ohio.gov"},
    "erie": {"county": "Erie", "host": "erie.sheriffsaleauction.ohio.gov"},
    "fairfield": {"county": "Fairfield", "host": "fairfield.sheriffsaleauction.ohio.gov"},
    "fayette": {"county": "Fayette", "host": "fayette.sheriffsaleauction.ohio.gov"},
    "franklin": {"county": "Franklin", "host": "franklin.sheriffsaleauction.ohio.gov"},
    "fulton": {"county": "Fulton", "host": "fulton.sheriffsaleauction.ohio.gov"},
    "gallia": {"county": "Gallia", "host": "gallia.sheriffsaleauction.ohio.gov"},
    "geauga": {"county": "Geauga", "host": "geauga.sheriffsaleauction.ohio.gov"},
    "greene": {"county": "Greene", "host": "greene.sheriffsaleauction.ohio.gov"},
    "guernsey": {"county": "Guernsey", "host": "guernsey.sheriffsaleauction.ohio.gov"},
    "hamilton": {"county": "Hamilton", "host": "hamilton.sheriffsaleauction.ohio.gov"},
    "hancock": {"county": "Hancock", "host": "hancock.sheriffsaleauction.ohio.gov"},
    "hardin": {"county": "Hardin", "host": "hardin.sheriffsaleauction.ohio.gov"},
    "harrison": {"county": "Harrison", "host": "harrison.sheriffsaleauction.ohio.gov"},
    "henry": {"county": "Henry", "host": "henry.sheriffsaleauction.ohio.gov"},
    "highland": {"county": "Highland", "host": "highland.sheriffsaleauction.ohio.gov"},
    "hocking": {"county": "Hocking", "host": "hocking.sheriffsaleauction.ohio.gov"},
    "holmes": {"county": "Holmes", "host": "holmes.sheriffsaleauction.ohio.gov"},
    "huron": {"county": "Huron", "host": "huron.sheriffsaleauction.ohio.gov"},
    "jackson": {"county": "Jackson", "host": "jackson.sheriffsaleauction.ohio.gov"},
    "jefferson": {"county": "Jefferson", "host": "jefferson.sheriffsaleauction.ohio.gov"},
    "knox": {"county": "Knox", "host": "knox.sheriffsaleauction.ohio.gov"},
    "lake": {"county": "Lake", "host": "lake.sheriffsaleauction.ohio.gov"},
    "lawrence": {"county": "Lawrence", "host": "lawrence.sheriffsaleauction.ohio.gov"},
    "licking": {"county": "Licking", "host": "licking.sheriffsaleauction.ohio.gov"},
    "logan": {"county": "Logan", "host": "logan.sheriffsaleauction.ohio.gov"},
    "lorain": {"county": "Lorain", "host": "lorain.sheriffsaleauction.ohio.gov"},
    "lucas": {"county": "Lucas", "host": "lucas.sheriffsaleauction.ohio.gov"},
    "madison": {"county": "Madison", "host": "madison.sheriffsaleauction.ohio.gov"},
    "mahoning": {"county": "Mahoning", "host": "mahoning.sheriffsaleauction.ohio.gov"},
    "marion": {"county": "Marion", "host": "marion.sheriffsaleauction.ohio.gov"},
    "medina": {"county": "Medina", "host": "medina.sheriffsaleauction.ohio.gov"},
    "meigs": {"county": "Meigs", "host": "meigs.sheriffsaleauction.ohio.gov"},
    "mercer": {"county": "Mercer", "host": "mercer.sheriffsaleauction.ohio.gov"},
    "miami": {"county": "Miami", "host": "miami.sheriffsaleauction.ohio.gov"},
    "monroe": {"county": "Monroe", "host": "monroe.sheriffsaleauction.ohio.gov"},
    "montgomery": {"county": "Montgomery", "host": "montgomery.sheriffsaleauction.ohio.gov"},
    "morgan": {"county": "Morgan", "host": "morgan.sheriffsaleauction.ohio.gov"},
    "morrow": {"county": "Morrow", "host": "morrow.sheriffsaleauction.ohio.gov"},
    "muskingum": {"county": "Muskingum", "host": "muskingum.sheriffsaleauction.ohio.gov"},
    "noble": {"county": "Noble", "host": "noble.sheriffsaleauction.ohio.gov"},
    "ottawa": {"county": "Ottawa", "host": "ottawa.sheriffsaleauction.ohio.gov"},
    "paulding": {"county": "Paulding", "host": "paulding.sheriffsaleauction.ohio.gov"},
    "perry": {"county": "Perry", "host": "perry.sheriffsaleauction.ohio.gov"},
    "pickaway": {"county": "Pickaway", "host": "pickaway.sheriffsaleauction.ohio.gov"},
    "pike": {"county": "Pike", "host": "pike.sheriffsaleauction.ohio.gov"},
    "portage": {"county": "Portage", "host": "portage.sheriffsaleauction.ohio.gov"},
    "preble": {"county": "Preble", "host": "preble.sheriffsaleauction.ohio.gov"},
    "putnam": {"county": "Putnam", "host": "putnam.sheriffsaleauction.ohio.gov"},
    "richland": {"county": "Richland", "host": "richland.sheriffsaleauction.ohio.gov"},
    "ross": {"county": "Ross", "host": "ross.sheriffsaleauction.ohio.gov"},
    "sandusky": {"county": "Sandusky", "host": "sandusky.sheriffsaleauction.ohio.gov"},
    "scioto": {"county": "Scioto", "host": "scioto.sheriffsaleauction.ohio.gov"},
    "seneca": {"county": "Seneca", "host": "seneca.sheriffsaleauction.ohio.gov"},
    "shelby": {"county": "Shelby", "host": "shelby.sheriffsaleauction.ohio.gov"},
    "summit": {"county": "Summit", "host": "summit.sheriffsaleauction.ohio.gov"},
    "trumbull": {"county": "Trumbull", "host": "trumbull.sheriffsaleauction.ohio.gov"},
    "tuscarawas": {"county": "Tuscarawas", "host": "tuscarawas.sheriffsaleauction.ohio.gov"},
    "union": {"county": "Union", "host": "union.sheriffsaleauction.ohio.gov"},
    "van_wert": {"county": "Van Wert", "host": "vanwert.sheriffsaleauction.ohio.gov"},
    "vinton": {"county": "Vinton", "host": "vinton.sheriffsaleauction.ohio.gov"},
    "warren": {"county": "Warren", "host": "warren.sheriffsaleauction.ohio.gov"},
    "washington": {"county": "Washington", "host": "washington.sheriffsaleauction.ohio.gov"},
    "wayne": {"county": "Wayne", "host": "wayne.sheriffsaleauction.ohio.gov"},
    "williams": {"county": "Williams", "host": "williams.sheriffsaleauction.ohio.gov"},
    "wood": {"county": "Wood", "host": "wood.sheriffsaleauction.ohio.gov"},
    "wyandot": {"county": "Wyandot", "host": "wyandot.sheriffsaleauction.ohio.gov"},
}

# Every county site is a subdomain of ONE domain on one load balancer, so they share a rate bucket.
# This floor applies to the AGGREGATE of all workers (transports.DomainLimiter). Measured
# 2026-12-02: serial = 363 requests in 25 min (0.24 req/s); 4 workers with only per-worker pacing
# ran the same work in about 5 min (about 1.2 req/s) with no 403/429. One request per second
# across the whole domain keeps parallel runs at or below that, whatever --workers says.
RATE_LIMITS = {"sheriffsaleauction.ohio.gov": 1.0}

# Counties busy enough that an empty calendar is a failure, not a quiet month. Every other
# county can honestly have nothing scheduled; the adapter still proves the calendar page was
# read by counting its day cells, so a broken page fails either way.
_ALWAYS_BUSY = {"cuyahoga", "franklin", "hamilton", "summit", "montgomery", "lucas",
                "butler", "lorain", "lake"}


def _spec(key, cfg):
    return SourceSpec(
        key=key,
        name=f"{cfg['county']} County Sheriff (RealAuction)",
        state=STATE,
        common_url=f"https://{cfg['host']}/",
        transport="http",
        # The sheriff's own listing: street, city, ZIP and parcel straight from the court.
        trust=85,
        expected_min_rows=0,
        expected_max_rows=5000,
        supports_server_date_filter=True,
        may_be_empty=key not in _ALWAYS_BUSY,
        notes=(f"Host: {cfg['host']}. Foreclosures only (no Auction Type row). "
               "See firms/realauction.py and states/oh/apn_formats.py."),
    )


SOURCES = [_spec(k, c) for k, c in REALAUCTION.items()] + [
    SourceSpec(
        key="stark",
        name="Stark County Sheriff (sheriffsales.starkcountyohio.gov)",
        state=STATE,
        common_url="https://sheriffsales.starkcountyohio.gov/Foreclosures.aspx",
        transport="http",
        trust=85,
        expected_min_rows=0,
        expected_max_rows=500,
        may_be_empty=True,
        notes="ASP.NET WebForms. Verified 2026-12-02: the list page names the pending sale dates "
              "(with 'No Sale' under a date with none); each date page needs the list page's session "
              "cookie and truncates the address, so each case's Details postback is read for the full "
              "address, ZIP and parties. See states/oh/sources/stark.py.",
    ),
]
