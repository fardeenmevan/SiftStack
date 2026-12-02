"""Columbiana County Sheriff -- RealAuction sale. Logic lives in
``firms.realauction``; this binds it to the county (host: ``states.oh.REALAUCTION``)."""

from foreclosure_listings.firms import realauction as _firm
from foreclosure_listings.states.oh import REALAUCTION, SOURCES
from foreclosure_listings.states.oh.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "columbiana")

_IMPL = _firm.RealAuction.for_county(SPEC, INDEX, {**REALAUCTION["columbiana"], "default_type": "FORECLOSURE"})
fetch = _IMPL.fetch
parse = _IMPL.parse
