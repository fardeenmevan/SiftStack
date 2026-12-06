"""philadelphia County Sheriff sales on Bid4Assets. Logic lives in ``firms.bid4assets``;
this binds it to the county (storefront: ``states.pa.specs_bid4assets.BID4ASSETS``)."""

from foreclosure_listings.firms import bid4assets as _firm
from foreclosure_listings.states.pa.counties import INDEX
from foreclosure_listings.states.pa.specs_bid4assets import BID4ASSETS, SPECS

SPEC = next(s for s in SPECS if s.key == "philadelphia_bid4assets")

_IMPL = _firm.Bid4Assets.for_county(SPEC, INDEX, {**BID4ASSETS["philadelphia"], "state": "PA"})
fetch = _IMPL.fetch
parse = _IMPL.parse
