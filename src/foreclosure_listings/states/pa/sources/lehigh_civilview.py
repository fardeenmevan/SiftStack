"""Lehigh County Sheriff sales on Civilview. Logic lives in ``firms.civilview``;
this binds it to the county (row: ``states.pa.specs_civilview.CIVILVIEW``)."""

from foreclosure_listings.firms import civilview as _firm
from foreclosure_listings.states.pa.counties import INDEX
from foreclosure_listings.states.pa.specs_civilview import CIVILVIEW, SPECS

SPEC = next(s for s in SPECS if s.key == "lehigh_civilview")

_IMPL = _firm.Civilview.for_county(SPEC, INDEX, CIVILVIEW["lehigh"])
fetch = _IMPL.fetch
parse = _IMPL.parse
