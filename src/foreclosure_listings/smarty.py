"""Complete and verify addresses through Smarty, cheaply and without a fork.

Three sources publish a full address; three do not. Halliday Watkins gives
"1605 Sandstone Court, Montgomery" and nothing else -- no state, no ZIP, no
county -- and the deliverable needs both a ZIP column and a county for the
Notes line. Smarty supplies them, and in doing so gives every source a single
canonical spelling of the street, which is what turns cross-source matching
from fuzzy string comparison into an exact key.

**The batching logic is not duplicated.** ``src/address_standardizer.py``
already does Smarty in batches of 100 and is load-bearing for the Tennessee
pipeline; forking it would leave two copies to keep in sync in the module the
TN work depends on. Instead it gained three additive, default-preserving
parameters, and this module hands it a duck-typed shim carrying exactly the
attribute names it touches. It never type-checks, only reads and writes
attributes, so nothing else had to change.

**Cost control is two-layered, and the run order matters.** Smarty runs after
the date filter, because filtering first is the single biggest saving -- of 803
rows pulled, only the ones inside the lead window are worth resolving. Then a
disk cache keyed on the input address means an every-other-day run re-pays for
nothing it has already looked up. A hit is cached forever, since addresses do
not move. A miss is cached for 30 days and then retried, because new
construction gets added to the delivery point database.

**An address Smarty cannot verify ships FLAGGED, never silently.** It leads
the skip-trace file with ``REVIEW ADDRESS (<reason>)`` at the front of Notes so
the operator corrects it in place, and it is recorded in the ledger like any
other row so it is not shipped twice.
"""

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import config

logger = logging.getLogger(__name__)

MISS_TTL_SECONDS = 30 * 24 * 3600

# Exactly the attributes address_standardizer reads or writes. Listed
# explicitly so a change on its side surfaces as an AttributeError here rather
# than as silently unenriched rows.
_SHIM_FIELDS = (
    "address", "city", "state", "zip", "zip_plus4", "latitude", "longitude",
    "rdi", "dpv_match_code", "vacant", "county",
)


class _Shim:
    """A NoticeData-shaped object, carrying only what Smarty touches."""

    __slots__ = _SHIM_FIELDS

    def __init__(self, street: str, city: str, state: str, zipcode: str):
        for name in _SHIM_FIELDS:
            setattr(self, name, "")
        self.address, self.city, self.state, self.zip = street, city, state, zipcode

    def asdict(self) -> dict:
        return {name: getattr(self, name) for name in _SHIM_FIELDS}


@dataclass
class SmartyStats:
    attempted: int = 0
    cached: int = 0
    already_complete: int = 0
    resolved: int = 0
    unverified: int = 0
    skipped_no_credentials: bool = False
    notes: list = field(default_factory=list)


class SmartyCache:
    """Disk cache of Smarty results, keyed on the address we asked about."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = {}
        self.dirty = False
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("smarty cache unreadable, starting fresh: %s", exc)

    @staticmethod
    def key(street: str, city: str, state: str, zipcode: str) -> str:
        raw = "|".join(x.strip().upper() for x in (street, city, state, zipcode))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def get(self, key: str):
        rec = self.data.get(key)
        if rec is None:
            return None
        if not rec.get("ok") and time.time() - rec.get("at", 0) > MISS_TTL_SECONDS:
            return None      # retry an old miss; new construction gets added
        return rec

    def put(self, key: str, ok: bool, result: dict) -> None:
        self.data[key] = {"ok": ok, "at": time.time(), "result": result}
        self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        tmp.replace(self.path)
        self.dirty = False


def _county_key(name: str) -> str:
    """Compare county names by their letters only.

    Publishers and Smarty disagree on spacing and punctuation for the same
    county -- a source writes "DeKalb" where Smarty returns "De Kalb", and
    "St. Clair" meets "St Clair". Comparing raw strings turns that into a
    county mismatch, which holds a perfectly good lead out of the file. Only a
    real disagreement should do that.
    """
    return "".join(c for c in name.lower() if c.isalnum())


def _apply(listing, result: dict, expected_state: str) -> None:
    """Write a Smarty result onto a Listing, cross-checking rather than trusting."""
    listing.smarty = dict(result)
    if result.get("address"):
        listing.street = result["address"]
    if result.get("city"):
        listing.city = result["city"]
    if result.get("state"):
        listing.state = result["state"]
    if result.get("zip"):
        listing.zip = result["zip"]

    # The county is a cross-check, not an overwrite. When the source states one
    # and Smarty disagrees, the address probably matched the wrong property --
    # a cheap and effective silent-corruption detector. When the source states
    # none, Smarty's is simply better than nothing.
    found = (result.get("county") or "").strip()
    if found:
        if not listing.county:
            listing.county = found
        elif _county_key(listing.county) != _county_key(found):
            listing.warnings.append(
                f"the source says {listing.county} County but the address "
                f"resolves to {found} County"
            )


def needs_lookup(listing) -> str:
    """What this listing is missing that Smarty could supply, or ''.

    A paid lookup is only worth making when the deliverable is actually short
    of something: it needs a ZIP to skip trace on and a county for the Notes
    line. Most sources publish both, so gating on this is what keeps a routine
    every-other-day run close to free.

    The cost of the gate is real and worth naming. A row that skips Smarty
    skips three things: the county cross-check, so a source publishing a wrong
    ZIP is believed; ZIP+4; and the authoritative USPS delivery line.

    The third of those used to be the expensive one, because it meant the
    deliverable shipped eight publishers' house styles side by side -- "519
    Auburn Avenue" next to "576 Cave Rd" -- and a skip-trace vendor matching on
    the address line pays for that in misses. ``normalize.standardize_street``
    now closes most of it for free, and closes it in Smarty's own output form
    so the two paths agree rather than merely resembling each other. What no
    local table can do is supply a suffix that was never published ("108 W
    Green"), drop a neighbourhood that was ("1318 45th St Ensley"), or confirm
    the address exists at all. --verify-all buys those, once per property,
    since a hit is cached forever.
    """
    if not listing.zip:
        return "no ZIP"
    if not listing.city:
        # The deliverable's self-check refuses an empty Property City. Better
        # Choice (TN) publishes "100 EXAMPLE DR, TN 38125"-style lines with
        # a ZIP and no city; without this they skipped Smarty, passed review
        # and failed the whole file at the self-check.
        return "no city"
    if not listing.county:
        return "no county"
    return ""


def unverified_reason(listing) -> str:
    """Why this listing must not go in the skip-trace file, or ''.

    The bar is what the deliverable actually needs -- a ZIP to skip trace on
    and a county for the Notes line -- not "Smarty blessed it". Most sources
    publish both themselves, and holding those rows back because an optional
    enrichment step has no credentials would make the whole pipeline useless
    until a token arrives.

    A Smarty verdict of "N" is different: that is Smarty actively saying the
    address is not deliverable, which is worth a human look. An ABSENT verdict
    only means Smarty did not run, and is not evidence of anything.
    """
    # An adapter can attach its own reason (a malformed address it could read but
    # not trust). Cleared by siftmap_resolve when the parcel resolves.
    reason = (listing.raw or {}).get("review_reason")
    if reason:
        return reason
    sm = getattr(listing, "siftmap", None) or {}
    if not listing.zip and not sm.get("zip"):
        return "no ZIP code; the source does not publish one and neither Smarty nor SiftMap supplied it"
    if not listing.city and not sm.get("city"):
        return "no city; the source does not publish one and neither Smarty nor SiftMap supplied it"
    raw = listing.raw or {}
    if raw.get("siftmap_status") == "unmatched" and (raw.get("aliases") or raw.get("alias_city")):
        return ("the notice prints more than one address for this property (a/k/a) and SiftMap "
                "confirmed neither form; pick the one that is the real address")
    if not listing.county:
        return "no county; the source does not publish one and Smarty did not supply it"
    if (listing.smarty or {}).get("dpv_match_code") == "N":
        return "Smarty says this address is not deliverable (DPV N)"
    for w in listing.warnings:
        if "resolves to" in w and "County" in w:
            return w
    return ""


def resolve(listings: list, *, cache: SmartyCache, state: str = "AL",
            auth_id: str = "", auth_token: str = "",
            only_incomplete: bool = True) -> SmartyStats:
    """Fill ZIP and county on every listing, cache-first. Never raises.

    only_incomplete (the default) sends only the rows that are actually missing
    a ZIP or a county, so a run pays for nothing it already has.
    """
    stats = SmartyStats()
    if not listings:
        return stats

    auth_id = auth_id or config.SMARTY_AUTH_ID
    auth_token = auth_token or config.SMARTY_AUTH_TOKEN

    pending, shims = [], []
    for listing in listings:
        if only_incomplete and not needs_lookup(listing):
            stats.already_complete += 1
            continue
        key = SmartyCache.key(listing.street, listing.city, listing.state or state,
                              listing.zip)
        hit = cache.get(key)
        if hit is not None:
            stats.cached += 1
            if hit["ok"]:
                _apply(listing, hit["result"], state)
            continue
        pending.append((key, listing))

    if not pending:
        return stats

    if not (auth_id and auth_token):
        stats.skipped_no_credentials = True
        stats.notes.append(
            f"SMARTY_AUTH_ID / SMARTY_AUTH_TOKEN are not set, so {len(pending)} "
            f"address(es) could not be completed"
        )
        return stats

    try:
        from address_standardizer import standardize_addresses
    except ImportError as exc:
        stats.notes.append(f"address_standardizer unavailable: {exc}")
        return stats

    shims = [_Shim(l.street, l.city, l.state or state, l.zip) for _k, l in pending]
    stats.attempted = len(shims)
    try:
        standardize_addresses(
            shims, auth_id, auth_token,
            expected_state=state, default_lastline=state, fill_county=True,
        )
    except Exception as exc:                      # degrade, never fail the run
        logger.warning("Smarty lookup failed: %s", exc)
        stats.notes.append(f"Smarty lookup failed: {exc}")
        return stats

    for (key, listing), shim in zip(pending, shims):
        result = shim.asdict()
        ok = bool(result.get("zip"))
        cache.put(key, ok, result)
        if ok:
            _apply(listing, result, state)
            stats.resolved += 1
        else:
            stats.unverified += 1

    cache.save()
    return stats


def default_cache_path() -> Path:
    from foreclosure_listings import writers

    return writers.STATE_ROOT / "smarty_cache.json"
