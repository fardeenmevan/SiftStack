"""Brock & Scott, PLLC -- Massachusetts. Logic lives in ``firms.brock_scott``."""

from foreclosure_listings.firms import brock_scott as _firm
from foreclosure_listings.states.ma import SOURCES
from foreclosure_listings.states.ma.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "brock_scott")
EXPECTED_HEADER = _firm.EXPECTED_HEADER

_IMPL = _firm.BrockScott(SPEC, INDEX)
fetch = _IMPL.fetch
parse = _IMPL.parse
