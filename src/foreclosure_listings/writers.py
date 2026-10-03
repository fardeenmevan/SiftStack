"""Everything the pipeline puts on disk, and where it puts it.

Layout is chosen for someone who just ran the thing by hand and wants to know
what happened without opening eight CSVs:

    output/foreclosure_listings/
      _state/                                  ledger, caches, snapshots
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

STATE_NAMES = {
    "AL": "Alabama", "GA": "Georgia", "MS": "Mississippi", "TN": "Tennessee",
    "TX": "Texas", "IL": "Illinois", "FL": "Florida", "LA": "Louisiana",
    "SC": "South Carolina", "NC": "North Carolina", "AR": "Arkansas",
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


def prepare_run_dir(state: str, run_date: str, source_keys) -> Path:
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
    stale += ["_rejects.csv", "_filtered.csv", "_needs_review.csv",
              "_suppressed.csv", "_updates.csv", "_merge_map.csv",
              "_SUMMARY.txt", "run_manifest.json"]
    for name in stale:
        try:
            (plain / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("could not clear stale %s: %s", name, exc)
    for old in plain.glob("*_skiptrace_*.csv"):
        try:
            old.unlink()
        except OSError as exc:
            logger.warning("could not clear stale %s: %s", old.name, exc)
    return plain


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
            f"{d.get('reopened', 0)} reopened)   "
            f"{d.get('known', 0)} already known, {d.get('rescheduled', 0)} rescheduled, "
            f"{d.get('second_events', 0)} second sale dates"
        )
        lines.append(
            f"  {d.get('listings_in', 0)} listings -> {d.get('properties', 0)} "
            f"properties ({d.get('merged_groups', 0)} merged across sources), "
            f"{d.get('needs_review', 0)} held for review"
        )
        sm = d.get("smarty") or {}
        if sm.get("no_credentials"):
            lines.append("  ! Smarty is not configured, so ZIP and county could "
                         "not be completed -- see _needs_review.csv")
        else:
            lines.append(f"  smarty: {sm.get('resolved', 0)} resolved, "
                         f"{sm.get('cached', 0)} cached, "
                         f"{sm.get('unverified', 0)} unverified")
        lines.append(f"  {Path(d.get('skiptrace_csv', '')).name}")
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

# Exactly these six columns, in exactly this order. Not derived from anything,
# so no refactor elsewhere can quietly change the shape of the file the team
# uploads.
SKIPTRACE_COLUMNS = [
    "Notes",
    "Property Street",
    "Property City",
    "Property State",
    "Property Zip Code",
    "Foreclosure Case Number",
]

NEEDS_REVIEW_COLUMNS = [
    "Source", "Case Number", "Sale Date", "County",
    "Street", "Unit", "City", "State", "Zip", "Reason",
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


class SkipTraceCheckFailed(Exception):
    """The written file is not fit to upload. Different from a source failing."""


def write_skiptrace_csv(listings: list, out_dir: Path, state: str,
                        run_date: str, common_urls: dict) -> Path:
    """The file the team actually uploads. Written, then read back and checked."""
    from foreclosure_listings import notes as notes_mod

    rows = [{
        "Notes": notes_mod.build_note(l, common_url=common_urls.get(l.source, "")),
        # A bare appended unit reads as part of the street name to a
        # skip-trace vendor -- "219 Pleasure Point Rd B3" looks like a road
        # called "Rd B3". The USPS secondary-unit marker keeps it separable.
        "Property Street": l.street + (f" # {l.unit}" if l.unit else ""),
        "Property City": l.city,
        "Property State": (l.state or state).upper(),
        "Property Zip Code": l.zip,
        "Foreclosure Case Number": l.case_number,
    } for l in listings]

    name = f"{state_name(state).lower().replace(' ', '_')}_skiptrace_{run_date}.csv"
    path = _write_rows(Path(out_dir) / name, SKIPTRACE_COLUMNS, rows)
    check_skiptrace_csv(path, state, expected_rows=len(rows))
    return path


def check_skiptrace_csv(path: Path, state: str, *, expected_rows: int) -> None:
    """Re-read the file just written and prove it is uploadable.

    Checking the object in memory would only prove the writer agrees with
    itself. Reading the bytes back catches an encoding problem, a column that
    drifted, or a row count that does not match what was intended -- and "the
    file is wrong" is a different operator action from "a source is down",
    which is why it raises rather than returning a warning.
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
        if header != SKIPTRACE_COLUMNS:
            raise SkipTraceCheckFailed(
                f"{path.name} header is {header}, expected {SKIPTRACE_COLUMNS}")
        rows = list(reader)

    if len(rows) != expected_rows:
        problems.append(f"wrote {expected_rows} rows but read back {len(rows)}")

    want_state = state.upper()
    for i, row in enumerate(rows, start=2):
        note, street, city, st, zipcode, _case = row
        where = f"line {i}"
        if not street.strip():
            problems.append(f"{where}: empty Property Street")
        if not city.strip():
            problems.append(f"{where}: empty Property City")
        if st.strip().upper() != want_state:
            problems.append(f"{where}: Property State is {st!r}, expected {want_state!r}")
        if not _re.fullmatch(r"\d{5}", zipcode.strip()):
            problems.append(f"{where}: Property Zip Code {zipcode!r} is not 5 digits")
        if not _re.match(r"^.+ Count(y|ies), [A-Z]{2} Foreclosure Sale "
                         r"\d{2}-\d{2}-\d{4}", note.strip()):
            problems.append(f"{where}: Notes does not match the agreed form: {note!r}")

    if problems:
        head = problems[:10]
        more = f" (and {len(problems) - len(head)} more)" if len(problems) > len(head) else ""
        raise SkipTraceCheckFailed(
            f"{path.name} failed its self-check: " + "; ".join(head) + more)


def write_needs_review(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_needs_review.csv", NEEDS_REVIEW_COLUMNS, rows)


def write_suppressed(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_suppressed.csv", SUPPRESSED_COLUMNS, rows)


def write_updates(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_updates.csv", UPDATE_COLUMNS, rows)


def write_merge_map(rows: list, out_dir: Path) -> Path:
    return _write_rows(Path(out_dir) / "_merge_map.csv", MERGE_MAP_COLUMNS, rows)
