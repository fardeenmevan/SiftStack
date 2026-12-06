"""Pennsylvania source pack (assembled from per-family spec modules).

Each family of sources keeps its ``SourceSpec`` list in its own ``specs_<family>.py``
so the families can be built independently; this module only concatenates them.
"""

import importlib

from foreclosure_listings.models import SourceSpec  # noqa: F401  (re-exported for adapters)

STATE = "PA"

_FAMILIES = ("specs_logs", "specs_countysuite", "specs_civilview", "specs_bid4assets",
             "specs_realauction", "specs_county_a", "specs_county_b")

SOURCES = []
for _name in _FAMILIES:
    try:
        _mod = importlib.import_module(f"{__name__}.{_name}")
    except ModuleNotFoundError as _exc:          # a family not written yet
        if _exc.name != f"{__name__}.{_name}":
            raise
        continue
    SOURCES.extend(_mod.SPECS)

# All 15 Bid4Assets counties share one domain and one CDN (Akamai dropped connections at 4 unthrottled
# workers): about one request per second across the whole family, retries included.
RATE_LIMITS = {"bid4assets.com": 1.0}
