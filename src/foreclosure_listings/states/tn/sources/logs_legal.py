"""LOGS Legal Group LLP -- Tennessee. Logic lives in ``firms.logs_legal``."""

from foreclosure_listings.firms import logs_legal as _firm
from foreclosure_listings.states.tn import SOURCES
from foreclosure_listings.states.tn.counties import INDEX

SPEC = next(s for s in SOURCES if s.key == "logs_legal")
COLUMNS = _firm.COLUMNS

_IMPL = _firm.LogsLegal(SPEC, INDEX)


def _embed_cache():
    return _firm.embed_cache_path()


def fetch(ctx):
    # Resolved at call time so a test can point the cache somewhere else.
    return _IMPL.fetch(ctx, embed_cache=_embed_cache())


parse = _IMPL.parse


def refresh_embed(run_date):
    return _IMPL.refresh_embed(run_date, embed_cache=_embed_cache())
