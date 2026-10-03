"""ServiceLink Auction -- Tennessee. Logic lives in ``firms.servicelink``."""

from foreclosure_listings.firms import servicelink as _firm
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "servicelink")

_IMPL = _firm.ServiceLink(SPEC, INDEX)
fetch = _IMPL.fetch
parse = _IMPL.parse
