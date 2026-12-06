"""Susquehanna County Sheriff sale listing (CountySuite). Logic lives in ``firms.countysuite``;
this binds it to the county (row: ``states.pa.specs_countysuite.COUNTYSUITE``)."""

from foreclosure_listings.firms import countysuite as _firm
from foreclosure_listings.states.pa.counties import INDEX
from foreclosure_listings.states.pa.specs_countysuite import COUNTYSUITE, SPECS

SPEC = next(s for s in SPECS if s.key == "susquehanna_sheriff")

_IMPL = _firm.CountySuite.for_county(SPEC, INDEX, COUNTYSUITE["susquehanna"])
fetch = _IMPL.fetch
parse = _IMPL.parse
