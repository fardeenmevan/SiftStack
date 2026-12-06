"""washington County Sheriff sales on RealForeclose. Logic lives in ``firms.realauction``;
this binds it to the county (host: ``states.pa.specs_realauction.REALAUCTION``)."""

from foreclosure_listings.firms import realauction as _firm
from foreclosure_listings.states.pa.counties import INDEX
from foreclosure_listings.states.pa.specs_realauction import REALAUCTION, SPECS

SPEC = next(s for s in SPECS if s.key == "washington_realforeclose")

_IMPL = _firm.RealAuction.for_county(SPEC, INDEX, {**REALAUCTION["washington"], "default_type": "FORECLOSURE"})
fetch = _IMPL.fetch
parse = _IMPL.parse
