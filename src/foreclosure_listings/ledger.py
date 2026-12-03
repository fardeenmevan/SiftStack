"""Remember every property ever seen, so a run only ships what is new.

This pipeline runs every other day against sources that change slowly, so
without a ledger the skip-trace file would re-list the same few hundred houses
indefinitely and every one of them would be paid for again.

**The key is the property, not the sale event and never the case number.**
Eight publishers control their own numbering; any one of them renumbering would
make all of their listings look new at once and trigger a flood of duplicate
paid traces. The key is derived only from facts the property itself owns.

That choice is what makes a postponement legible. A foreclosure sale moves
constantly, and a moved sale is the same house with the same owner: the
contact was already bought, so re-emitting buys nothing. It is recorded in
``_updates.csv`` with its new date so the operator sees the change, and kept
out of the skip-trace file.

**A ledger's own failure mode is hiding something real, so it is built to be
audited.** Every suppression is written to ``_suppressed.csv`` with its reason.
An entry not seen for a long time reopens as new, because a house foreclosing
again two years later genuinely is a fresh lead and a permanent memory would
blind the operator to repeat distress. Writes are atomic and dated backups are
kept, so a bad write is recoverable and re-emission can be forced.
"""

import hashlib
import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from foreclosure_listings import normalize

logger = logging.getLogger(__name__)

# A property not seen for this long is treated as a new lead when it comes
# back. Nine months comfortably clears a drawn-out foreclosure that keeps being
# postponed, while still catching a genuine second event years later.
EPISODE_GAP_DAYS = 270

# An entry is only forgotten once its sale is long past AND it has not been
# seen for months -- by which time the episode rule would re-emit it anyway.
PRUNE_SALE_DAYS = 365
PRUNE_UNSEEN_DAYS = 180

KEEP_BACKUPS = 30

NEW = "new"
KNOWN = "known"
RESCHEDULED = "rescheduled"
REOPENED = "reopened"
SECOND_EVENT = "second_event"
# Already delivered by the Auction-Pipeline (auction.com / Xome / ROUP) with the
# same sale date. See external_seen.py.
EXTERNAL = "external"


@dataclass
class Verdict:
    kind: str
    listing: object = None
    reason: str = ""
    previous_date: date | None = None
    shipped: bool = False


@dataclass
class LedgerStats:
    new: int = 0
    known: int = 0
    rescheduled: int = 0
    reopened: int = 0
    second_events: int = 0
    external: int = 0         # already sent by auction.com / Xome / ROUP
    flagged: int = 0          # shipped, but the address needs a human look
    entries: int = 0
    suppressed: list = field(default_factory=list)
    updates: list = field(default_factory=list)


def _iso(value) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "")


def _parse(value):
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.entries = {}
        if self.path.exists():
            try:
                self.entries = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                # Starting fresh would silently re-emit everything, which is
                # expensive, so this is loud.
                logger.error("LEDGER UNREADABLE (%s): %s -- every property will "
                             "look new this run", self.path, exc)

    @staticmethod
    def key(listing) -> str:
        # A ZIP pins the house to one place. Without one, a bare street like
        # "123 Main St" exists in every county of every state on this one
        # ledger, so the state and county stand in for it. ZIP-bearing keys are
        # unchanged, so no existing entry moves.
        if normalize.zip5(listing.zip):
            return normalize.property_key(listing.street, listing.unit, listing.zip)
        raw = "|".join([normalize.normalize_street(listing.street),
                        (listing.unit or "").upper(), "nozip",
                        (listing.state or "").upper(),
                        normalize.clean_text(listing.county).upper()])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _place(street, unit, state, county) -> tuple:
        return (normalize.normalize_street(street), (unit or "").upper(),
                (state or "").upper(), normalize.clean_text(county).upper())

    def _find(self, listing) -> tuple:
        """``(key, entry)`` for a listing, entry None if it is unknown.

        A ZIP-less row whose own key is unknown falls back to the one entry
        with the same street, unit, state and county. Seen live: 4313
        Mannington Dr shipped once with a ZIP borrowed from LOGS; when LOGS
        later moved the sale date, Better Choice's ZIP-less row no longer
        merged with it and came back as a brand new lead. Two or more matches
        is ambiguous and stays unknown.
        """
        key = self.key(listing)
        entry = self.entries.get(key)
        if entry is not None or normalize.zip5(listing.zip) or not listing.county:
            return key, entry
        want = self._place(listing.street, listing.unit, listing.state, listing.county)
        hits = [(k, e) for k, e in self.entries.items()
                if self._place(e.get("street"), e.get("unit"), e.get("state"),
                               e.get("county")) == want]
        return hits[0] if len(hits) == 1 else (key, None)

    def classify(self, listing, *, today: date) -> Verdict:
        """Decide what one listing is, without recording anything."""
        entry = self._find(listing)[1]
        if entry is None:
            return Verdict(NEW, listing)

        last_seen = _parse(entry.get("last_seen"))
        if last_seen and (today - last_seen).days > EPISODE_GAP_DAYS:
            return Verdict(
                REOPENED, listing,
                f"last seen {last_seen}, more than {EPISODE_GAP_DAYS} days ago",
                last_seen,
            )

        # A sale date this house has never had before, later OR earlier, is a
        # change and ships as a new lead (Fardeen, 2026-10-14). A date already
        # on record does not: two publishers disagreeing about one postponement
        # (4313 Mannington Dr, LOGS 12-03 vs Better Choice 10-22) is not news.
        previous = _parse(entry.get("latest_sale_date"))
        known_dates = set(entry.get("sale_dates") or [])
        if listing.sale_date and known_dates and _iso(listing.sale_date) not in known_dates:
            return Verdict(
                RESCHEDULED, listing,
                f"the sale moved from {previous} to {listing.sale_date}",
                previous,
            )

        return Verdict(
            KNOWN, listing,
            f"first seen {entry.get('first_seen')}, emitted {entry.get('emitted_run')}",
            previous,
        )

    def record(self, listing, verdict: Verdict, *, run_date: str) -> None:
        """Commit one listing. Only ever called after its CSV is written."""
        key, entry = self._find(listing)
        if entry is None:
            entry = {
                "street": listing.street, "unit": listing.unit,
                "city": listing.city, "state": listing.state, "zip": listing.zip,
                "county": listing.county,
                "first_seen": run_date,
                # Delivered by the other system, never by this one.
                "emitted_run": None if verdict.kind == EXTERNAL else run_date,
                "latest_sale_date": _iso(listing.sale_date),
                "sale_dates": [], "sources": [], "case_numbers": [], "episodes": [],
            }
            self.entries[key] = entry

        if verdict.kind == REOPENED:
            entry.setdefault("episodes", []).append({
                "reopened_on": run_date,
                "previous_last_seen": _iso(verdict.previous_date),
            })
            entry["emitted_run"] = run_date
        elif verdict.kind == NEW or verdict.shipped:
            entry["emitted_run"] = run_date
        elif verdict.kind == EXTERNAL:
            entry["external"] = verdict.reason

        entry["last_seen"] = run_date
        sale = _iso(listing.sale_date)
        if sale:
            previous = _parse(entry.get("latest_sale_date"))
            if not previous or (listing.sale_date and listing.sale_date > previous):
                entry["latest_sale_date"] = sale
            if sale not in entry.setdefault("sale_dates", []):
                entry["sale_dates"].append(sale)
        for src in (listing.source or "").split(" / "):
            if src and src not in entry.setdefault("sources", []):
                entry["sources"].append(src)
        for num in (listing.case_number or "").split("/"):
            num = num.strip()
            if num and num not in entry.setdefault("case_numbers", []):
                entry["case_numbers"].append(num)

    def prune(self, today: date) -> int:
        dropped = []
        for key, entry in self.entries.items():
            sale = _parse(entry.get("latest_sale_date"))
            seen = _parse(entry.get("last_seen"))
            if (sale and seen
                    and (today - sale).days > PRUNE_SALE_DAYS
                    and (today - seen).days > PRUNE_UNSEEN_DAYS):
                dropped.append(key)
        for key in dropped:
            del self.entries[key]
        return len(dropped)

    def save(self, run_date: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            backups = self.path.parent / "ledger_history"
            backups.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(self.path, backups / f"ledger_{run_date}.json")
                old = sorted(backups.glob("ledger_*.json"), reverse=True)[KEEP_BACKUPS:]
                for f in old:
                    f.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("could not back up the ledger: %s", exc)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.entries, indent=1, default=str), encoding="utf-8")
        tmp.replace(self.path)


def apply(ledger: Ledger, listings: list, *, today: date, run_date: str,
          reemit_rescheduled: bool = True, unverified: dict = None,
          external=None) -> tuple:
    """Split merged listings into what ships and what does not.

    Returns ``(to_ship, stats)``. Nothing is recorded here -- the caller writes
    the CSV first and commits afterwards, so an aborted run cannot leave
    properties flagged as handled that were never sent anywhere.
    """
    unverified = unverified or {}
    stats = LedgerStats()
    to_ship, verdicts = [], []

    # The ledger dedupes across runs; this dedupes WITHIN one. Two firms can
    # publish the same house with different sale dates -- seen live: 4204 Burma
    # Rd, one firm saying 10/15 and another 11/12, which is one postponement
    # reported twice. They are distinct sale EVENTS so the merge rightly keeps
    # them apart, but they are one owner and one phone call, and shipping both
    # means paying to skip trace the same person twice in a single file.
    # Listings arrive sorted by sale date, so the nearest auction wins.
    shipped_this_run = {}

    for listing in listings:
        key = Ledger.key(listing)

        first = shipped_this_run.get(key)
        if first is not None:
            stats.second_events += 1
            stats.updates.append({
                "Change": "a second sale date for a property already in this file",
                "Street": listing.street, "City": listing.city, "Zip": listing.zip,
                "County": listing.county, "Previous": first.sale_date,
                "New Sale Date": listing.sale_date, "Sources": listing.source,
                "Case Number": listing.case_number,
            })
            stats.suppressed.append({
                "Property Key": key[:12], "Verdict": SECOND_EVENT,
                "Street": listing.street, "City": listing.city, "Zip": listing.zip,
                "Sale Date": listing.sale_date, "Sources": listing.source,
                "Reason": (f"already shipped in this run with a sale date of "
                           f"{first.sale_date} (from {first.source}); one owner, "
                           f"one call"),
            })
            continue

        # An address Smarty could not confirm still ships and is recorded like
        # any other; the writer flags it so the operator fixes it in the file
        # (2026-10-12). Holding it back meant a real lead sat in a side file
        # until someone went looking, and came back on every run until then.
        flagged = bool(unverified.get(id(listing), ""))

        verdict = ledger.classify(listing, today=today)

        # Something about to ship that the Auction-Pipeline already sent with
        # this same sale date is the same owner bought twice. Checked only on
        # what would ship: a KNOWN house is suppressed either way.
        would_ship = verdict.kind in (NEW, REOPENED) or (
            verdict.kind == RESCHEDULED and reemit_rescheduled)
        hit = external.match(listing) if (external is not None and would_ship) else None
        if hit is not None:
            ext = Verdict(EXTERNAL, listing,
                          f"already on {hit.source} with the same sale date "
                          f"(first seen there {hit.first_seen or 'unknown'}) "
                          f"{hit.url}".strip(),
                          verdict.previous_date)
            stats.external += 1
            verdicts.append((listing, ext))
            stats.suppressed.append(_suppressed_row(listing, ext, key))
            continue

        if verdict.kind in (NEW, REOPENED):
            to_ship.append(listing)
            shipped_this_run[key] = listing
            verdicts.append((listing, verdict))
            if flagged:
                stats.flagged += 1
            if verdict.kind == NEW:
                stats.new += 1
            else:
                stats.reopened += 1
                stats.updates.append(_update_row(listing, verdict, "reopened"))
            continue

        if verdict.kind == RESCHEDULED:
            stats.rescheduled += 1
            stats.updates.append(_update_row(listing, verdict, "sale date moved"))
            verdicts.append((listing, verdict))
            if reemit_rescheduled:
                verdict.shipped = True
                to_ship.append(listing)
                shipped_this_run[key] = listing
                if flagged:
                    stats.flagged += 1
            else:
                stats.suppressed.append(_suppressed_row(listing, verdict, key))
            continue

        stats.known += 1
        verdicts.append((listing, verdict))
        stats.suppressed.append(_suppressed_row(listing, verdict, key))

    stats.entries = len(ledger.entries)
    return to_ship, stats, verdicts


def commit(ledger: Ledger, verdicts: list, *, run_date: str) -> None:
    for listing, verdict in verdicts:
        ledger.record(listing, verdict, run_date=run_date)


def _suppressed_row(listing, verdict, key) -> dict:
    return {
        "Property Key": key[:12],
        "Verdict": verdict.kind,
        "Street": listing.street,
        "City": listing.city,
        "Zip": listing.zip,
        "Sale Date": listing.sale_date,
        "Sources": listing.source,
        "Reason": verdict.reason,
    }


def _update_row(listing, verdict, kind) -> dict:
    return {
        "Change": kind,
        "Street": listing.street,
        "City": listing.city,
        "Zip": listing.zip,
        "County": listing.county,
        "Previous": verdict.previous_date,
        "New Sale Date": listing.sale_date,
        "Sources": listing.source,
        "Case Number": listing.case_number,
    }


def default_path() -> Path:
    from foreclosure_listings import writers

    return writers.STATE_ROOT / "ledger.json"
