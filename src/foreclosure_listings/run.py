"""Run the foreclosure listing pull. Local, manual, one state at a time.

    python src/foreclosure_listings/run.py --doctor
    python src/foreclosure_listings/run.py --state AL
    python src/foreclosure_listings/run.py --state AL --sources halliday_watkins
    python src/foreclosure_listings/run.py --state AL --replay 2026-09-22

Exit codes
    0  every enabled source ran and produced data
    1  a source failed or came back empty; partial output was still written
    2  misconfiguration caught before any work
    3  blocked by anti-bot or egress -- no retry fixes this
    4  integrity failure; do not trust the output file

Precedence is 2 > 4 > 3 > 1 > 0. Integrity outranks blocked because a wrong
CSV is more dangerous than a missing one: a blocked source is visibly absent,
a corrupted file gets skip traced.

The doctrine this file is built around, learned the expensive way elsewhere in
this repo: **a source that returns nothing has failed.** There is deliberately
no inference that a page which loaded must therefore have been read. The TN
scrape reported thirteen consecutive dead runs as healthy over nineteen days
on exactly that reasoning.
"""

import argparse
import dataclasses
import threading
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

# Run as a script from the repo root: put src/ on the path the way every other
# entry point in this project does.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from foreclosure_listings import (  # noqa: E402
    dedupe,
    external_seen,
    ledger as ledger_mod,
    normalize,
    registry,
    siftmap_address as siftaddr_mod,
    siftmap_resolve as siftmap_mod,
    smarty as smarty_mod,
    snapshots,
    transports,
    writers,
)
from foreclosure_listings.models import (  # noqa: E402
    FetchContext,
    ParseContext,
    RunResult,
    SourceBlocked,
    SourceFetchError,
    SourceResult,
)

logger = logging.getLogger("foreclosure_listings")

DEFAULT_LEAD_DAYS = 7

# A source whose rows fail to parse this often has almost certainly changed
# shape in a way the header diff did not catch.
MAX_REJECT_RATE = 0.15

# Rolling floor, against the trailing median of recent successful runs. A
# static floor catches a collapse; this catches slow decay -- a county quietly
# dropping out of a 299-row pull.
ROLLING_WARN = 0.60
ROLLING_FAIL = 0.35
ROLLING_MIN_HISTORY = 3


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


# ── integrity ──────────────────────────────────────────────────────────


def _assess(spec, outcome, history) -> tuple:
    """Judge one source's parse. Returns ``(status, detail, warnings, integrity)``.

    ``integrity`` failures are a different class from source failures: they
    mean the pipeline's own bookkeeping did not add up, so the output file is
    suspect rather than merely incomplete.
    """
    warnings, integrity = list(outcome.notes), []

    # A shape failure stops the parser before it builds anything, on purpose:
    # once the table has moved, every value read out of it is suspect. So the
    # accounting identity cannot balance and is not meaningful here -- checking
    # it anyway reports a bookkeeping fault on top of the real, better-stated
    # reason, and escalates the exit code from "a source failed" to "do not
    # trust the output".
    if outcome.shape_errors:
        return "failed", "; ".join(outcome.shape_errors), warnings, integrity

    if not outcome.balanced:
        integrity.append(
            f"{spec.key}: row accounting did not balance -- saw {outcome.rows_seen}, "
            f"accounted for {len(outcome.listings)} kept + {len(outcome.rejects)} rejected "
            f"+ {len(outcome.filtered)} filtered. A row went missing."
        )

    # Zero rows from the source is a failure. Zero rows *surviving the date
    # window* is not -- that is a legitimately quiet fortnight, and the
    # filtered file proves the source was read.
    if outcome.rows_seen == 0 and spec.may_be_empty:
        warnings.append("no sales are scheduled in the calendar window (the calendar "
                        "itself was read and has day cells, so this is a quiet county, "
                        "not a broken page)")
        return "ok", "", warnings, integrity
    if outcome.rows_seen == 0:
        return "empty", "source returned no rows at all", warnings, integrity

    if outcome.declared_total is not None:
        collected = outcome.rows_seen
        if collected < outcome.declared_total:
            return "failed", (
                f"the site declared {outcome.declared_total} rows but only "
                f"{collected} were collected -- pagination stopped early"
            ), warnings, integrity

    # The reject rate is a shape alarm: it asks "has this table changed under
    # us". A duplicate the source itself published twice is not that. LOGS
    # publishes one row per scheduling event, so a postponed sale legitimately
    # appears as both its old record and its new one, and counting those as
    # parse failures put a healthy source 25% over the ceiling.
    unreadable = [r for r in outcome.rejects if r.reason_code != "DUP_WITHIN_SOURCE"]
    collapsed = len(outcome.rejects) - len(unreadable)
    if collapsed:
        warnings.append(f"{collapsed} duplicate row(s) collapsed within the source")

    if outcome.rows_seen:
        rate = len(unreadable) / outcome.rows_seen
        if rate > MAX_REJECT_RATE:
            return "failed", (
                f"{len(unreadable)} of {outcome.rows_seen} rows ({rate:.0%}) "
                f"failed to parse, over the {MAX_REJECT_RATE:.0%} ceiling"
            ), warnings, integrity

    if spec.calibrated and outcome.rows_seen < spec.expected_min_rows:
        return "failed", (
            f"{outcome.rows_seen} rows is under the floor of "
            f"{spec.expected_min_rows}"
        ), warnings, integrity

    if spec.expected_max_rows and outcome.rows_seen > spec.expected_max_rows:
        warnings.append(
            f"{outcome.rows_seen} rows is over the expected ceiling of "
            f"{spec.expected_max_rows} -- check the state filter still applies"
        )

    if len(history) >= ROLLING_MIN_HISTORY:
        median = sorted(history)[len(history) // 2]
        if median:
            ratio = outcome.rows_seen / median
            if ratio < ROLLING_FAIL:
                return "failed", (
                    f"{outcome.rows_seen} rows is {ratio:.0%} of the recent "
                    f"median of {median} -- the source is decaying or broken"
                ), warnings, integrity
            if ratio < ROLLING_WARN:
                warnings.append(
                    f"{outcome.rows_seen} rows is {ratio:.0%} of the recent "
                    f"median of {median}"
                )

    if not spec.calibrated:
        warnings.append("row-count floor not yet calibrated (needs three clean runs)")

    return "ok", "", warnings, integrity


# ── one source ─────────────────────────────────────────────────────────


def _run_source(spec, ctx, out_dir, *, replay: str = "", dry_run: bool = False):
    """Fetch (or replay), parse, judge, write. Never raises for a site problem."""
    result = SourceResult(key=spec.key, name=spec.name)
    started = time.monotonic()

    try:
        adapter = registry.load_adapter(spec)
    except Exception as exc:
        result.status = "failed"
        result.detail = f"adapter would not import: {type(exc).__name__}: {exc}"
        result.seconds = time.monotonic() - started
        return result, None, []

    try:
        if replay:
            docs = snapshots.load_run(
                writers.SNAPSHOT_ROOT, spec.state, spec.key, replay
            )
            if not docs:
                result.status = "failed"
                result.detail = f"no snapshots saved for {replay}"
                result.seconds = time.monotonic() - started
                return result, None, []
            logger.info("%s: replaying %d saved document(s) from %s",
                        spec.key, len(docs), replay)
        else:
            docs = adapter.fetch(ctx)
            for doc in docs:
                snapshots.write(doc, writers.SNAPSHOT_ROOT, spec.state, ctx.run_date)
            snapshots.write_manifest(
                docs, writers.SNAPSHOT_ROOT, spec.state, spec.key, ctx.run_date
            )
            snapshots.prune(writers.SNAPSHOT_ROOT, spec.state, spec.key)
    except SourceBlocked as exc:
        result.status = "blocked"
        result.detail = str(exc)
        result.seconds = time.monotonic() - started
        return result, None, []
    except SourceFetchError as exc:
        result.status = "failed"
        result.detail = str(exc)
        result.seconds = time.monotonic() - started
        return result, None, []
    except Exception as exc:
        logger.exception("%s: unexpected error in fetch()", spec.key)
        result.status = "failed"
        result.detail = f"unexpected {type(exc).__name__} in fetch(): {exc}"
        result.seconds = time.monotonic() - started
        return result, None, []

    # parse() is contractually not allowed to raise, so a raise here is an
    # adapter bug and is reported as one rather than swallowed as a site issue.
    pctx = ParseContext(state=ctx.state, run_date=ctx.run_date,
                        window_start=ctx.window_start)
    try:
        outcome = adapter.parse(docs, pctx)
    except Exception as exc:
        logger.exception("%s: parse() raised, which it must not", spec.key)
        result.status = "failed"
        result.detail = f"parse() raised {type(exc).__name__}: {exc}"
        result.seconds = time.monotonic() - started
        return result, None, []

    history = writers.read_run_log(spec.state, spec.key)
    status, detail, warnings, integrity = _assess(spec, outcome, history)

    result.status = status
    result.detail = detail
    result.warnings = warnings
    result.rows_seen = outcome.rows_seen
    result.listings = len(outcome.listings)
    result.rejects = len(outcome.rejects)
    result.filtered = len(outcome.filtered)
    result.seconds = time.monotonic() - started

    if not dry_run:
        path = writers.write_source_csv(outcome.listings, out_dir, spec.key)
        result.csv_path = str(path)

    return result, outcome, integrity


# ── the deliverable ────────────────────────────────────────────────────


def already_shipped_ids(listings, book, today) -> set:
    """ids of listings the ledger already holds with the same sale date (it would suppress them).

    Read-only. A listing with no street, or one the ledger would call new, moved or reopened, is
    never in the set, so the worst a wrong answer here can do is cost one SiftMap lookup.
    """
    return {id(l) for l in listings
            if (l.street or "").strip() and book.classify(l, today=today).kind == ledger_mod.KNOWN}


def restore_order(original, checked, set_aside_ids) -> list:
    """``checked`` (what survived the SiftMap stages) plus the set-aside listings, in ``original``'s
    order: the ledger relies on listings arriving sorted by sale date."""
    alive = {id(l) for l in checked} | set(set_aside_ids)
    return [l for l in original if id(l) in alive]


def _build_deliverable(result, kept, specs, out_dir, *, state, run_date, today,
                       reemit_rescheduled=True, verify_all=False, extra_filtered=None, refreshed=None):
    """SiftMap parcel check -> Smarty -> merge -> ledger -> the skip-trace CSV.

    ``extra_filtered`` receives the listings the SiftMap parcel check drops
    (land, or a street-less parcel it cannot resolve), so they reach
    ``_filtered.csv`` with their reason instead of vanishing.

    Order matters and is deliberate. Smarty runs after the per-source date
    filter so nothing is paid for that was never going to ship, and before the
    merge because the merge key needs a ZIP that three of the six sources do
    not publish. The ledger runs last, and is committed only once the file is
    on disk and has passed its own read-back.
    """
    trust = {s.key: s.trust for s in specs}
    common = {s.key: s.common_url for s in specs}

    # Parcel check first: it removes land and street-less rows, so nothing below
    # (Smarty, the merge key, the ledger) ever sees a listing with no street. A
    # state whose listings carry no parcel number skips it entirely.
    #
    # Houses the ledger already holds with the same sale date are set aside first: they cannot
    # ship, so spending a SiftMap lookup on them is pure waste (a normal day was re-checking the
    # whole sale calendar to find a handful of new properties). They still flow through the merge
    # and the ledger as before and are suppressed there. Only a listing whose own key is KNOWN is
    # set aside; anything the ledger would call new, moved or reopened is looked up as always, so
    # a disagreement between this check and the later one can only cost a lookup, never a row.
    book = ledger_mod.Ledger(ledger_mod.default_path())
    known_ids = set() if verify_all else already_shipped_ids(kept, book, today)
    if known_ids:
        logger.info("siftmap: %d of %d listings already shipped (same sale date), not looked up again",
                    len(known_ids), len(kept))
    original = list(kept)
    kept = [l for l in kept if id(l) not in known_ids]

    sift_cache = siftmap_mod.SiftCache(siftmap_mod.default_cache_path())
    kept, dropped, sift = siftmap_mod.resolve(kept, state=state, cache=sift_cache)
    if extra_filtered is not None:
        extra_filtered.extend(dropped)
    if not sift.skipped:
        logger.info("siftmap: %d parcels (%d live, %d cached), %d matched, %d land dropped, "
                    "%d street-less resolved, %d street-less dropped, %d errors",
                    sift.candidates, sift.looked_up, sift.cached, sift.matched,
                    sift.land_dropped, sift.filled, sift.unresolved_dropped, sift.errors)
    if sift.unavailable:
        logger.error("siftmap: %s", sift.notes[0] if sift.notes else "SiftMap unreachable")

    # Address-keyed SiftMap check, for states whose notices carry no parcel in SiftMap's shape (NY).
    # Attaches the postal city, ZIP, unit, APN and SiftMap's own street; it never edits the fields
    # the ledger keys on.
    addr_stats = siftaddr_mod.AddressStats(skipped=True)
    if registry.siftmap_address(state):
        kept, addr_dropped, addr_stats = siftaddr_mod.resolve(
            kept, state=state, cache=siftaddr_mod.AddressCache(siftaddr_mod.default_cache_path()))
        if extra_filtered is not None:
            extra_filtered.extend(addr_dropped)
        if not addr_stats.skipped:
            logger.info("siftmap address: %d checked (%d live, %d cached), %d matched %s, %d unmatched, "
                        "%d land dropped, %d errors", addr_stats.candidates, addr_stats.looked_up,
                        addr_stats.cached, addr_stats.matched, addr_stats.by_route, addr_stats.unmatched,
                        addr_stats.land_dropped, addr_stats.errors)
        if addr_stats.notes:
            logger.error("siftmap address: %s", addr_stats.notes[0])

    # Put the set-aside listings back in their original order (the ledger relies on sale-date order).
    if known_ids:
        kept = restore_order(original, kept, known_ids)

    cache = smarty_mod.SmartyCache(smarty_mod.default_cache_path())
    stats = smarty_mod.resolve(kept, cache=cache, state=state,
                               only_incomplete=not verify_all)
    if stats.skipped_no_credentials:
        logger.warning("%s", stats.notes[0] if stats.notes else "Smarty not configured")
    else:
        logger.info("smarty: %d billed, %d from cache, %d already complete, "
                    "%d resolved, %d unverified",
                    stats.attempted, stats.cached, stats.already_complete,
                    stats.resolved, stats.unverified)

    # Standardize every street that ships, whatever path it took to get here.
    # Smarty already returns the USPS delivery line, so for a verified row this
    # is a no-op; for a row the gate or a Smarty miss left alone it is the only
    # thing standing between the deliverable and eight publishers' house
    # styles. It runs BEFORE the merge so the richest-wins comparison is made
    # between equivalent spellings, and it cannot move a ledger key because
    # normalize_street collapses the same variants (asserted in the tests).
    restyled = 0
    for listing in kept:
        fixed = normalize.standardize_street(listing.street)
        if fixed and fixed != listing.street:
            listing.street = fixed
            restyled += 1
    logger.info("standardized %d of %d street lines", restyled, len(kept))

    merged, merge_map = dedupe.merge(kept, trust)
    logger.info("merge: %d listings -> %d properties (%d groups merged)",
                len(kept), len(merged), len(merge_map))

    # Anything Smarty could not stand behind ships anyway, flagged at the top
    # of the file with its reason, for the operator to correct in place.
    unverified = {}
    for listing in merged:
        reason = smarty_mod.unverified_reason(listing)
        if reason:
            unverified[id(listing)] = reason

    # What auction.com / Xome / ROUP already delivered through the Auction-Pipeline.
    external = external_seen.load(state)
    to_ship, lstats, verdicts = ledger_mod.apply(
        book, merged, today=today, run_date=run_date,
        reemit_rescheduled=reemit_rescheduled, unverified=unverified,
        external=external,
    )

    # The address that ships is SiftMap's, where the parcel matched. Done here,
    # after the ledger has decided, so the keys it recorded stay the county's.
    # Copies, not the ledger's own objects: the commit below recomputes keys from
    # the originals, and they must stay the county's spelling.
    shipped = siftmap_mod.canonicalize(to_ship)
    canonical = siftmap_mod.changed(to_ship, shipped)
    # Review flags are keyed by object id, so they follow the copies.
    ship_flags = {id(c): unverified[id(o)] for o, c in zip(to_ship, shipped)
                  if id(o) in unverified}

    path = writers.write_skiptrace_csv(shipped, out_dir, state, run_date, common,
                                       flags=ship_flags)

    # The same rows again, into the all-states folder, so the team uploads one
    # file a day instead of one per state. Before the ledger commit, like the
    # state file: if this fails nothing is recorded as shipped and the next
    # run offers these rows again.
    combined = writers.append_combined(
        writers.skiptrace_rows(shipped, state, common, flags=ship_flags), run_date)

    # Only now, with the file written and read back clean, is anything recorded
    # as handled.
    ledger_mod.commit(book, verdicts, run_date=run_date)
    book.prune(today)
    book.save(run_date)

    writers.write_suppressed(lstats.suppressed, out_dir)
    writers.write_updates(lstats.updates, out_dir)
    writers.write_merge_map(merge_map, out_dir)

    result.deliverable = {
        "skiptrace_csv": str(path),
        "listings_in": len(kept),
        "properties": len(merged),
        "merged_groups": len(merge_map),
        "new": lstats.new,
        "reopened": lstats.reopened,
        "known": lstats.known,
        "rescheduled": lstats.rescheduled,
        "second_events": lstats.second_events,
        "external": lstats.external,
        "external_loaded": dict(external.loaded),
        "external_problems": list(external.problems),
        "flagged": lstats.flagged,
        "shipped": len(to_ship),
        "ledger_entries": len(book.entries),
        "combined": combined,
        "siftmap_address": {"candidates": addr_stats.candidates, "looked_up": addr_stats.looked_up,
                            "cached": addr_stats.cached, "matched": addr_stats.matched,
                            "unmatched": addr_stats.unmatched, "land_dropped": addr_stats.land_dropped,
                            "errors": addr_stats.errors, "skipped": addr_stats.skipped,
                            "unavailable": addr_stats.unavailable, "by_route": addr_stats.by_route,
                            "notes": addr_stats.notes},
        "siftmap": {"candidates": sift.candidates, "looked_up": sift.looked_up,
                    "cached": sift.cached, "matched": sift.matched,
                    "land_dropped": sift.land_dropped, "filled": sift.filled,
                    "unresolved_dropped": sift.unresolved_dropped, "held": sift.held,
                    "unmatched_kept": sift.unmatched_kept,
                    "house_number_differs": sift.house_number_differs,
                    "errors": sift.errors, "skipped": sift.skipped,
                    "unavailable": sift.unavailable, "canonical": canonical,
                    "notes": sift.notes},
        "smarty": {"resolved": stats.resolved, "cached": stats.cached,
                   "billed": stats.attempted,
                   "already_complete": stats.already_complete,
                   "unverified": stats.unverified,
                   "no_credentials": stats.skipped_no_credentials,
                   "notes": stats.notes},
    }
    for sr in result.sources:
        if refreshed is None or sr.key in refreshed:     # a partial re-run leaves the others' counts alone
            sr.new_listings = sum(1 for l in to_ship if sr.key in (l.source or ""))
    return path


class RefusalBreaker:
    """Circuit breaker for a parallel fetch.

    The first source the site refuses (403, 429, a challenge page: status "blocked") stops every
    source that has not STARTED yet. Retrying dozens more counties against a platform that just
    said no only lengthens the block, and a blocked IP is the one failure no retry fixes. Sources
    already running finish on their own; the skipped ones are reported as blocked (exit 3), never
    reach the ledger, and are offered again on the next run.
    """

    def __init__(self):
        self._event = threading.Event()

    @property
    def tripped(self) -> bool:
        return self._event.is_set()

    def skipped(self, spec):
        """The ``(result, outcome, integrity)`` triple for a source that must not start, or None."""
        if not self.tripped:
            return None
        return SourceResult(
            key=spec.key, name=spec.name, status="blocked",
            detail="not attempted: another source was refused by the site, so the run stopped "
                   "sending requests (circuit breaker)"), None, []

    def record(self, key: str, result) -> None:
        if result.status == "blocked":
            if not self.tripped:
                logger.error("%s was refused by the site; no further sources will be started", key)
            self._event.set()


# ── the run ────────────────────────────────────────────────────────────


# Per-state default for --workers. Only states whose parallel fetch has been measured
# against a serial run (same rows, no throttling) get more than one.
DEFAULT_WORKERS = {"FL": 4, "OH": 4, "PA": 4}   # PA: the shared Bid4Assets domain stays capped by RATE_LIMITS, the rest are separate hosts


def run(state: str, *, sources: str = "", lead_days: int = DEFAULT_LEAD_DAYS,
        dry_run: bool = False, replay: str = "", use_proxy: bool = False,
        max_pages: int = 50, reemit_rescheduled: bool = True,
        verify_all: bool = False, workers: int = 1) -> RunResult:
    run_date = replay or config.run_date()
    today = datetime.strptime(config.run_date(), "%Y-%m-%d").date()
    window_start = today + timedelta(days=lead_days)

    result = RunResult(state=state.upper(), run_date=run_date,
                       started=datetime.now().isoformat(timespec="seconds"))

    try:
        specs = registry.select(registry.load_state_pack(state), sources)
    except ValueError as exc:
        result.config_error = str(exc)
        result.finished = datetime.now().isoformat(timespec="seconds")
        return result

    active = [s for s in specs if s.enabled]
    if not active:
        result.config_error = (
            "no enabled sources selected -- "
            + "; ".join(f"{s.key}: {s.blocked_reason or 'disabled'}" for s in specs)
        )
        result.finished = datetime.now().isoformat(timespec="seconds")
        return result

    proxy_url = ""
    if use_proxy:
        from proxy_resolver import describe, resolve_proxy_url
        proxy_url = resolve_proxy_url(f"{state.lower()}{run_date.replace('-', '')}") or ""
        logger.info("egress: %s", describe())

    # One limiter for the whole run, shared by every worker's transport: it bounds the AGGREGATE
    # request rate to any platform the state pack names, whatever the worker count is.
    limiter = transports.DomainLimiter(registry.rate_limits(state))
    ctx = FetchContext(
        state=state.upper(), run_date=run_date, window_start=window_start,
        snapshot_dir=writers.SNAPSHOT_ROOT,
        http=transports.HttpTransport(proxy_url=proxy_url, limiter=limiter),
        scrapfly=None, playwright=None, max_pages=max_pages, logger=logger,
    )
    if config.SCRAPFLY_KEY:
        try:
            ctx.scrapfly = transports.ScrapflyTransport()
        except Exception as exc:
            logger.warning("scrapfly escalation unavailable: %s", exc)

    if any(s.transport == "playwright" for s in active):
        ctx.playwright = transports.PlaywrightTransport(proxy_url=proxy_url)

    out_dir = writers.run_dir(state, run_date)
    # --sources re-runs SOME sources into today's folder: keep the others' files and merge into
    # the earlier summary instead of wiping the folder (a full-state run still starts clean).
    partial = bool(sources) and not dry_run
    prior = None
    if not dry_run:
        if partial:
            # A folder an earlier attempt marked _INCOMPLETE is the one to merge into.
            marked = writers.run_dir(state, run_date, complete=False)
            plain = writers.run_dir(state, run_date, complete=True)
            prior = writers.load_prior(marked if marked.exists() else plain)
        out_dir = writers.prepare_run_dir(state, run_date, [s.key for s in specs], partial=partial)
    result.out_dir = str(out_dir)

    logger.info("%s: %d source(s), sales on or after %s (lead %d days)",
                writers.state_name(state), len(active), window_start, lead_days)

    all_rejects, all_filtered, kept = [], [], []
    committable = []     # (spec, outcome) for sources that ran ok; see commit_run below

    # Optional parallel fetch. Each source gets its OWN HttpTransport (own session,
    # own cookies, own pacing clock): the RealAuction sites are stateful (preview a
    # date, then load it on the same cookies) and a shared session would cross the
    # streams. Sources that need the shared browser run serially, after. Results are
    # collected here and then consumed in spec order below, so the summary, the
    # ledger and every file are identical to a serial run.
    prefetched = {}
    if workers > 1:
        pool_specs = [sp for sp in specs if sp.enabled and sp.transport != "playwright"]

        breaker = RefusalBreaker()

        def _worker(sp):
            skipped = breaker.skipped(sp)
            if skipped is not None:
                return sp.key, skipped
            sctx = dataclasses.replace(
                ctx, http=transports.HttpTransport(proxy_url=proxy_url, limiter=limiter))
            logger.info("-> %s", sp.name)
            res = _run_source(sp, sctx, out_dir, replay=replay, dry_run=dry_run)
            breaker.record(sp.key, res[0])
            return sp.key, res

        logger.info("fetching %d source(s), %d at a time", len(pool_specs), workers)
        with ThreadPoolExecutor(workers) as pool:
            for key, res in pool.map(_worker, pool_specs):
                prefetched[key] = res

    for spec in specs:
        if not spec.enabled:
            result.sources.append(SourceResult(
                key=spec.key, name=spec.name, status="skipped",
                detail=spec.blocked_reason or "disabled",
            ))
            continue

        if spec.key in prefetched:
            sr, outcome, integrity = prefetched[spec.key]
        else:
            logger.info("-> %s", spec.name)
            sr, outcome, integrity = _run_source(
                spec, ctx, out_dir, replay=replay, dry_run=dry_run
            )
        result.sources.append(sr)
        result.integrity_errors.extend(integrity)
        if outcome is not None:
            all_rejects.extend(outcome.rejects)
            all_filtered.extend(outcome.filtered)
            # A failed source's rows never reach the deliverable OR the ledger,
            # so they are re-offered next run rather than being remembered as
            # handled. Same discipline as ftm_runner's _revert_seen.
            if sr.status == "ok":
                kept.extend(outcome.listings)
                committable.append((spec, outcome))

        level = logging.INFO if sr.ok else logging.ERROR
        logger.log(level, "   %s: %s  %d rows -> %d kept, %d rejected, %d filtered  %s",
                   spec.key, sr.status.upper(), sr.rows_seen, sr.listings,
                   sr.rejects, sr.filtered, sr.detail)

    result.finished = datetime.now().isoformat(timespec="seconds")

    if dry_run:
        return result

    retried = {s.key for s in result.sources}
    if partial and prior and prior.get("manifest"):
        # The folder's verdict (and so its name) must describe every source, not just these.
        fields = set(SourceResult.__dataclass_fields__)
        old_sources = [SourceResult(**{k: v for k, v in s.items() if k in fields})
                       for s in prior["manifest"].get("sources", [])]
        mine = {s.key: s for s in result.sources}
        result.sources = ([mine.get(s.key, s) for s in old_sources]
                          + [s for s in result.sources if s.key not in {o.key for o in old_sources}])

    # An incomplete run says so in the folder name, so a partial pull is
    # obvious in a file browser without opening anything.
    if not result.complete:
        final = writers.run_dir(state, run_date, complete=False)
        try:
            if out_dir.exists() and not final.exists():
                out_dir.rename(final)   # prepare_run_dir guarantees final is free
                out_dir = final
                result.out_dir = str(final)
        except OSError as exc:
            logger.warning("could not mark the run folder incomplete: %s", exc)

    try:
        _build_deliverable(result, kept, specs, out_dir, state=state.upper(),
                           run_date=run_date, today=today,
                           reemit_rescheduled=reemit_rescheduled,
                           verify_all=verify_all, extra_filtered=all_filtered,
                           refreshed=retried if partial else None)
    except writers.SkipTraceCheckFailed as exc:
        result.integrity_errors.append(str(exc))
    except Exception as exc:
        logger.exception("building the skip-trace file failed")
        result.integrity_errors.append(f"skip-trace build failed: {exc}")

    # A source may keep state that must only advance when the run really
    # shipped (New York's publication history, review queue and fetch cursor).
    # The hook runs here, after the deliverable was written and checked, so a
    # failed run leaves that state untouched, same discipline as the ledger.
    if not result.integrity_errors and not replay:
        for spec, outcome in committable:
            try:
                adapter = registry.load_adapter(spec)
                hook = getattr(adapter, "commit_run", None)
                if callable(hook):
                    for p in hook(outcome, run_date=run_date, out_dir=out_dir) or []:
                        logger.info("%s: wrote %s", spec.key, p)
            except Exception as exc:
                logger.exception("%s: commit_run failed", spec.key)
                result.sources[[s.key for s in result.sources].index(spec.key)].warnings.append(
                    f"commit_run failed: {exc}")

    writers.write_rejects(all_rejects, out_dir)
    writers.write_filtered(all_filtered, out_dir, window_start)
    if partial and prior:
        writers.merge_partial(result, out_dir, prior, retried)
    writers.write_manifest(result, out_dir)
    writers.write_summary(result, out_dir, lead_days=lead_days, window_start=window_start)
    writers.append_runs_index(result)
    writers.append_run_log(result)
    return result


# ── doctor ─────────────────────────────────────────────────────────────


def doctor(state: str = "") -> int:
    """Check wiring without scraping anything."""
    print("foreclosure_listings doctor")
    print("=" * 62)
    problems = []

    states = registry.available_states()
    print(f"state packs        : {', '.join(states) or 'NONE'}")
    if not states:
        problems.append("no state packs found under states/")

    for code in ([state.upper()] if state else states):
        try:
            specs = registry.load_state_pack(code)
        except ValueError as exc:
            problems.append(str(exc))
            continue
        on = [s for s in specs if s.enabled]
        print(f"\n{writers.state_name(code)} ({code}): {len(on)} of {len(specs)} sources enabled")
        for s in specs:
            if not s.enabled:
                print(f"  -  {s.key:22s} off  -- {s.blocked_reason}")
                continue
            try:
                registry.load_adapter(s)
            except Exception as exc:
                print(f"  X  {s.key:22s} adapter error: {exc}")
                problems.append(f"{code}/{s.key}: {exc}")
                continue
            floor = s.expected_min_rows if s.calibrated else "uncalibrated"
            print(f"  ok {s.key:22s} {s.transport:10s} floor={floor}")

    print("\ncredentials")
    creds = [
        ("SMARTY_AUTH_ID", config.SMARTY_AUTH_ID, "ZIP and county completion"),
        ("SMARTY_AUTH_TOKEN", config.SMARTY_AUTH_TOKEN, ""),
        ("SCRAPFLY_KEY", config.SCRAPFLY_KEY, "escalation for gated sources"),
        ("CAPTCHA_API_KEY", config.CAPTCHA_API_KEY, "public notice portal, if gated"),
        ("ANTHROPIC_API_KEY", os.getenv("ANTHROPIC_API_KEY", ""), "free-text notice parsing"),
    ]
    for name, value, why in creds:
        mark = "ok" if value else "--"
        note = f"  ({why})" if why else ""
        print(f"  {mark} {name}{note}")

    print("\npaths")
    print(f"  output   : {writers.ROOT}")
    print(f"  snapshots: {writers.SNAPSHOT_ROOT}")
    print(f"  state    : {config.STATE_DIR}")

    try:
        import requests  # noqa: F401
        from bs4 import BeautifulSoup  # noqa: F401
        print("\ndependencies       : requests ok, beautifulsoup4 ok")
    except ImportError as exc:
        problems.append(f"missing dependency: {exc}")
        print(f"\ndependencies       : MISSING -- {exc}")

    print("=" * 62)
    if problems:
        print(f"{len(problems)} problem(s):")
        for p in problems:
            print(f"  ! {p}")
        return 2
    print("no problems found")
    return 0


def refresh_powerbi(state: str, sources: str = "") -> int:
    """Re-read the cached Power BI key for every source that has one."""
    try:
        specs = registry.select(registry.load_state_pack(state), sources)
    except ValueError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    run_date = config.run_date()
    done = 0
    for spec in specs:
        # A source that is off until its key exists (Illinois LOGS) must still be refreshable,
        # so an explicit --sources list overrides the enabled flag. With no list, off stays off.
        if not spec.enabled and not sources:
            continue
        mod = registry.load_adapter(spec)
        refresh = getattr(mod, "refresh_embed", None)
        if refresh is None:
            continue
        try:
            key = refresh(run_date)
        except Exception as exc:
            print(f"{spec.key}: FAILED -- {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(f"{spec.key}: cached key {key} ({run_date})")
        done += 1
    if not done:
        print(f"no source in {state.upper()} reads a Power BI report", file=sys.stderr)
        return 2
    return 0


# ── CLI ────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="foreclosure_listings",
        description="Pull foreclosure sale listings for one state.",
    )
    p.add_argument("--state", action="append", default=None,
                   help="state code; repeat it or give a comma list (AL,TN), "
                        "or 'all' (default AL)")
    p.add_argument("--sources", default="",
                   help="comma-separated source keys; default is every enabled source")
    p.add_argument("--lead-days", type=int, default=DEFAULT_LEAD_DAYS,
                   help=f"keep sales at least this many days out (default {DEFAULT_LEAD_DAYS})")
    p.add_argument("--replay", default="",
                   help="re-parse a previous run's saved snapshots, e.g. 2026-09-22")
    p.add_argument("--dry-run", action="store_true",
                   help="fetch and parse, print the summary, write no CSVs")
    p.add_argument("--proxy", action="store_true",
                   help="route fetches through the configured proxy")
    p.add_argument("--workers", type=int, default=0,
                   help="fetch this many sources at once. Default 0 = automatic: 4 for "
                        "Florida (47 independent county sites; 4 at a time measured 24 min "
                        "against 92 serial, identical rows, no throttling) and 1 for every "
                        "other state. Each source keeps its own session; browser sources "
                        "stay serial. Pass 1 to force one at a time")
    p.add_argument("--max-pages", type=int, default=50,
                   help="runaway guard on pagination loops (default 50)")
    p.add_argument("--skip-rescheduled", action="store_true",
                   help="do not ship properties whose sale date changed "
                        "(by default a new sale date ships as a new listing)")
    p.add_argument("--verify-all", action="store_true",
                   help="send every row to Smarty, not just those missing a ZIP "
                        "or county; costs credits but adds the county cross-check")
    p.add_argument("--refresh-powerbi", action="store_true",
                   help="open a visible browser to re-read each Power BI report key "
                        "for --state (needed when logs.com's Cloudflare challenge "
                        "blocks the page and the cached key has gone stale)")
    p.add_argument("--doctor", action="store_true", help="check wiring, scrape nothing")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)

    try:
        states = parse_states(",".join(args.state or ["AL"]))
    except ValueError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    if args.doctor:
        return combine_exit_codes([doctor(s) for s in states])

    if args.refresh_powerbi:
        return combine_exit_codes([refresh_powerbi(s, args.sources) for s in states])

    if args.lead_days < 0:
        print("--lead-days cannot be negative", file=sys.stderr)
        return 2
    if args.sources and len(states) > 1:
        print("--sources names one state's sources; use it with a single --state",
              file=sys.stderr)
        return 2

    today = datetime.strptime(config.run_date(), "%Y-%m-%d").date()
    codes = []
    for state in states:
        result = run(
            state, sources=args.sources, lead_days=args.lead_days,
            dry_run=args.dry_run, replay=args.replay, use_proxy=args.proxy,
            max_pages=args.max_pages, reemit_rescheduled=not args.skip_rescheduled,
            verify_all=args.verify_all,
            workers=args.workers if args.workers > 0 else DEFAULT_WORKERS.get(state.upper(), 1),
        )
        codes.append(result.exit_code())
        if result.config_error:
            print(f"\n{state}: configuration error: {result.config_error}", file=sys.stderr)
            continue
        print()
        print(writers.summary_text(
            result, lead_days=args.lead_days,
            window_start=today + timedelta(days=args.lead_days),
        ))

    if len(states) > 1:
        print("\n" + "  ".join(f"{s}: exit {c}" for s, c in zip(states, codes)))
    return combine_exit_codes(codes)


# Most serious first, the same order RunResult.exit_code() applies within a run.
_EXIT_PRECEDENCE = (2, 4, 3, 1, 0)


def combine_exit_codes(codes) -> int:
    """One exit code for several states: the most serious one wins."""
    for code in _EXIT_PRECEDENCE:
        if code in codes:
            return code
    return max(codes) if codes else 0


def parse_states(value: str) -> list:
    """``"AL"``, ``"AL,TN"`` or ``"all"`` -> a list of state codes with packs."""
    have = registry.available_states()
    raw = (value or "").strip()
    if "all" in [s.strip().lower() for s in raw.split(",")]:
        return have
    states = list(dict.fromkeys(s.strip().upper() for s in raw.split(",") if s.strip()))
    if not states:
        raise ValueError("--state is required")
    unknown = [s for s in states if s not in have]
    if unknown:
        raise ValueError(f"no source pack for {unknown}; have {have}")
    return states


if __name__ == "__main__":
    raise SystemExit(main())
