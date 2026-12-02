"""Find the source adapters for a state.

A state pack is a package under ``states/`` exposing ``SOURCES`` (a list of
``SourceSpec``) and a ``sources`` subpackage with one module per spec, each
module named for its spec's ``key``. Nothing in the core imports a state
package directly, so adding a state is adding a folder.
"""

import importlib
import logging
import pkgutil

from foreclosure_listings.models import SourceSpec

logger = logging.getLogger(__name__)

_PACK_ROOT = "foreclosure_listings.states"


def available_states() -> list:
    """State codes with a pack on disk, uppercase."""
    pkg = importlib.import_module(_PACK_ROOT)
    return sorted(
        m.name.upper()
        for m in pkgutil.iter_modules(pkg.__path__)
        if m.ispkg and not m.name.startswith("_")
    )


def load_state_pack(state: str) -> list:
    """Return the ``SourceSpec`` list for a state. Raises on an unknown state."""
    code = (state or "").strip().lower()
    if not code:
        raise ValueError("state is required")
    try:
        mod = importlib.import_module(f"{_PACK_ROOT}.{code}")
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"no source pack for state {state!r}; have {available_states()}"
        ) from exc

    specs = getattr(mod, "SOURCES", None)
    if not specs:
        raise ValueError(f"state pack {code!r} defines no SOURCES")

    keys = [s.key for s in specs]
    dupes = {k for k in keys if keys.count(k) > 1}
    if dupes:
        # Duplicate keys would silently overwrite each other's CSV and, worse,
        # share a ledger identity. Fail loudly at load rather than at write.
        raise ValueError(f"state pack {code!r} has duplicate source keys: {sorted(dupes)}")

    return list(specs)


def rate_limits(state: str) -> dict:
    """``{host suffix: minimum seconds between requests}`` a state pack asks for, or ``{}``.

    Shared by every worker (``transports.DomainLimiter``), so the aggregate request rate to a
    platform stays bounded however many sources are fetched at once.
    """
    mod = importlib.import_module(f"{_PACK_ROOT}.{(state or '').strip().lower()}")
    return dict(getattr(mod, "RATE_LIMITS", {}) or {})


def siftmap_address(state: str) -> bool:
    """True when a state pack asks for the address-keyed SiftMap stage (sources with no usable parcel)."""
    mod = importlib.import_module(f"{_PACK_ROOT}.{(state or '').strip().lower()}")
    return bool(getattr(mod, "SIFTMAP_ADDRESS", False))


def load_adapter(spec: SourceSpec):
    """Import the module implementing one source.

    Asserts the contract at import time: an adapter missing ``parse`` would
    otherwise fail halfway through a run, after it had already spent the
    fetches.
    """
    path = f"{_PACK_ROOT}.{spec.state.lower()}.sources.{spec.key}"
    mod = importlib.import_module(path)
    for fn in ("fetch", "parse"):
        if not callable(getattr(mod, fn, None)):
            raise ValueError(f"{path} does not define {fn}()")
    return mod


def select(specs: list, keys: str = "") -> list:
    """Filter a pack by a comma-separated key list. Empty means all."""
    wanted = [k.strip() for k in (keys or "").split(",") if k.strip()]
    if not wanted:
        return specs
    index = {s.key: s for s in specs}
    unknown = [k for k in wanted if k not in index]
    if unknown:
        raise ValueError(f"unknown source(s): {unknown}; have {sorted(index)}")
    return [index[k] for k in wanted]
