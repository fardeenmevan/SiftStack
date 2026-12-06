"""Resolve a listing against SiftMap BY ADDRESS, for states whose sources publish no usable parcel.

New York is the case that needs it. A notice prints the town ("Somers", "Malta", "Alabama"),
SiftMap stores the postal city ("Katonah", "Ballston Spa", "Oakfield"); a notice omits the unit
SiftMap carries ("69 Corbin Hill Rd" is "# 12"); Queens prints "107-06 110th St" and SiftMap
"10706 110th St"; a notice names an alias ("97 Route 139 a/k/a 97 Primrose Street") and SiftMap holds
one of the two; and no notice carries an APN in the shape SiftMap stores. 127 corrections on
2026-12-02 were exactly these. ``siftmap_resolve`` is keyed on the parcel and cannot help; the
proven address matcher lives in ``sift_address_check`` (used by hand on the auction lists), so this
stage is that matcher, applied to every listing, with the alias and house-number variants a notice
produces tried in order.

What it does, and does NOT do:

* It attaches ``listing.siftmap`` (street, city, state, ZIP, APN, property type). ``canonicalize``
  then ships SiftMap's own spelling, and the writers fill the APN column from it.
* It NEVER changes ``listing.street`` / ``zip`` / ``city``. The ledger keys on those, and a ZIP
  filled in later would make a house shipped without one look new. The review gate
  (``smarty.unverified_reason``) reads ``listing.siftmap`` instead.
* A match is accepted only when ``sift_address_check`` accepts it (same house number, same street
  name, exact unit, and ZIP/city or COUNTY agreement) AND SiftMap's county equals the listing's.
  A miss is a miss: it is never guessed, and the listing keeps the notice's address.
* An unreachable SiftMap is not a miss. The stage probes first and skips itself with a loud note;
  a request that fails mid-run does not cache its miss. Misses are cached for one day only (SiftMap
  gains records), hits for good.
"""

import hashlib
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from foreclosure_listings import normalize, siftmap_resolve
from foreclosure_listings.siftmap_resolve import SiftCache, SiftMapError

logger = logging.getLogger(__name__)

WORKERS = 3
MISS_TTL_SECONDS = 24 * 3600
MAX_VARIANTS = 6
TIME_BUDGET_SECONDS = float(os.getenv("SIFTMAP_BUDGET_MINUTES", "25")) * 60


class AddressCache(SiftCache):
    """Same file format; a miss expires after a day instead of a week."""

    def get(self, key):
        rec = self.data.get(key)
        if rec is None:
            return None
        if not rec.get("ok") and time.time() - rec.get("at", 0) > MISS_TTL_SECONDS:
            return None
        return rec


def default_cache_path():
    from foreclosure_listings import writers
    return writers.STATE_ROOT / "siftmap_address_cache.json"


@dataclass
class AddressStats:
    candidates: int = 0
    looked_up: int = 0
    cached: int = 0
    matched: int = 0
    unmatched: int = 0
    land_dropped: int = 0
    errors: int = 0
    skipped: bool = False
    unavailable: bool = False
    by_route: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)


# ── the variants a notice produces ─────────────────────────────────────

_RANGE = re.compile(r"^(\d+)-(\d+)\s+(.+)$")


def _with_unit(street: str, unit: str) -> str:
    return f"{street} # {unit}" if unit else street


def variants(listing) -> list:
    """``[(label, street_with_unit, city, zip)]``, most likely first, capped and de-duplicated.

    The notice's own spelling goes first. Then the shapes SiftMap is known to store differently:
    a hyphenated house number joined (Queens) or taken as "first St # last" / first alone (a range),
    each alias street the notice printed ("a/k/a"), and the alias city with the street.
    """
    street, unit = listing.street.strip(), (listing.unit or "").strip()
    city, zip5 = (listing.city or "").strip(), normalize.zip5(listing.zip)
    raw = listing.raw or {}
    out = [("notice", _with_unit(street, unit), city, zip5)]

    m = _RANGE.match(street)
    if m:
        a, b, rest = m.groups()
        out.append(("joined number", _with_unit(f"{a}{b} {rest}", unit), city, zip5))
        if int(b) > int(a):
            out.append(("range: first # last", f"{a} {rest} # {b}", city, zip5))
            out.append(("range: first only", _with_unit(f"{a} {rest}", unit), city, zip5))
    for alias in raw.get("aliases") or []:
        alias = re.sub(r"\s+", " ", str(alias)).strip()
        if re.match(r"^\d", alias):
            out.append(("alias street", alias, city, zip5))
    alias_city = (raw.get("alias_city") or "").strip()
    if alias_city:
        out.append(("alias city", _with_unit(street, unit), alias_city, zip5))

    seen, uniq = set(), []
    for v in out:
        k = tuple(s.lower() for s in v[1:])
        if k not in seen:
            seen.add(k)
            uniq.append(v)
    return uniq[:MAX_VARIANTS]


def cache_key(listing) -> str:
    raw = listing.raw or {}
    sig = "|".join([(listing.state or "").upper(), normalize.clean_text(listing.county).upper(),
                    normalize.normalize_street(listing.street), (listing.unit or "").upper(),
                    normalize.zip5(listing.zip), (listing.city or "").upper(),
                    ";".join(map(str, raw.get("aliases") or [])), raw.get("alias_city") or ""])
    return hashlib.sha1(sig.encode("utf-8")).hexdigest()


# ── the live lookup (the one place that touches the network) ───────────

_fail_lock = threading.Lock()
_failures = 0


def _count_failures(sa):
    """``sa.ac`` turns every non-200 into "no candidates", which is indistinguishable from a real
    miss. Count the failures so a miss is only cached when nothing failed while it was established."""
    orig = sa.call

    def wrapped(path, method="GET", body=None):
        global _failures
        status, resp = orig(path, method, body)
        if status == 0 or status >= 500 or status in (401, 403, 429):
            with _fail_lock:
                _failures += 1
        return status, resp
    sa.call = wrapped
    return orig


def lookup_live(listing, sa=None):
    """``(record_or_None, route)``. Raises ``SiftMapError`` when SiftMap could not answer."""
    if sa is None:
        import sift_address_check as sa
    state, county = (listing.state or "").upper(), listing.county or ""
    if (listing.raw or {}).get("county_is_town"):
        # Connecticut: the county slot holds the property's TOWN (Fardeen's instruction), which is never a
        # county, so county agreement cannot be required. ZIP or city agreement still is (sift_address_check).
        county = ""
    with _fail_lock:
        before = _failures
    found, route = None, ""
    for label, street, city, zip5 in variants(listing):
        if not re.match(r"^\d", street):
            continue
        try:
            r = sa.match(street, city, state, zip5, "", county)
        except Exception as exc:
            raise SiftMapError(f"{type(exc).__name__}: {exc}") from exc
        if not r or not r[2]:
            continue
        _cand, ca, det, how = r
        if county and det.get("county") and sa.cty(det.get("county")) != sa.cty(county):
            continue                                # a different county is a different house
        if not plausible(street, city, zip5, ca):
            continue
        found = {"street": ca["street"], "city": ca["city"], "state": ca["state"], "zip": ca["postal_code"],
                 "apn": det.get("apn") or "",
                 "structure": det.get("property_type") or det.get("structure_type") or "",
                 "how": how, "via": label}
        route = label
        break
    with _fail_lock:
        failed = _failures > before
    if not found and failed:
        raise SiftMapError("SiftMap failed while this address was being checked")
    return found, route


def _digits(t: str) -> str:
    return re.sub(r"\D", "", t or "")


def plausible(query_street: str, query_city: str, query_zip: str, ca: dict) -> bool:
    """The checks ``sift_address_check`` does NOT make, each from a wrong match seen live on 2026-12-02.

    * LOCATION. County agreement alone let "41 Water St, Attica" match "41 Water St, Perry" (same
      county, different town). With a ZIP the notice must agree with SiftMap's ZIP or its city (the
      notice's own city or the alias city); with no ZIP the county check stands. A notice that prints
      a wrong ZIP therefore misses rather than guesses.
    * HOUSE NUMBER. "160-20 Union Tpke" matched 160-06 and "5-7 Main St" matched "5 W Main St". The
      candidate's number must equal the notice's with the hyphen removed, or be one end of a range.
    * NUMBERED STREETS. "W 142nd St" scored 0.8+ against "W 102nd St" in the fuzzy name match; every
      digit group in the street NAME must appear in the candidate.
    """
    cand_street = ca.get("street") or ""
    if query_zip:
        same_city = bool(query_city) and sa_toks(query_city) == sa_toks(ca.get("city"))
        if normalize.zip5(ca.get("postal_code")) != query_zip and not same_city:
            return False
    q_tok = (query_street.split() or [""])[0]
    c_tok = (cand_street.split() or [""])[0]
    m = _RANGE.match(query_street)
    ends = {m.group(1), m.group(2)} if m else set()
    if _digits(q_tok) != _digits(c_tok) and _digits(c_tok) not in ends:
        return False
    if m and _digits(c_tok) in ends and _digits(q_tok) != _digits(c_tok):
        # one end of a range: only when the street NAME is identical, so "5-7 Main St" cannot become "5 W Main St"
        if sa_name(query_street) != sa_name(cand_street):
            return False
    q_nums = set(re.findall(r"\d+", " ".join(query_street.split()[1:])))
    c_nums = set(re.findall(r"\d+", " ".join(cand_street.split()[1:])))
    return q_nums <= c_nums


def sa_toks(s):
    return re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper()).split()


_UNIT_TAIL = re.compile(r"\s+(?:#|UNIT|APT|STE)\s*#?\s*\S+$", re.I)


def sa_name(street: str) -> list:
    return sa_toks(_UNIT_TAIL.sub("", " ".join(street.split()[1:])))


def _probe(sa) -> str:
    """'' when SiftMap answers, else why not."""
    try:
        status, _ = sa.call("/properties/search-autocomplete/", "POST", {"search": "1 Main St, NY", "limit": 1})
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    return "" if status == 200 else f"HTTP {status}"


# ── the stage ──────────────────────────────────────────────────────────


def resolve(kept: list, *, state: str, cache: SiftCache, lookup=None, sa=None,
            budget: float = TIME_BUDGET_SECONDS):
    """Attach ``listing.siftmap`` to every addressed listing SiftMap can match.

    Returns ``(kept, dropped, stats)``. ``dropped`` holds land parcels only, as in ``siftmap_resolve``.
    """
    stats = AddressStats()
    cands = [l for l in kept if re.match(r"^\d", (l.street or "").strip())]
    stats.candidates = len(cands)
    if not cands:
        stats.skipped = True
        return list(kept), [], stats

    patched = None
    if lookup is None:
        if sa is None:
            import sift_address_check as sa
        try:
            why = _probe(sa)
        except Exception as exc:                          # a missing API key surfaces here
            why = f"{type(exc).__name__}: {exc}"
        if why:
            stats.unavailable = stats.skipped = True
            stats.notes.append(f"SiftMap did not answer ({why}); addresses ship as the notices print them "
                               f"and are checked on a later run")
            return list(kept), [], stats
        patched = _count_failures(sa)
        lookup = lambda l: lookup_live(l, sa)          # noqa: E731

    deadline = time.monotonic() + budget
    results = {}

    def one(l):
        ck = cache_key(l)
        rec = cache.get(ck)
        if rec is not None:
            return l, "cached", (rec["result"] if rec["ok"] else None), rec.get("route", "")
        if time.monotonic() > deadline:
            return l, "error", "the lookup budget ran out", ""
        try:
            found, route = lookup(l)
        except SiftMapError as exc:
            return l, "error", str(exc), ""
        return l, "live", found, route

    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            for n, (l, how, result, route) in enumerate(pool.map(one, cands), start=1):
                if n % 50 == 0:
                    logger.info("siftmap address: %d of %d checked", n, len(cands))
                    cache.save()
                if how == "error":
                    stats.errors += 1
                    if not stats.notes:
                        stats.notes.append(f"SiftMap address check incomplete ({result}); unchecked "
                                           f"addresses ship as printed and are retried next run")
                    continue
                if how == "cached":
                    stats.cached += 1
                else:
                    stats.looked_up += 1
                    cache.put(cache_key(l), bool(result), result)
                    cache.data[cache_key(l)]["route"] = route
                results[id(l)] = (result, route)
    finally:
        if patched is not None:
            sa.call = patched
        cache.save()
    stats.unavailable = stats.errors > 0

    out, dropped = [], []
    for l in kept:
        if id(l) not in results:
            if re.match(r"^\d", (l.street or "").strip()):
                l.raw["siftmap_status"] = "unchecked"
            out.append(l)
            continue
        rec, route = results[id(l)]
        if not rec:
            stats.unmatched += 1
            l.raw["siftmap_status"] = "unmatched"
            out.append(l)
            continue
        stats.matched += 1
        stats.by_route[route or "notice"] = stats.by_route.get(route or "notice", 0) + 1
        l.raw["siftmap_status"], l.raw["siftmap_via"] = "matched", route
        if siftmap_resolve.is_land(rec.get("structure")):
            l.filter_reason = f"land parcel per SiftMap ({rec['structure']}); not marketed"
            dropped.append(l)
            stats.land_dropped += 1
            continue
        l.siftmap = rec
        out.append(l)
    return out, dropped, stats
