"""Verify a listing's parcel against SiftMap: drop land, fill missing addresses,
and ship the address SiftMap itself spells.

Why this exists (measured 2026-11-28 on the 77 addressed Miami-Dade rows): the
county writes grid streets without the USPS ordinal ("NW 87 AVE", SiftMap says
"NW 87th Ave"), uses a municipality where SiftMap has the postal city (13 of 77
differ, ZIP agreed on all 77), and writes units its own way ("C301" against
"Apt 301c"). Only 12 of 77 matched SiftMap by plain address; **all 77 matched by
parcel number**. So the parcel is the reliable key, and SiftMap's own address
string is the one guaranteed to match it again at upload.

Three jobs, all keyed on the parcel (APN), all cached:

1. **Land is dropped.** SiftMap's ``property_type`` says ``land_residential`` /
   ``land_commercial`` for three of those 77 rows, each with a real house
   number, so a missing street number is a hint and SiftMap is the check.
2. **A parcel with no usable street is looked up.** A listing the county
   publishes as parcel-only (or with a street that has no house number) is
   resolved through the parcel; a record SiftMap does not hold is treated as
   land or right-of-way and dropped with that reason. (The three parcel-only tax
   deeds of 2026-11-28 were not in SiftMap, assessed at $938 and the like.)
3. **The shipped address is SiftMap's**, applied by ``canonicalize`` at the very
   end. That ordering is the design: the ledger, the merge and the auction.com
   dedupe all key on the COUNTY'S spelling, which never depends on SiftMap being
   reachable, so an outage cannot make yesterday's properties look new.

**An unanswered request is never a "no", and an unchecked parcel never ships.** Every
call's HTTP status is checked. A transport or auth failure (or the run's lookup budget
running out) raises ``SiftMapError``, is not cached, and the listing is HELD: it is
returned as dropped with the outage as its reason, so it never reaches the file and
never reaches the ledger, and the next run looks it up again. Shipping it as the county
wrote it would skip the land check and the ledger would then remember it as shipped, so
land would slip through and never be re-examined. (The first full Florida pass did
exactly that to 828 parcels when the budget ran out.) The cost is that an outage delays
leads rather than losing them; the run summary says how many are held and why.

A match is accepted only when SiftMap's detail APN equals ours AND its county
agrees, the same rule ``sift_address_check`` uses for the auction lists.
"""

import hashlib
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from foreclosure_listings import normalize

logger = logging.getLogger(__name__)

MISS_TTL_SECONDS = 7 * 24 * 3600     # SiftMap adds new records; retry a miss weekly
WORKERS = 3                          # the checker's own setting; the API throttles hard
MAX_ADDRESS_QUERIES = 2              # per parcel; a miss must stay cheap
MAX_CANDIDATES_OPENED = 4
MAX_APN_VARIANTS = 3
# A slow or throttled SiftMap must never hold a run hostage (the first full Florida
# replay sat in this stage for 84 minutes). Results are cached as they complete, so
# whatever the budget leaves unchecked is simply looked up on the next run.
TIME_BUDGET_SECONDS = float(os.getenv("SIFTMAP_BUDGET_MINUTES", "25")) * 60


class SiftMapError(RuntimeError):
    """SiftMap did not answer. Distinct from "SiftMap has no such parcel"."""


@dataclass
class SiftStats:
    candidates: int = 0           # listings that carry a parcel number
    looked_up: int = 0            # live lookups made
    cached: int = 0
    matched: int = 0
    unmatched_kept: int = 0       # addressed, parcel not in SiftMap: county address ships
    land_dropped: int = 0
    filled: int = 0               # street-less listings given an address from the parcel
    unresolved_dropped: int = 0   # street-less and not in SiftMap (or SiftMap down)
    house_number_differs: int = 0
    errors: int = 0
    held: int = 0                 # listings not shipped this run because the parcel could not be checked
    skipped: bool = False         # nothing in this state carries a parcel number
    unavailable: bool = False
    notes: list = field(default_factory=list)


class SiftCache:
    """Disk cache keyed on (state, county, parcel)."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {}
        self.dirty = False
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("siftmap cache unreadable, starting fresh: %s", exc)

    @staticmethod
    def key(state, county, apn) -> str:
        raw = "|".join((state.upper(), normalize.clean_text(county).upper(), norm_apn(apn)))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def get(self, key):
        rec = self.data.get(key)
        if rec is None:
            return None
        if not rec.get("ok") and time.time() - rec.get("at", 0) > MISS_TTL_SECONDS:
            return None
        return rec

    def put(self, key, ok, result):
        self.data[key] = {"ok": ok, "at": time.time(), "result": result}
        self.dirty = True

    def save(self):
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        tmp.replace(self.path)
        self.dirty = False


def default_cache_path() -> Path:
    from foreclosure_listings import writers
    return writers.STATE_ROOT / "siftmap_cache.json"


# ── the parcel ─────────────────────────────────────────────────────────


def norm_apn(apn: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (apn or "").upper()).lstrip("0")


def parcel_of(listing) -> str:
    """A usable parcel number, or "". "MULTIPLE PARCELS" and labels are not one."""
    apn = (listing.raw.get("parcel_id") or "").strip()
    if not re.search(r"\d", apn) or "multiple" in apn.lower():
        return ""
    return apn


def state_variants(state: str, county: str, apn: str) -> list:
    """The parcel in the shape SiftMap stores for this county, when the state pack knows it."""
    code = (state or "").upper()
    if code == "OH":
        from foreclosure_listings.states.oh import apn_formats
        return apn_formats.variants(county, apn)
    if code == "FL":
        from foreclosure_listings.states.fl import apn_formats
        return apn_formats.variants(county, apn)
    if code == "PA":
        from foreclosure_listings.states.pa import apn_formats
        return apn_formats.variants(county, apn)
    return []


def is_land(structure: str) -> bool:
    return (structure or "").strip().lower().startswith("land")


# ── the live lookup (the one place that touches the network) ───────────


def _address_queries(address: dict, state: str) -> list:
    """Search strings for a listing's address, most specific first."""
    street = (address.get("street") or "").strip()
    city = (address.get("city") or "").strip()
    zip5 = (address.get("zip") or "").strip()
    if not street:
        return []
    qs = []
    if city and zip5:
        qs.append(f"{street}, {city}, {state} {zip5}")
    if zip5:
        qs.append(f"{street}, {state} {zip5}")
    if city:
        qs.append(f"{street}, {city}, {state}")
    qs.append(f"{street}, {state}")
    return list(dict.fromkeys(qs))


def lookup_live(apn: str, state: str, county: str, address: dict = None):
    """``{street, city, state, zip, structure, apn}`` for a parcel, or None.

    Two ways in, one acceptance rule. First the parcel is searched as written.
    SiftMap's search only finds an APN in the shape it STORES it, and that shape
    is per county ("19e-19s-02-0030-01160-0260" for Citrus, where the county site
    writes "19E19S020030 01160 0260": the same characters, different dashes), so
    when that misses and the listing has an address, the address is searched and
    each candidate with the same house number is opened. Either way a candidate is
    accepted only when its detail APN equals ours with punctuation removed AND its
    county agrees, so the address route can never attach a different parcel.

    Raises ``SiftMapError`` on any transport or auth failure, so a caller can
    tell "no such parcel" from "no answer".
    """
    import sift_address_check as sa

    def _call(path, method="GET", body=None):
        try:
            status, resp = sa.call(path, method, body)
        except Exception as exc:                        # a missing key surfaces here
            raise SiftMapError(f"{type(exc).__name__}: {exc}") from exc
        return status, resp

    def _accept(cand, accept_apns):
        ca = sa.split_addr(cand.get("address"))
        if not ca or ca["state"] != state:
            return None
        status, detail = _call(f"/properties/detail/{cand['id']}/")
        if status == 404:
            return None
        if status != 200 or not isinstance(detail, dict):
            raise SiftMapError(f"detail answered HTTP {status}")
        if norm_apn(detail.get("apn")) not in accept_apns:
            return None
        if county and sa.cty(detail.get("county")) != sa.cty(county):
            return None
        return {"street": ca["street"], "city": ca["city"], "state": ca["state"],
                "zip": ca["postal_code"], "apn": detail.get("apn") or "",
                # property_type holds the class ("land_residential",
                # "condo", ...); structure_type is a separate, often empty field.
                "structure": detail.get("property_type") or detail.get("structure_type") or ""}

    def _search(query, limit):
        status, resp = _call("/properties/search-autocomplete/", "POST",
                             {"search": query, "limit": limit})
        if status != 200 or not isinstance(resp, dict):
            raise SiftMapError(f"autocomplete answered HTTP {status}")
        return [c for c in (resp.get("data") or []) if c.get("searchType") in (None, "address")]

    # 1. The address route first when there is one: it is the cheaper and more reliable
    #    key (1-2 searches, usually one candidate to open), and it works in every county
    #    regardless of how SiftMap dashes its APNs. Bounded so a parcel SiftMap simply does
    #    not hold (most land) costs a handful of calls, never dozens.
    # A state pack can know the shape SiftMap stores for a county (Ohio: Summit 6823603 is
    # 68-23603, Hamilton 51-5-42 is 051-0005-0042-00). That form is searched first, and its
    # characters count as the same parcel when the address route accepts a candidate.
    known = state_variants(state, county, apn)
    accept_apns = {norm_apn(apn)} | {norm_apn(v) for v in known}
    opened = 0
    street = ((address or {}).get("street") or "").strip()
    if street:
        house = (street.split() or [""])[0].upper()
        for query in _address_queries(address, state)[:MAX_ADDRESS_QUERIES]:
            for cand in _search(query, 8):
                ca = sa.split_addr(cand.get("address"))
                if not ca or (ca["street"].split() or [""])[0].upper() != house:
                    continue                           # only the same house number is opened
                if opened >= MAX_CANDIDATES_OPENED:
                    break
                opened += 1
                got = _accept(cand, accept_apns)
                if got:
                    return got

    # 2. The parcel as written, in at most a few shapes. The only route for a listing
    #    with no street, and the fallback when the address did not settle it.
    tries = list(dict.fromkeys(known + sa.apn_variants(apn)))[:MAX_APN_VARIANTS + len(known)]
    for variant in tries:
        for cand in _search(variant, 6):
            got = _accept(cand, accept_apns | {norm_apn(variant)})
            if got:
                return got
    return None


# ── the stage ──────────────────────────────────────────────────────────


def resolve(kept: list, *, state: str, cache: SiftCache, lookup=lookup_live,
            budget: float = TIME_BUDGET_SECONDS):
    """Look up every parcel-bearing listing. Returns ``(kept, dropped, stats)``.

    Mutates only what it must: it attaches ``listing.siftmap``, and gives a
    street-less listing the address its parcel resolves to. It does NOT rewrite
    the street of an addressed listing; ``canonicalize`` does that after the
    ledger has decided, so keys stay independent of SiftMap.
    """
    stats = SiftStats()
    candidates = [l for l in kept if parcel_of(l)]
    stats.candidates = len(candidates)
    if not candidates:
        stats.skipped = True
        return list(kept), [], stats

    wanted, addresses = {}, {}
    for l in candidates:
        key = (l.county, parcel_of(l))
        wanted.setdefault(key, None)
        if l.street.strip():
            addresses.setdefault(key, {"street": l.street, "city": l.city, "zip": l.zip})

    deadline = time.monotonic() + budget

    def one(key):
        county, apn = key
        ck = SiftCache.key(state, county, apn)
        rec = cache.get(ck)
        if rec is not None:
            return key, ("cached", rec["result"] if rec["ok"] else None)
        if time.monotonic() > deadline:
            return key, ("error", f"the {int(budget // 60)}-minute lookup budget ran out; "
                                  f"the rest are checked on the next run")
        try:
            result = lookup(apn, state, county, addresses.get(key))
        except SiftMapError as exc:
            return key, ("error", str(exc))
        return key, ("live", result)

    with ThreadPoolExecutor(WORKERS) as pool:
        for n, (key, (how, result)) in enumerate(pool.map(one, list(wanted)), start=1):
            if n % 100 == 0:
                logger.info("siftmap: %d of %d parcels checked", n, len(wanted))
                cache.save()                  # a killed run keeps what it learned
            if how == "error":
                stats.errors += 1
                if not stats.notes:
                    stats.notes.append(f"SiftMap did not answer ({result}); the listings whose "
                                       f"parcels it could not check are held until a later run")
                wanted[key] = ("error", None)
                continue
            if how == "cached":
                stats.cached += 1
            else:
                stats.looked_up += 1
                cache.put(SiftCache.key(state, key[0], key[1]), bool(result), result)
            wanted[key] = ("ok", result)
    cache.save()
    stats.unavailable = stats.errors > 0

    out_kept, dropped = [], []
    for l in kept:
        apn = parcel_of(l)
        if not apn:
            out_kept.append(l)
            continue
        status, rec = wanted[(l.county, apn)]
        needs_street = not l.street.strip()

        if status == "error":
            # Not checked, so not shipped: see the module docstring.
            l.filter_reason = (f"held: SiftMap could not be reached to check parcel {apn} "
                               f"(land check and address); it is retried next run")
            dropped.append(l)
            stats.held += 1
            if needs_street:
                stats.unresolved_dropped += 1
            continue

        if rec is None:
            if needs_street:
                l.filter_reason = (f"no street address and SiftMap has no record of parcel "
                                   f"{apn}; likely land or right-of-way")
                dropped.append(l)
                stats.unresolved_dropped += 1
            else:
                out_kept.append(l)
                stats.unmatched_kept += 1
            continue

        stats.matched += 1
        l.siftmap = rec
        if is_land(rec["structure"]):
            l.filter_reason = f"land parcel per SiftMap ({rec['structure']}); not marketed"
            dropped.append(l)
            stats.land_dropped += 1
            continue

        if needs_street:
            street, unit = normalize.extract_unit(rec["street"])
            l.street, l.unit = street, unit
            l.city = rec["city"] or l.city
            l.zip = rec["zip"] or l.zip
            l.state = rec["state"] or l.state
            l.raw.pop("needs_apn_lookup", None)
            l.warnings.append(f"address resolved from parcel {apn} via SiftMap")
            stats.filled += 1
        else:
            # Hillsborough tax deeds publish a street and no city or ZIP; the parcel
            # supplies them. A match also settles an adapter's "malformed address" flag,
            # since SiftMap's own spelling is what ships.
            if not l.zip.strip() and rec.get("zip"):
                l.zip = rec["zip"]
            if not l.city.strip() and rec.get("city"):
                l.city = rec["city"]
            l.raw.pop("review_reason", None)
            ours = (l.street.split() or [""])[0]
            theirs = (rec["street"].split() or [""])[0]
            if ours != theirs:
                stats.house_number_differs += 1
                l.warnings.append(f"county address {l.street!r} differs from SiftMap's "
                                  f"{rec['street']!r} for the same parcel; SiftMap's ships")
        out_kept.append(l)

    return out_kept, dropped, stats


def canonicalize(listings: list) -> list:
    """Copies of ``listings`` with SiftMap's address on every one it matched.

    Returns NEW objects on purpose. The ledger commits from the originals after
    the file is written, and recomputes each key from the listing it holds; had
    this mutated them, the key it recorded would be SiftMap's spelling while the
    next run computes the county's, and every changed row would ship again as
    new. (The first version did exactly that: 29 of 77 re-shipped on run two.)
    """
    out = []
    for l in listings:
        c = replace(l)
        c.raw, c.warnings = dict(l.raw), list(l.warnings)
        rec = l.siftmap
        if rec and rec.get("street") and not (
                re.match(r"^\d", l.street.strip()) and not re.match(r"^\d", rec["street"].strip())):
            # SiftMap's string, unit included, verbatim. EXCEPT when SiftMap holds the parcel under a
            # bare street name and the county gave a real house number (Venango 925 W First St,
            # parcel 16,012.-115..-000, is "Cowell Ave" in SiftMap): the house number is the better
            # address and the APN column still carries the parcel.
            c.street, c.unit = rec["street"], ""
            if rec.get("city"):
                c.city = rec["city"]
            if rec.get("zip"):
                c.zip = rec["zip"]
        out.append(c)
    return out


def changed(before: list, after: list) -> int:
    """How many addresses canonicalize actually changed."""
    return sum(1 for a, b in zip(before, after)
               if (a.street, a.unit, a.city, a.zip) != (b.street, b.unit, b.city, b.zip))
