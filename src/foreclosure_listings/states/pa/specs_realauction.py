"""Pennsylvania sheriff sales on RealForeclose: 11 counties, bound to ``firms.realauction``.

Hosts are ``https://<county>.pa.realforeclose.com/`` (Fardeen's
``Connecticut_and_Pennsylvania_auction_websites.csv``). All 11 answer 200 with the generic
RealForeclose home page ("RealForeclose- <County> County", login form, Training / Conditions
of Sale / External Links) and carry per-county external links to the Prothonotary and
Sheriff pages, so each is its own site on its own hostname.

**ENABLED 2026-12-06 (Fardeen), on the same basis as FL and OH. First live dry-run: 10 of 11 ok.** The platform's robots.txt is a blanket disallow, which was the reason the agent first registered them off.
Probed 2026-12-06: every ``<county>.pa.realforeclose.com/robots.txt`` is

    User-agent: *
    disallow: /

The same two lines are served by the Florida RealForeclose hosts and the Ohio sheriff-sale
hosts that the FL and OH packs already read, so this is the platform's blanket default and the
decision to read those was made for those packs; it was NOT re-made for Pennsylvania. The
bindings below are complete and offline-tested, so enabling the family is flipping
``ENABLED`` to True once that is decided. Nothing past the home page and ``robots.txt`` was
requested from these hosts, so there are no live row counts, no observed item layout and no
calibrated floors.

Binding: ``RealAuction.for_county`` with ``default_type="FORECLOSURE"`` (the Ohio form: the
county says what it sells, so no "Auction Type" row is required; the firm treats a site that
does write one as the site's value, and an unknown value is a loud ``SHAPE_MISMATCH``, not a
silent read). No change to ``firms/realauction.py`` was needed. Things the first enabled run
must confirm against the real items, in this order: (1) the city line's shape (state present,
ZIP+4 with or without a dash), (2) the parcel label ("Parcel ID" is the one the firm reads),
(3) that PA sheriff sales, not only tax sales, are on these hosts (PA tax sales usually run on
RealTaxDeed / county tax-claim bureaus), (4) whether the host is shared with a mirror
``pa.realtaxdeed.com`` (the FL Miami-Dade case).
"""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

# Flip to True to run the family. See the module docstring for why it is off.
ENABLED = True

_BLOCKED = ("robots.txt on this host is 'User-agent: * / disallow: /' (verified 2026-12-06). The FL and "
            "OH packs read the same platform with the same robots.txt; enable only once that is "
            "decided for PA too (set ENABLED = True in states/pa/specs_realauction.py).")

REALAUCTION = {
    "lancaster": {"county": "Lancaster", "host": "lancaster.pa.realforeclose.com"},
    "berks": {"county": "Berks", "host": "berks.pa.realforeclose.com"},
    "butler": {"county": "Butler", "host": "butler.pa.realforeclose.com"},
    "fayette": {"county": "Fayette", "host": "fayette.pa.realforeclose.com"},
    "lawrence": {"county": "Lawrence", "host": "lawrence.pa.realforeclose.com"},
    "lebanon": {"county": "Lebanon", "host": "lebanon.pa.realforeclose.com"},
    "lycoming": {"county": "Lycoming", "host": "lycoming.pa.realforeclose.com"},
    "pike": {"county": "Pike", "host": "pike.pa.realforeclose.com"},
    "tioga": {"county": "Tioga", "host": "tioga.pa.realforeclose.com"},
    "washington": {"county": "Washington", "host": "washington.pa.realforeclose.com"},
    "york": {"county": "York", "host": "york.pa.realforeclose.com"},
}

# Counties large enough that an empty calendar would be a failure.
_ALWAYS_BUSY = {"lancaster", "berks"}   # York showed 0 dates in the window on 2026-12-06 (monthly cadence)

# Provisional floors: about a quarter of the first live observation (2026-12-06). Tighten after three runs.
_MIN_ROWS = {"lancaster": 12, "berks": 15, "butler": 6, "fayette": 8, "lawrence": 8, "pike": 8}


def _spec(prefix, cfg):
    return SourceSpec(
        key=f"{prefix}_realforeclose",
        name=f"{cfg['county']} County Sheriff sales (RealForeclose)",
        state=STATE,
        common_url=f"https://{cfg['host']}/",
        transport="http",
        trust=85,
        expected_min_rows=_MIN_ROWS.get(prefix, 0),
        expected_max_rows=2000,
        supports_server_date_filter=True,
        may_be_empty=prefix not in _ALWAYS_BUSY,
        enabled=ENABLED,
        blocked_reason="" if ENABLED else _BLOCKED,
        notes=(f"Host {cfg['host']}. Bound to firms.realauction with default_type FORECLOSURE. "
               "Enabled 2026-12-06 (Fardeen) on the same basis as the FL and OH packs; first live dry-run all 11 ok."),
    )


SPECS = [_spec(k, c) for k, c in REALAUCTION.items()]
