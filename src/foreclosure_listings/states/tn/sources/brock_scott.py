"""Brock & Scott, PLLC -- Tennessee. Logic lives in ``firms.brock_scott``."""

from foreclosure_listings.firms import brock_scott as _firm
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "brock_scott")
EXPECTED_HEADER = _firm.EXPECTED_HEADER

_IMPL = _firm.BrockScott(SPEC, INDEX)
fetch = _IMPL.fetch
parse = _IMPL.parse
