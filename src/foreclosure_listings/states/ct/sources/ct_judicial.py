"""CT Judicial Branch pending foreclosure sales -- DISABLED, not scraped.

``sso.eservices.jud.ct.gov/robots.txt`` is ``User-agent: *  Disallow: /``. That is
an explicit prohibition of automated access, so this source is registered
(it shows in every run summary) but never fetched. The same court-ordered sales
are published in newspapers and read by ``ct_public_notices``.

If someone names this source explicitly with ``--sources ct_judicial`` the
fetch raises SourceBlocked rather than touching the site.
"""

from foreclosure_listings.models import ParseOutcome, SourceBlocked
from foreclosure_listings.states.ct import SOURCES

SPEC = next(s for s in SOURCES if s.key == "ct_judicial")


def fetch(ctx):
    raise SourceBlocked(SPEC.blocked_reason)


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    out.shape_errors.append("ct_judicial is disabled: " + SPEC.blocked_reason)
    return out
