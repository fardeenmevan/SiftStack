"""The Claude-review lane for notices regex cannot read with confidence.

Why this exists: New York notices are free text, and a few percent (co-op
share sales, long-form notices that bury the address, amended notices) defeat
any pattern. The obvious fix is an API call per notice. The team would rather
not connect an Anthropic API key just to parse notices, so the work is done by
Claude in the Claude Code session, which the existing subscription covers.

The loop:

    run.py --state NY            writes _state/ny/review_queue.jsonl
    python -m foreclosure_listings.states.ny.review --export
                                 prints each queued notice (id, reason, text)
    ...Claude reads them and writes a JSON verdict list...
    python -m foreclosure_listings.states.ny.review --apply verdicts.json
                                 validates and merges into review_results.json
    run.py --state NY --replay <today>
                                 re-parses with the verdicts; nothing is re-fetched

A verdict is data, never code, and it is VALIDATED here: a street must look
like a street, a date must parse and be plausible. Claude's answer is not
trusted any more than regex is.

Verdict shape (one object per notice id)::

    {"id": "...", "status": "ok" | "no_property_address" | "not_foreclosure_sale"
                            | "cancelled",
     "street": "52 Crestview Drive West", "city": "Pine City", "zip": "14871",
     "sale_date": "2026-12-16", "sale_time": "2:00 PM", "note": "why"}
"""

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

from foreclosure_listings import writers

DIR = writers.STATE_ROOT / "ny"
QUEUE = DIR / "review_queue.jsonl"
RESULTS = DIR / "review_results.json"

STATUSES = ("ok", "no_property_address", "not_foreclosure_sale", "cancelled")
MAX_TEXT = 4500          # enough for any real notice; ad-invoice wrappers are trimmed


def load_results(path: Path = RESULTS) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_queue(items: list, path: Path = QUEUE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for it in items:
            fh.write(json.dumps(it, ensure_ascii=False) + "\n")


def read_queue(path: Path = QUEUE) -> list:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


_HAS_NUMBER = re.compile(r"^\d")


def validate(v: dict, *, today: date | None = None) -> str:
    """"" when a verdict is acceptable, else the reason it is not."""
    today = today or date.today()
    if not isinstance(v, dict) or not v.get("id"):
        return "no id"
    st = v.get("status")
    if st not in STATUSES:
        return f"status must be one of {STATUSES}"
    if st != "ok":
        return ""
    street = (v.get("street") or "").strip()
    if not _HAS_NUMBER.match(street) or len(street) < 6:
        return f"street {street!r} does not look like a street address (needs a house number)"
    if re.search(r"\b(courthouse|court house|law (?:office|firm)|esq)\b", street, re.I):
        return f"street {street!r} looks like the courthouse or the attorney, not the property"
    try:
        d = datetime.strptime(v.get("sale_date", ""), "%Y-%m-%d").date()
    except ValueError:
        return f"sale_date {v.get('sale_date')!r} is not YYYY-MM-DD"
    if not (date(today.year - 1, 1, 1) <= d <= date(today.year + 2, 12, 31)):
        return f"sale_date {d} is implausible"
    z = (v.get("zip") or "").strip()
    if z and not re.fullmatch(r"\d{5}", z):
        return f"zip {z!r} is not 5 digits"
    return ""


def apply(path: str, results_path: Path = RESULTS) -> tuple:
    """Merge a verdict file. Returns (accepted, [(id, reason)])."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else raw.get("verdicts", [])
    results = load_results(results_path)
    bad, ok = [], 0
    for v in items:
        why = validate(v)
        if why:
            bad.append((v.get("id", "?") if isinstance(v, dict) else "?", why))
            continue
        results[v["id"]] = {k: v.get(k, "") for k in
                            ("status", "street", "city", "zip", "sale_date", "sale_time", "note")}
        results[v["id"]]["reviewed"] = datetime.now().isoformat(timespec="seconds")
        ok += 1
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    return ok, bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Review queue for New York notices")
    ap.add_argument("--export", action="store_true", help="print the queued notices")
    ap.add_argument("--apply", metavar="FILE", help="merge a verdict JSON file")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args(argv)
    if a.apply:
        ok, bad = apply(a.apply)
        print(f"accepted {ok}, rejected {len(bad)}")
        for i, why in bad:
            print(f"  REJECTED {i}: {why}")
        return 1 if bad else 0
    q = read_queue()
    done = load_results()
    pending = [x for x in q if x["id"] not in done]
    if a.status or not a.export:
        print(f"queue {len(q)}, already reviewed {len(q) - len(pending)}, pending {len(pending)}")
        return 0
    for x in pending:
        print(json.dumps(x, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
