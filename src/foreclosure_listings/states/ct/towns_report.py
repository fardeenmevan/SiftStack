"""Towns report: every distinct Connecticut town found in the last 21 days of public notices.

    python src/foreclosure_listings/states/ct/towns_report.py
    python src/foreclosure_listings/states/ct/towns_report.py --from-snapshot <dir-or-html>   # offline

Reuses the ct_public_notices fetch and parse helpers, so it reads exactly what the
pipeline reads. Writes ``output/foreclosure_listings/Connecticut/CT_Public_Notice_Towns_<run date>.csv``
(town, how it was resolved, number of distinct sale notices, number of newspaper
publications, notice types) and prints the same table. Connecticut towns are reported as
"counties" in the Notes column (see the pack docstring), so this is the list of those names.
"""

import argparse
import csv
import datetime as dt
import sys
from collections import defaultdict
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from foreclosure_listings import snapshots, transports  # noqa: E402
from foreclosure_listings.models import FetchContext  # noqa: E402
from foreclosure_listings.states.ct.sources import ct_public_notices as src  # noqa: E402

OUT_DIR = _SRC.parent / "output" / "foreclosure_listings" / "Connecticut"


def summarize(result: dict) -> list:
    by = defaultdict(lambda: {"notices": 0, "cards": 0, "kinds": defaultdict(int), "published": set(), "how": ""})
    for r in result["rows"]:
        name = r["town"] or "(no town in notice)"
        t = by[name]
        t["notices"] += 1
        t["cards"] += r["cards"]
        t["kinds"][r["kind"]] += 1
        if r["town_as_published"]:
            t["published"].add(r["town_as_published"])
        t["how"] = t["how"] or r["how"]
    rows = []
    for town, t in by.items():
        rows.append({
            "town": town, "resolution": t["how"],
            "sale_notices": t["notices"], "publications": t["cards"],
            "types": "; ".join(f"{k} {v}" for k, v in sorted(t["kinds"].items())),
            "as_published": "; ".join(sorted(t["published"])),
        })
    rows.sort(key=lambda r: (-r["sale_notices"], r["town"]))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from-snapshot", help="a saved rendered .html (or a directory of them) instead of fetching")
    args = ap.parse_args(argv)
    run_date = dt.date.today().isoformat()

    if args.from_snapshot:
        p = Path(args.from_snapshot)
        files = sorted(p.glob("*.html")) if p.is_dir() else [p]
        docs = [snapshots.make_doc(src.SPEC.key, "html", src.SITE, f.read_bytes(), seq=i)
                for i, f in enumerate(files)]
    else:
        ctx = FetchContext(state="CT", run_date=run_date, window_start=dt.date.today(),
                           playwright=transports.PlaywrightTransport())
        docs = src.fetch(ctx)

    result = src.town_rows(docs)
    rows = summarize(result)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"CT_Public_Notice_Towns_{run_date}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["town", "resolution", "sale_notices", "publications", "types", "as_published"])
        w.writeheader()
        w.writerows(rows)

    print(f"{result['cards']} notice cards in the last {src.LOOKBACK_DAYS} days "
          f"({', '.join(f'{k}: {v}' for k, v in sorted(result['per_keyword'].items()))}), "
          f"{result['sale_cards']} are sale notices")
    print(f"notice types: {dict(sorted(result['kinds'].items()))}")
    print(f"{len([r for r in rows if r['town'] != '(no town in notice)'])} distinct towns -> {path}\n")
    print(f"{'town':<20}{'how':<9}{'notices':>8}{'pubs':>6}  types")
    for r in rows:
        print(f"{r['town']:<20}{r['resolution']:<9}{r['sale_notices']:>8}{r['publications']:>6}  {r['types']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
