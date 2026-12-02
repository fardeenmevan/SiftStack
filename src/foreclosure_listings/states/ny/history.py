"""Notice publication dates and sale-date changes, per property.

Column republishes each notice every week for about four weeks, and each
republication is its own record with its own ``publishedtimestamp``. A
foreclosure sale that is adjourned shows up as a LATER publication of the same
case with a different sale date. So both things the operator wants to track
fall out of grouping publications by case:

    first_published    the earliest publication we have ever seen for it
    publication_dates  every distinct publication date
    sale_dates         each sale date and the publication it first appeared in
    changes            every move of the sale date, and the publication that
                       first announced it

A daily run only fetches a short window, so what an earlier run learned is
persisted in ``_state/ny_notice_history.json`` and merged back in at parse
time. The merge happens in ``parse`` from a RawDoc, not from the disk, so a
replay of an old run is still deterministic.

Nothing here makes a network call.
"""

import csv
import json
import logging
from datetime import date
from pathlib import Path

from foreclosure_listings import normalize, writers

logger = logging.getLogger(__name__)

PATH = writers.STATE_ROOT / "ny_notice_history.json"

CSV_COLUMNS = [
    "Property Street", "Property City", "Property State", "Property Zip Code",
    "County", "Index No", "Plaintiff", "First Published", "Last Published",
    "Publication Count", "Publication Dates", "Current Sale Date",
    "Sale Date Changed", "Sale Date History", "Notice URL", "Status",
]


def _iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else (str(d) if d else "")


def group_key(county: str, index_no: str, street: str, unit: str, zip5: str) -> str:
    """A case number is the stable identity of a foreclosure action; an address
    is the fallback for the notices that print none."""
    if index_no:
        return f"{(county or '').lower()}|{index_no.lower()}"
    return "addr|" + normalize.property_key(street, unit, zip5)


def load(path: Path = PATH) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data.get("properties", {}) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def build_entry(prior: dict | None, notices: list) -> dict:
    """Fold one property's notices (each ``{published, sale_date, id, url}``)
    into its history entry, on top of whatever earlier runs recorded."""
    prior = prior or {}
    pubs = set(prior.get("publication_dates") or [])
    # (publication, sale date) of the most recent notice, kept across runs
    latest = (prior.get("latest") or {}).get("published", ""), (prior.get("latest") or {}).get("sale_date", "")
    seq = [tuple(x) for x in prior.get("sequence") or []]
    ids = set(prior.get("notice_ids") or [])
    # sale date -> earliest publication it appeared in
    first_pub = {x["sale_date"]: x["first_published"] for x in prior.get("sale_dates") or []}

    for n in notices:
        p, s = _iso(n["published"]), _iso(n["sale_date"])
        if p:
            pubs.add(p)
        ids.add(n["id"])
        if s and (s not in first_pub or p < first_pub[s]):
            first_pub[s] = p
        if p and s:
            seq.append((p, s))
            if (p, s) > latest:
                latest = (p, s)

    # Order the sale dates by when each was first announced; that sequence IS
    # the history, and a move shows up as a consecutive pair that differs.
    ordered = sorted(first_pub.items(), key=lambda kv: (kv[1], kv[0]))
    sale_dates = [{"sale_date": s, "first_published": p} for s, p in ordered]
    changes = [
        {"from": a["sale_date"], "to": b["sale_date"], "announced": b["first_published"]}
        for a, b in zip(sale_dates, sale_dates[1:])
    ]
    pub_list = sorted(pubs)
    # Walk the notices in publication order and collapse runs of the same date.
    # A date that comes BACK after a different one means two notices disagree
    # about when the sale is, which a person has to settle.
    seq = sorted(set(seq))
    walk = []
    for _p, s in seq:
        if not walk or walk[-1] != s:
            walk.append(s)
    conflict = len(walk) != len(set(walk))
    return {
        "first_published": pub_list[0] if pub_list else "",
        "last_published": pub_list[-1] if pub_list else "",
        "publication_dates": pub_list,
        "sale_dates": sale_dates,
        "changes": changes,
        # What the newspaper most recently told the public, not the date first
        # announced: a late republication of an older date is surfaced as a
        # conflict below instead of being quietly preferred or ignored.
        "current_sale_date": latest[1],
        "latest": {"published": latest[0], "sale_date": latest[1]},
        "sequence": [list(x) for x in seq],
        "conflict": conflict,
        "notice_ids": sorted(ids),
    }


def describe_changes(entry: dict) -> list:
    """Human sentences, used as Listing warnings."""
    out = []
    if entry.get("conflict"):
        out.append("CONFLICT: notices disagree about the sale date (a date returned after a different one was "
                   "published); using the most recently published, verify before calling")
    return out + [f"sale date moved {c['from']} -> {c['to']} (announced in the notice published {c['announced']})"
            for c in entry.get("changes", [])]


def save(properties: dict, path: Path = PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"properties": properties}, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _row(e: dict) -> dict:
    hist = "; ".join(f"{x['sale_date']} (first seen in notice published {x['first_published']})"
                     for x in e.get("sale_dates", []))
    return {
        "Property Street": e.get("street", ""), "Property City": e.get("city", ""),
        "Property State": "NY", "Property Zip Code": e.get("zip", ""),
        "County": e.get("county", ""), "Index No": e.get("index_no", ""),
        "Plaintiff": e.get("plaintiff", ""),
        "First Published": e.get("first_published", ""),
        "Last Published": e.get("last_published", ""),
        "Publication Count": len(e.get("publication_dates", [])),
        "Publication Dates": " | ".join(e.get("publication_dates", [])),
        "Current Sale Date": e.get("current_sale_date", ""),
        "Sale Date Changed": ("CONFLICT" if e.get("conflict") else "YES") if (e.get("changes") or e.get("conflict")) else "",
        "Sale Date History": hist,
        "Notice URL": e.get("url", ""),
        "Status": e.get("status", ""),
    }


def write_csv(properties: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted((_row(e) for e in properties.values()),
                  key=lambda r: (r["County"], r["Current Sale Date"], r["Property Street"]))
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return path
