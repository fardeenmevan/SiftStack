"""Lawrence County Sheriff -- registered DISABLED; the reason is the spec's blocked_reason (specs_county_a.py).

No adapter is written until the source can be read compliantly and reliably. The stub exists so the
module contract (fetch/parse) holds and a forced run fails loudly instead of silently returning nothing.
"""

from foreclosure_listings.models import ParseOutcome, SourceBlocked
from foreclosure_listings.states.pa import SOURCES

SPEC = next(s for s in SOURCES if s.key == "lawrence_sheriff")


def fetch(ctx):
    raise SourceBlocked(f"{SPEC.key} is disabled: {SPEC.blocked_reason}")


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    out.shape_errors.append(f"{SPEC.key} has no parser: {SPEC.blocked_reason}")
    return out
