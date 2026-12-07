"""Everything the pipeline puts on disk, and where it puts it.

Layout is chosen for someone who just ran the thing by hand and wants to know
what happened without opening eight CSVs:

    output/foreclosure_listings/
      _state/                                  ledger, caches, snapshots
      SkipTrace/                               every state's new rows, one file a day
        All_States_Foreclosure_Skiptrace_10-13-2026.csv
        Need_review_10-13-2026.csv
      Alabama/
        runs_index.csv                         one line per run, ever
        Alabama New Listings 2026-09-22/
          _SUMMARY.txt                         read this first
          <source>.csv                         full current pull, per source
          _rejects.csv  _filtered.csv          nothing is dropped silently
          run_manifest.json                    machine-readable of the same

Everything lands under ``output/``, which is the only reliably gitignored
location in this repo -- and this repo is public.
"""

import csv
import json
import logging
from dataclasses import asdict
from datetime import date
import shutil
from pathlib import Path

import config

logger = logging.getLogger(__name__)

ROOT = Path(config.OUTPUT_DIR) / "foreclosure_listings"
STATE_ROOT = ROOT / "_state"
SNAPSHOT_ROOT = STATE_ROOT / "snapshots"
RUN_LOG = STATE_ROOT / "runs.jsonl"
SKIPTRACE_ROOT = ROOT / "SkipTrace"

STATE_NAMES = {
    "AL": "Alabama", "GA": "Georgia", "MA": "Massachusetts", "NY": "New York", "OH": "Ohio", "MS": "Mississippi", "TN": "Tennessee",
    "TX": "Texas", "IL": "Illinois", "FL": "Florida", "LA": "Louisiana",
    "SC": "South Carolina", "NC": "North Carolina", "AR": "Arkansas",
    "CT": "Connecticut", "PA": "Pennsylvania",
}

SOURCE_COLUMNS = [
    "Source", "Case Number", "Sale Date", "Sale Time", "County",
    "Street", "Unit", "City", "State", "Zip",
    "Opening Bid", "Place of Sale", "Listing URL", "Warnings",
]

REJECT_COLUMNS = [
    "Source", "Reason Code", "Detail", "Row Index", "Snapshot", "Raw",
]

FILTERED_COLUMNS = [
    "Source", "Case Number", "Sale Date", "County", "Street", "City", "Reason",
]


def state_name(code: str) -> str:
    return STATE_NAMES.get((code or "").upper(), (code or "").upper())


def run_dir(state: str, run_date: str, *, complete: bool = True) -> Path:
    """The dated folder for one run.

    An incomplete run gets ``_INCOMPLETE`` on the end of the folder name, so a
    partial pull is visible in a file browser without opening anything.
    """
    name = state_name(state)
    suffix = "" if complete else " _INCOMPLETE"
    return ROOT / name / f"{name} New Listings {run_date}{suffix}"


RUN_WIDE_FILES = ("_rejects.csv", "_filtered.csv", "_needs_review.csv", "_still_held.csv",
                  "_suppressed.csv", "_updates.csv", "_merge_map.csv",
                  "_SUMMARY.txt", "run_manifest.json")


def prepare_run_dir(state: str, run_date: str, source_keys, *, partial: bool = False) -> Path:
    """Create this run's folder, and make sure nothing older is left in it.

    A run folder is named for its date, so a second run on the same day lands
    in the same folder. A source that FAILS writes no CSV, so without this the
    previous run's file for that source survives with a current-looking folder
    name around it, contradicting _SUMMARY.txt. That is the leak this whole
    pipeline exists to prevent: an operator would skip trace stale rows
    believing they were pulled today.

    So every artifact a complete run produces is cleared up front. Losing a
    previous attempt's partial output is the cheaper mistake -- it is still in
    the snapshot archive, and --replay can rebuild it.

    ``partial=True`` is a re-run of SOME sources into today's folder (``--sources``). It clears only
    those sources' own CSVs: every other source's file and the run-wide files (summary, manifest,
    rejects, filtered ...) stay, and ``load_prior`` / ``merge_partial`` fold this run into them. A
    source that fails again still loses its stale file, so the leak above cannot reopen.
    """
    plain = run_dir(state, run_date, complete=True)
    marked = run_dir(state, run_date, complete=False)

    # An _INCOMPLETE folder from an earlier attempt would make the later rename
    # silently do nothing, leaving an incomplete run wearing a clean name.
    if marked.exists() and marked != plain:
        if plain.exists():
            shutil.rmtree(marked, ignore_errors=True)
        else:
            marked.rename(plain)

    plain.mkdir(parents=True, exist_ok=True)

    stale = [f"{key}.csv" for key in source_keys]
    if not partial:
        stale += list(RUN_WIDE_FILES)
    for name in stale:
        try:
            (plain / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("could not clear stale %s: %s", name, exc)
    # The day's skip-trace file is deliberately NOT cleared. Unlike the files
    # above it is not "this run's view": every row in it is a property the
    # ledger already records as shipped, so deleting it here loses those rows
    # for good. write_skiptrace_csv adds to it instead.
    return plain


_ROW_FILES = ("_rejects.csv", "_filtered.csv", "_suppressed.csv", "_updates.csv", "_merge_map.csv")


def _read_rows(path: Path) -> tuple:
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            return list(reader.fieldnames or []), list(reader)
    except FileNotFoundError:
        return [], []


def load_prior(out_dir: Path) -> dict:
    """What an earlier attempt today left in the folder, read BEFORE this run writes anything.

    ``{"manifest": dict | None, "files": {name: (columns, rows)}}``. Nothing here is trusted
    blindly: a missing or unreadable manifest just means there is nothing to merge into.
    """
    out_dir = Path(out_dir)
    manifest = None
    try:
        manifest = json.loads((out_dir / "run_manifest.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        pass
    return {"manifest": manifest, "files": {n: _read_rows(out_dir / n) for n in _ROW_FILES}}


def _row_sources(row: dict) -> set:
    for col in ("Source", "Sources", "sources"):
        if col in row and (row[col] or "").strip():
            return {p.strip() for p in row[col].split(",") if p.strip()}
    return set()


def merge_partial(result, out_dir: Path, prior: dict, retried: set) -> None:
    """Fold a partial re-run into the folder's earlier results.

    * ``result.sources``: the retried sources replace their earlier entries, every other source
      keeps the outcome it had, so the summary and verdict describe the whole state.
    * the row files: earlier rows that belong ONLY to retried sources are dropped (this run
      re-wrote them), everything else is kept, then this run's rows are added.
    * ``result.deliverable``: the numeric counts add up (the retried sources' properties are
      disjoint from the earlier ones, except where two publishers list one house).

    Call it after every row file has been written for this run and before the manifest and
    summary are written.
    """
    from foreclosure_listings.models import SourceResult
    out_dir = Path(out_dir)
    manifest = (prior or {}).get("manifest")
    if manifest:
        fields = set(SourceResult.__dataclass_fields__)
        old = [SourceResult(**{k: v for k, v in s.items() if k in fields})
               for s in manifest.get("sources", [])]
        new_by_key = {s.key: s for s in result.sources}
        merged, seen = [], set()
        for s in old:
            merged.append(new_by_key.get(s.key, s))
            seen.add(s.key)
        merged += [s for s in result.sources if s.key not in seen]
        result.sources = merged
        before = manifest.get("deliverable") or {}
        for k, v in list(result.deliverable.items()):
            ov = before.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and isinstance(ov, int):
                result.deliverable[k] = v + ov
    for name in _ROW_FILES:
        cols, old_rows = (prior or {}).get("files", {}).get(name, ([], []))
        if not old_rows:
            continue
        new_cols, new_rows = _read_rows(out_dir / name)
        keep = []
        for row in old_rows:
            srcs = _row_sources(row)
            if srcs and srcs <= retried:
                continue
            keep.append(row)
        seen_rows = {tuple(sorted(r.items())) for r in new_rows}
        keep = [r for r in keep if tuple(sorted(r.items())) not in seen_rows]
        _write_rows(out_dir / name, new_cols or cols, keep + new_rows)


def _fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _write_rows(path: Path, columns: list, rows: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _fmt(row.get(k, "")) for k in columns})
    return path


def write_source_csv(listings: list, out_dir: Path, source_key: str) -> Path:
    """The full current pull for one source, unfiltered by the ledger.

    Written even when zero listings survive: an empty file with a header is a
    visible answer, a missing file is a question.
    """
    rows = [{
        "Source": l.source,
        "Case Number": l.case_number,
        "Sale Date": l.sale_date,
        "Sale Time": l.sale_time,
        "County": l.county,
        "Street": l.street,
        "Unit": l.unit,
        "City": l.city,
        "State": l.state,
        "Zip": l.zip,
        "Opening Bid": l.opening_bid,
        "Place of Sale": l.place_of_sale,
        "Listing URL": l.listing_url,
        "Warnings": "; ".join(l.warnings),
    } for l in listings]
    return _write_rows(Path(out_dir) / f"{source_key}.csv", SOURCE_COLUMNS, rows)


def write_rejects(rejects: list, out_dir: Path) -> Path:
    rows = [{
        "Source": r.source,
        "Reason Code": r.reason_code,
        "Detail": r.detail,
        "Row Index": r.row_index,
        "Snapshot": (r.snapshot_sha or "")[:12],
        "Raw": json.dumps(r.raw, default=str)[:1500],
    } for r in rejects]
    return _write_rows(Path(out_dir) / "_rejects.csv", REJECT_COLUMNS, rows)


def write_filtered(listings: list, out_dir: Path, window_start) -> Path:
    """Rows read cleanly and deliberately not shipped, each with its reason.

    Kept apart from rejects on purpose: this is a decision, not an error, and
    folding the two together would destroy the meaning of the reject rate.
    """
    default = f"sale date is before the lead window ({window_start})"
    rows = [{
        "Source": l.source,
        "Case Number": l.case_number,
        "Sale Date": l.sale_date,
        "County": l.county,
        "Street": l.street,
        "City": l.city,
        "Reason": l.filter_reason or default,
    } for l in listings]
    return _write_rows(Path(out_dir) / "_filtered.csv", FILTERED_COLUMNS, rows)


def write_manifest(run, out_dir: Path) -> Path:
    path = Path(out_dir) / "run_manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(run), indent=2, default=str), encoding="utf-8")
    return path


def summary_text(run, *, lead_days: int, window_start) -> str:
    """The two-screen readout. Verdict first, then the reason, then detail."""
    ok = [s for s in run.sources if s.status == "ok"]
    bad = [s for s in run.sources if s.status in ("failed", "empty", "blocked")]
    skipped = [s for s in run.sources if s.status == "skipped"]

    verdict = "COMPLETE" if run.complete else "INCOMPLETE"
    lines = [
        f"{state_name(run.state)} foreclosure listings -- {run.run_date}   [{verdict}]",
        f"exit {run.exit_code()}   sales on or after {window_start} (lead {lead_days} days)",
        "",
        f"{len(ok)} of {len(run.sources) - len(skipped)} active sources ok"
        + (f", {len(bad)} not ok" if bad else ""),
        "",
    ]

    if run.integrity_errors:
        lines.append("INTEGRITY FAILURES -- do not trust the output:")
        lines += [f"  ! {e}" for e in run.integrity_errors]
        lines.append("")

    if bad:
        lines.append("Not ok:")
        for s in bad:
            lines.append(f"  ! {s.key:22s} {s.status:8s} {s.detail}")
        lines.append("")

    lines.append(f"{'source':22s} {'status':9s} {'rows':>6s} {'kept':>6s} "
                 f"{'rej':>5s} {'filt':>5s} {'new':>5s}  time")
    for s in run.sources:
        lines.append(
            f"{s.key:22s} {s.status:9s} {s.rows_seen:6d} {s.listings:6d} "
            f"{s.rejects:5d} {s.filtered:5d} {s.new_listings:5d}  {s.seconds:5.1f}s"
        )
    lines.append("")

    d = run.deliverable or {}
    if d:
        lines.append("Skip-trace file")
        lines.append(
            f"  {d.get('shipped', 0)} new  ({d.get('new', 0)} first seen, "
            f"{d.get('reopened', 0)} reopened, {d.get('rescheduled', 0)} sale date changed)   "
            f"{d.get('known', 0)} already known, "
            f"{d.get('second_events', 0)} second sale dates"
        )
        loaded = d.get("external_loaded") or {}
        lines.append(
            f"  {d.get('external', 0)} already sent by auction.com/Xome/ROUP "
            f"(checked against "
            + (", ".join(f"{k} {v}" for k, v in loaded.items()) or "nothing")
            + " rows)")
        for problem in d.get("external_problems") or []:
            lines.append(f"  ! {problem}")
        lines.append(
            f"  {d.get('listings_in', 0)} listings -> {d.get('properties', 0)} "
            f"properties ({d.get('merged_groups', 0)} merged across sources), "
            f"{d.get('flagged', 0)} flagged for address review "
            f"(top of the file, Notes starts {REVIEW_PREFIX})"
        )
        sf = d.get("siftmap") or {}
        if sf and not sf.get("skipped"):
            lines.append(
                f"  siftmap: {sf.get('matched', 0)} of {sf.get('candidates', 0)} parcels matched "
                f"({sf.get('looked_up', 0)} live, {sf.get('cached', 0)} cached); "
                f"{sf.get('land_dropped', 0)} land dropped, {sf.get('filled', 0)} street-less resolved, "
                f"{sf.get('unresolved_dropped', 0)} street-less dropped, "
                f"{sf.get('canonical', 0)} addresses shipped in SiftMap's spelling")
            if sf.get("house_number_differs"):
                lines.append(f"  ! {sf['house_number_differs']} parcel(s) have a different house "
                             f"number in SiftMap than the county published (same parcel; SiftMap's "
                             f"ships, both are in the Warnings column of the source CSV)")
            if sf.get("unavailable"):
                lines.append(f"  ! SiftMap did not answer for {sf.get('errors', 0)} parcel(s): "
                             f"{sf.get('held', 0)} listing(s) are HELD (not shipped, not recorded in "
                             f"the ledger) and are checked again next run. "
                             f"{(sf.get('notes') or [''])[0]}")
        sm = d.get("smarty") or {}
        if sm.get("no_credentials"):
            lines.append("  ! Smarty is not configured, so ZIP and county could "
                         "not be completed -- those rows are flagged REVIEW ADDRESS")
        else:
            lines.append(f"  smarty: {sm.get('resolved', 0)} resolved, "
                         f"{sm.get('cached', 0)} cached, "
                         f"{sm.get('unverified', 0)} unverified")
        lines.append(f"  {Path(d.get('skiptrace_csv', '')).name}")
        c = d.get("combined") or {}
        if c:
            lines.append(
                f"  all states: +{c.get('skiptrace_added', 0)} to "
                f"{Path(c.get('skiptrace_csv', '')).name} ({c.get('skiptrace_rows', 0)} rows), "
                f"+{c.get('review_added', 0)} to {Path(c.get('review_csv', '')).name} "
                f"({c.get('review_rows', 0)} rows)")
        lines.append("")

    if skipped:
        lines.append("Not yet running (still owed):")
        for s in skipped:
            lines.append(f"  - {s.key:22s} {s.detail}")
        lines.append("")

    for s in run.sources:
        for w in s.warnings:
            lines.append(f"warn  {s.key}: {w}")

    lines.append("")
    lines.append(f"output: {run.out_dir}")
    return "\n".join(lines)


def write_summary(run, out_dir: Path, *, lead_days: int, window_start) -> Path:
    path = Path(out_dir) / "_SUMMARY.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = summary_text(run, lead_days=lead_days, window_start=window_start)
    path.write_text(text + "\n", encoding="utf-8")
    return path


INDEX_COLUMNS = [
    "Run Date", "State", "Verdict", "Exit Code", "Sources OK", "Sources Not OK",
    "Rows Seen", "Listings", "Rejects", "Filtered", "New Listings", "Folder",
]


def append_runs_index(run) -> Path:
    """One line per run, ever, so the history is readable without opening a folder."""
    path = ROOT / state_name(run.state) / "runs_index.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    active = [s for s in run.sources if s.status != "skipped"]
    row = {
        "Run Date": run.run_date,
        "State": run.state,
        "Verdict": "COMPLETE" if run.complete else "INCOMPLETE",
        "Exit Code": run.exit_code(),
        "Sources OK": sum(1 for s in active if s.status == "ok"),
        "Sources Not OK": sum(1 for s in active if s.status != "ok"),
        "Rows Seen": sum(s.rows_seen for s in run.sources),
        "Listings": sum(s.listings for s in run.sources),
        "Rejects": sum(s.rejects for s in run.sources),
        "Filtered": sum(s.filtered for s in run.sources),
        "New Listings": sum(s.new_listings for s in run.sources),
        "Folder": Path(run.out_dir).name,
    }
    exists = path.exists()
    with open(path, "a", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=INDEX_COLUMNS, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerow({k: _fmt(row.get(k, "")) for k in INDEX_COLUMNS})
    return path


def append_run_log(run) -> Path:
    """JSONL history. The rolling row-count floors read their median from here.

    Deliberately under ``output/`` rather than ``config.STATE_DIR``. STATE_DIR
    defaults to the project root, and this repo is public -- ftm_runs.jsonl
    needed its own .gitignore line for exactly that reason. Keeping every
    generated file under the one directory that is already ignored means the
    rule holds without anyone having to remember it.
    """
    path = RUN_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(asdict(run), default=str) + "\n")
    return path


def read_run_log(state: str, source_key: str, limit: int = 5) -> list:
    """Recent row counts for one source, newest first. Feeds the rolling floor."""
    path = RUN_LOG
    if not path.exists():
        return []
    counts = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if (rec.get("state") or "").upper() != (state or "").upper():
            continue
        for s in rec.get("sources", []):
            if s.get("key") == source_key and s.get("status") == "ok":
                counts.append(int(s.get("rows_seen") or 0))
        if len(counts) >= limit:
            break
    return counts[:limit]


# ── the deliverable ────────────────────────────────────────────────────

# Exactly these columns, in exactly this order. Not derived from anything,
# so no refactor elsewhere can quietly change the shape of the file the team
# uploads. APN (the county parcel number, when the source publishes one) was
# added as the last column at Fardeen's request, 2026-12-01; it is blank for
# sources that carry no parcel.
SKIPTRACE_COLUMNS = [
    "Notes",
    "Property Street",
    "Property City",
    "Property State",
    "Property Zip Code",
    "Foreclosure Case Number",
    "APN",
]

SUPPRESSED_COLUMNS = [
    "Property Key", "Verdict", "Street", "City", "Zip",
    "Sale Date", "Sources", "Reason",
]

UPDATE_COLUMNS = [
    "Change", "Street", "City", "Zip", "County",
    "Previous", "New Sale Date", "Sources", "Case Number",
]

MERGE_MAP_COLUMNS = [
    "key", "street", "city", "zip", "sale_date", "sources", "kept", "case_numbers",
]


# Starts the Notes cell of a row whose address Smarty could not stand behind.
# Those rows ship anyway (the operator fixes them in the file) and sort to the
# top so they are corrected in one place. The prefix is also what tells the
# self-check that a blank city or ZIP on that row is expected.
REVIEW_PREFIX = "REVIEW ADDRESS"


def review_note(reason: str, note: str) -> str:
    return f"{REVIEW_PREFIX} ({reason}). {note}"


# The all-states review file carries the reason in its own column, after the
# six skip-trace columns, so Notes stays exactly what would be uploaded.
REVIEW_COLUMNS = SKIPTRACE_COLUMNS + ["Review Reason"]


class SkipTraceCheckFailed(Exception):
    """The written file is not fit to upload. Different from a source failing."""


def _apn(l) -> str:
    """The county's parcel number for a listing, or "".

    The source's own parcel is preferred (it is what the clerk or appraiser
    publishes); SiftMap's stored APN fills in when a street-less row was
    resolved through the parcel. A "multiple parcels" label is not an APN.
    """
    from foreclosure_listings import siftmap_resolve

    own = siftmap_resolve.parcel_of(l)
    variants = siftmap_resolve.state_variants(l.state, l.county, own) if own else []
    if variants or (l.state or "").upper() in ("OH", "FL"):
        # Ohio and Florida: SiftMap's own stored APN when the parcel matched, else the county's
        # number rewritten into SiftMap's shape (states/<st>/apn_formats.py), so the file imports
        # by APN. A county with no verified format keeps the county's own number.
        return (l.siftmap or {}).get("apn", "") or (variants[0] if variants else "") or own or ""
    return siftmap_resolve.parcel_of(l) or (l.siftmap or {}).get("apn", "") or ""


def skiptrace_rows(listings: list, state: str, common_urls: dict,
                   flags: dict = None) -> list:
    """The six-column rows for a set of listings, flagged rows first.

    ``flags`` maps ``id(listing)`` to the reason its address needs a human
    look; those rows carry the reason at the front of Notes. Each row also
    carries the bare note and the reason under their own keys, which the
    six-column writer ignores and the all-states review file uses.
    """
    from foreclosure_listings import notes as notes_mod

    flags = flags or {}

    def _note(l):
        note = notes_mod.build_note(l, common_url=common_urls.get(l.source, ""))
        reason = flags.get(id(l))
        return review_note(reason, note) if reason else note

    listings = sorted(listings, key=lambda l: id(l) not in flags)  # stable
    return [{
        "Notes": _note(l),
        "_plain_note": notes_mod.build_note(l, common_url=common_urls.get(l.source, "")),
        "Review Reason": flags.get(id(l), ""),
        # A bare appended unit reads as part of the street name to a
        # skip-trace vendor -- "219 Pleasure Point Rd B3" looks like a road
        # called "Rd B3". The USPS secondary-unit marker keeps it separable.
        "Property Street": l.street + (f" # {l.unit}" if l.unit else ""),
        "Property City": l.city,
        "Property State": (l.state or state).upper(),
        "Property Zip Code": l.zip,
        "Foreclosure Case Number": l.case_number,
        "APN": _apn(l),
    } for l in listings]


def write_skiptrace_csv(listings: list, out_dir: Path, state: str,
                        run_date: str, common_urls: dict,
                        flags: dict = None) -> Path:
    """The state's file. Written, then read back and checked.

    Flagged rows lead the file with the reason at the front of Notes.
    """
    rows = skiptrace_rows(listings, state, common_urls, flags)

    name = f"{state_name(state).lower().replace(' ', '_')}_skiptrace_{run_date}.csv"
    target = Path(out_dir) / name

    # A second run on the same day must ADD to the day's file, never replace
    # it. The ledger has already recorded the earlier run's properties as
    # shipped, so a rewrite would hold only what is new since then and the
    # earlier rows would silently never ship at all.
    rows = _carry_forward(target, rows)

    path = _write_rows(target, SKIPTRACE_COLUMNS, rows)
    check_skiptrace_csv(path, state, expected_rows=len(rows))
    return path


def _skiptrace_key(row: dict) -> tuple:
    from foreclosure_listings import normalize

    # The state is in the key for the all-states file, where a ZIP-less
    # "123 Main St" could otherwise match a different state's row.
    return (normalize.normalize_street(row.get("Property Street", "")),
            normalize.zip5(row.get("Property Zip Code", "")),
            (row.get("Property State", "") or "").strip().upper())


def _read_skiptrace(path: Path, columns=None) -> list:
    """Rows already in a skip-trace-format file, or [] if there is none."""
    import csv as _csv

    columns = columns or SKIPTRACE_COLUMNS
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = _csv.DictReader(fh)
        # A file written earlier the same day, before APN was a column, has the
        # same header minus APN. Its rows are valid; APN reads back as blank.
        legacy = [c for c in columns if c != "APN"]
        if reader.fieldnames not in (columns, legacy):
            raise SkipTraceCheckFailed(
                f"{path.name} already exists with header {reader.fieldnames}; "
                f"refusing to merge into a file in a different format")
        return list(reader)


def _carry_forward(path: Path, new_rows: list, also_seen=(), columns=None) -> list:
    """Earlier rows already in today's file, then the new ones not among them.

    ``also_seen`` holds rows from a sibling file whose keys also count as
    already present, so a row cannot land in both combined files.
    """
    earlier = _read_skiptrace(path, columns)
    seen = {_skiptrace_key(r) for r in list(earlier) + list(also_seen)}
    added = [r for r in new_rows if _skiptrace_key(r) not in seen]
    if earlier:
        logger.info("%s: kept %d row(s) from an earlier run today, added %d",
                    path.name, len(earlier), len(added))
    return earlier + added


def combined_paths(run_date: str) -> tuple:
    """``(skiptrace, need_review)`` in the all-states folder for one day."""
    y, m, d = run_date.split("-")
    stamp = f"{m}-{d}-{y}"
    return (SKIPTRACE_ROOT / f"All_States_Foreclosure_Skiptrace_{stamp}.csv",
            SKIPTRACE_ROOT / f"Need_review_{stamp}.csv")


def append_combined(rows: list, run_date: str) -> dict:
    """Add one state's newly shipped rows to the day's all-states files.

    Clean rows go to the skip-trace file, rows whose address needs a look go
    to the review file. The review file is the same six columns plus
    ``Review Reason`` at the end, with Notes left clean, so a corrected review
    row minus its last cell can be pasted straight into the skip-trace file. Each state's run only adds
    what it shipped itself, so running a state twice in a day never duplicates
    a row, and the operator's edits in the review file are never overwritten.
    Both files are written even when empty, and both are read back and checked.
    """
    from foreclosure_listings import registry

    skip_path, review_path = combined_paths(run_date)
    clean = [r for r in rows if not r.get("Review Reason")]
    review = [dict(r, Notes=r.get("_plain_note") or r["Notes"])
              for r in rows if r.get("Review Reason")]

    old_skip = _read_skiptrace(skip_path)
    old_review = _read_skiptrace(review_path, REVIEW_COLUMNS)
    skip_rows = _carry_forward(skip_path, clean, also_seen=old_review)
    review_rows = _carry_forward(review_path, review, also_seen=old_skip,
                                 columns=REVIEW_COLUMNS)

    states = set(registry.available_states())
    _write_rows(skip_path, SKIPTRACE_COLUMNS, skip_rows)
    _write_rows(review_path, REVIEW_COLUMNS, review_rows)
    check_skiptrace_csv(skip_path, states, expected_rows=len(skip_rows), flagged=False)
    check_skiptrace_csv(review_path, states, expected_rows=len(review_rows), flagged=True)
    return {
        "skiptrace_csv": str(skip_path), "skiptrace_rows": len(skip_rows),
        "skiptrace_added": len(skip_rows) - len(old_skip),
        "review_csv": str(review_path), "review_rows": len(review_rows),
        "review_added": len(review_rows) - len(old_review),
    }


def check_skiptrace_csv(path: Path, state, *, expected_rows: int,
                        flagged=None) -> None:
    """Re-read the file just written and prove it is uploadable.

    Checking the object in memory would only prove the writer agrees with
    itself. Reading the bytes back catches an encoding problem, a column that
    drifted, or a row count that does not match what was intended -- and "the
    file is wrong" is a different operator action from "a source is down",
    which is why it raises rather than returning a warning.

    ``state`` is one code, or a collection of them for the all-states file.
    ``flagged`` True is the all-states review file: its own header, a
    ``Review Reason`` on every row and no prefix in Notes. False means no row
    may carry the review prefix; None allows either (the per-state file).
    """
    import csv as _csv
    import re as _re

    problems = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = _csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            raise SkipTraceCheckFailed(f"{path.name} is empty; it has no header")
        want_header = REVIEW_COLUMNS if flagged is True else SKIPTRACE_COLUMNS
        if header != want_header:
            raise SkipTraceCheckFailed(
                f"{path.name} header is {header}, expected {want_header}")
        rows = list(reader)

    if len(rows) != expected_rows:
        problems.append(f"wrote {expected_rows} rows but read back {len(rows)}")

    want = {state.upper()} if isinstance(state, str) else {s.upper() for s in state}
    for i, row in enumerate(rows, start=2):
        note, street, city, st, zipcode, _case = row[:6]
        where = f"line {i}"
        is_flagged = note.startswith(REVIEW_PREFIX)
        if flagged is True:
            reason_at = len(SKIPTRACE_COLUMNS)
            if not (row[reason_at] if len(row) > reason_at else "").strip():
                problems.append(f"{where}: a review file row with no Review Reason")
            if is_flagged:
                problems.append(f"{where}: the reason belongs in Review Reason, not Notes")
            is_flagged = True
        if flagged is False and is_flagged:
            problems.append(f"{where}: a {REVIEW_PREFIX!r} row in the skip-trace file")
        if not street.strip():
            problems.append(f"{where}: empty Property Street")
        if not city.strip() and not is_flagged:
            problems.append(f"{where}: empty Property City")
        if st.strip().upper() not in want:
            problems.append(f"{where}: Property State is {st!r}, expected "
                            f"{' or '.join(sorted(want))}")
        if not _re.fullmatch(r"\d{5}", zipcode.strip()) and not (
                is_flagged and not zipcode.strip()):
            problems.append(f"{where}: Property Zip Code {zipcode!r} is not 5 digits")
        if not _re.match(r"^.+ Count(y|ies), [A-Z]{2} (Foreclosure|Tax Deed) Sale "
                         r"\d{2}-\d{2}-\d{4}", note.strip()):
            problems.append(f"{where}: Notes does not match the agreed form: {note!r}")

    if problems:
        head = problems[:10]
        more = f" (and {len(problems) - len(head)} more)" if len(problems) > len(head) else ""
        raise SkipTraceCheckFailed(
            f"{path.name} failed its self-check: " + "; ".join(head) + more)


def write_suppressed(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_suppressed.csv", SUPPRESSED_COLUMNS, rows)


def write_updates(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_updates.csv", UPDATE_COLUMNS, rows)


def write_merge_map(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_merge_map.csv", MERGE_MAP_COLUMNS, rows)
