"""Brock & Scott, PLLC -- Connecticut. Logic lives in ``firms.brock_scott``.

As of 2026-12-06 the firm publishes NO Connecticut sales: the page reads
"Showing 0 of 0 foreclosure sales in CT" and has no table. The shared firm
class treats a missing table as a shape failure, which is right for a source
that should have rows, so this subclass accepts a missing table ONLY when the
page itself declares a total of zero. Anything else (no table and no declared
count, or a declared count above zero with no table) still fails.

When rows do appear, the shipped ``county`` is the property's TOWN (the city
in the address cell), per the Connecticut convention, and the County column is
only validated.
"""

from foreclosure_listings.firms import brock_scott as _firm
from foreclosure_listings.models import ParseOutcome
from foreclosure_listings.states.ct import SOURCES
from foreclosure_listings.states.ct import towns
from foreclosure_listings.states.ct.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "brock_scott")
EXPECTED_HEADER = _firm.EXPECTED_HEADER


class _BrockScottCT(_firm.BrockScott):
    def parse(self, docs, ctx) -> ParseOutcome:
        if docs and _firm._declared_total(docs[0].text) == 0 and not _firm._table(docs[0].text)[0]:
            out = ParseOutcome(source=self.spec.key, declared_total=0)
            out.notes.append("the page declares 0 Connecticut sales (Showing 0 of 0): "
                             "the firm publishes none right now")
            return out
        return super().parse(docs, ctx)

    def _to_listing(self, row, sha, index):
        listing, code, detail = super()._to_listing(row, sha, index)
        if listing is not None:
            listing.raw["county_column"] = row.get("county", "")
            town, how = towns.resolve(listing.city)
            if town:
                listing.county = town
                if how == "village":
                    listing.city = town
        return listing, code, detail


_IMPL = _BrockScottCT(SPEC, INDEX)
fetch = _IMPL.fetch
parse = _IMPL.parse
