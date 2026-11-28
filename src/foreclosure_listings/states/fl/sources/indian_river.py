"""Indian River County Clerk -- RealAuction sales. Logic lives in
``firms.realauction``; this binds it to the county (hosts: ``states.fl.REALAUCTION``)."""

from foreclosure_listings.firms import realauction as _firm
from foreclosure_listings.states.fl import REALAUCTION, SOURCES
from foreclosure_listings.states.fl.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "indian_river")

_IMPL = _firm.RealAuction.for_county(SPEC, INDEX, REALAUCTION["indian_river"])
fetch = _IMPL.fetch
parse = _IMPL.parse
