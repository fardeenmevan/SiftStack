"""LOGS Legal Group LLP -- Illinois. Logic lives in ``firms.logs_legal``.

The Illinois report has its own column set (firms.logs_legal.LogsLegalUpcomingIL).
"""

from foreclosure_listings.firms import logs_legal as _firm
from foreclosure_listings.states.il import SOURCES
from foreclosure_listings.states.il.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "logs_legal")
COLUMNS = _firm.ILLINOIS_COLUMNS

_IMPL = _firm.LogsLegalUpcomingIL(SPEC, INDEX)


def _embed_cache():
    return _firm.embed_cache_path()


def fetch(ctx):
    return _IMPL.fetch(ctx, embed_cache=_embed_cache())


parse = _IMPL.parse


def refresh_embed(run_date):
    return _IMPL.refresh_embed(run_date, embed_cache=_embed_cache())
