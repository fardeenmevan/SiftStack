"""LOGS Legal Group LLP -- Pennsylvania. Logic lives in ``firms.logs_legal_pa``."""

from foreclosure_listings.firms import logs_legal as _firm
from foreclosure_listings.firms import logs_legal_pa as _pa
from foreclosure_listings.states.pa import SOURCES
from foreclosure_listings.states.pa.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "logs_legal")
COLUMNS = _pa.PENNSYLVANIA_COLUMNS

_IMPL = _pa.LogsLegalUpcomingPA(SPEC, INDEX)


def _embed_cache():
    return _firm.embed_cache_path()


def fetch(ctx):
    return _IMPL.fetch(ctx, embed_cache=_embed_cache())


parse = _IMPL.parse


def refresh_embed(run_date):
    return _IMPL.refresh_embed(run_date, embed_cache=_embed_cache())
