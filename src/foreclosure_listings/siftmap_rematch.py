"""Second pass over a skip-trace file: match the rows SiftMap did not validate, fix what matches.

The pipeline's SiftMap stage (``siftmap_address``) leaves a row without an APN when it found no
match. Many of those are formatting problems a human fixes in seconds: "2454 N Luna Ave., Chicago"
with the city field holding "IL 60639.", "5N875 MILLSTONE DR" with the city split as "St" /
"Charles", a city glued to the street, a condo unit written "# 1S". This tool repairs those for
matching only, runs the hand-tested matcher from ``sift_address_check`` (APN-free here: house number
+ fuzzy street name + exact unit + ZIP/city/county agreement, one clear winner or nothing), and then:

* a MATCHED row ships SiftMap's own street, city, ZIP and APN, and loses any REVIEW flag;
* an UNMATCHED row stays exactly as the source printed it, is moved to the top and carries a
  ``REVIEW ADDRESS (...)`` prefix with the closest SiftMap address when there is one.

Nothing is guessed: a match is accepted only when SiftMap's county equals the county named in the
row's Notes, so a same-named street in another county cannot win.

    python src/foreclosure_listings/siftmap_rematch.py <state skiptrace csv>            # report only
    python src/foreclosure_listings/siftmap_rematch.py <csv> --write \
        --all-states <All_States csv> --need-review <Need_review csv>

``--all-states`` / ``--need-review`` keep the combined files consistent: clean rows live in the
all-states file, flagged rows in the review file (with the reason in its own column).
"""

import argparse
import csv
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))          # src/

COLS = ["Notes", "Property Street", "Property City", "Property State",
        "Property Zip Code", "Foreclosure Case Number", "APN"]
_REVIEW_RE = re.compile(r"^REVIEW ADDRESS \(([^)]*)\)\.\s*")
_GLUED = re.compile(r"^\s*(?:IL|ILLINOIS)\s*(\d{5})\b[.\s]*$", re.I)
_CITY_PREFIX = {"ST", "SAINT", "MT", "MOUNT", "PORT", "FORT", "LAKE", "NEW", "NORTH", "SOUTH",
                "EAST", "WEST", "GLEN", "OAK", "PARK", "COUNTRY"}


def split_review(notes: str):
    """``(reason, clean notes)``; reason is "" for a row that was never flagged."""
    m = _REVIEW_RE.match(notes or "")
    return (m.group(1), notes[m.end():]) if m else ("", notes or "")


def repair(street: str, city: str, zip_: str, known_cities=frozenset()):
    """Best-effort ``(street, city, zip5)`` for MATCHING ONLY; the file keeps the source's text."""
    street = re.sub(r"\s+", " ", (street or "").strip()).rstrip(".,")
    city = (city or "").strip()
    zip_ = re.sub(r"\D", "", zip_ or "")[:5]

    m = _GLUED.match(city)
    if m:                                   # street holds "…Ave, Chicago"; city holds "IL 60639."
        zip_ = m.group(1)
        if "," in street:
            street, _, city = street.rpartition(",")
            street, city = street.strip().rstrip("."), city.strip()
        else:
            city = ""
    return street, city.strip(), zip_


_ABBREV = {"LK": "Lake", "BCH": "Beach", "HTS": "Heights", "SPGS": "Springs", "PK": "Park",
           "MT": "Mount", "PT": "Port", "FT": "Fort", "VLG": "Village"}


def _fix_split_city(street: str, city: str):
    """Undo a city that the source split across the street and city fields.

    "5N875 MILLSTONE DR St" + "Charles" -> "St Charles";
    "1125 N HICKORY TERRACE ROUND Lk" + "BEACH" -> street "...TERRACE", city "Round Lake Beach"
    (a street ending in an abbreviated city word: everything after the last real street suffix
    belongs to the city).
    """
    from foreclosure_listings.normalize import _SUFFIX
    toks = street.split()
    if toks and toks[-1].upper().strip(".") in _ABBREV and city:
        suffixes = {k.upper() for k in _SUFFIX} | set(_SUFFIX.values())
        for i in range(len(toks) - 2, 1, -1):
            if toks[i].upper().strip(".") in suffixes and toks[i].upper().strip(".") not in _ABBREV:
                tail = [_ABBREV.get(t.upper().strip("."), t) for t in toks[i + 1:]]
                return " ".join(toks[: i + 1]), " ".join(tail + [city])
    if len(toks) >= 4 and toks[-1].upper() in _CITY_PREFIX and city and city[0].isalpha():
        # Only when what is left still ends in a street suffix: "MILLSTONE DR" + "St" is a split
        # city, but "100 Main St" + "Chicago" is an ordinary street and must not be touched.
        suffixes = {k.upper() for k in _SUFFIX} | set(_SUFFIX.values())
        if toks[-2].upper().strip(".") in suffixes and toks[-2].upper().strip(".") not in _ABBREV:
            return " ".join(toks[:-1]), f"{toks[-1]} {city}"
    return street, city


def candidates(row: dict, known_cities):
    """Ordered ``(street, city, zip)`` attempts for one row."""
    from foreclosure_listings.states.il import addr as il_addr

    street, city, zip_ = repair(row["Property Street"], row["Property City"], row["Property Zip Code"])
    fixed = _fix_split_city(street, city)
    out = [(fixed[0], fixed[1], zip_), (street, city, zip_)]
    street, city = fixed
    if not city or not re.fullmatch(r"[A-Za-z .'-]+", city):
        s2, c2, z2, _flag = il_addr.split_street_city(f"{street} {zip_}".strip())
        if c2:
            out.append((s2, c2, z2 or zip_))
    # A trailing direction after the suffix ("309 HICKORY St N") and "Unit" spellings are handled
    # by sift_address_check.clean_src; a range ("6 -12 N LOCKWOOD") by its house-number list.
    return [t for i, t in enumerate(out) if t not in out[:i]]


def run_match(row: dict):
    """``("match", fields)`` or ``("miss", reason)`` for one row."""
    import sift_address_check as sc

    reason, notes = split_review(row["Notes"])
    county, nst = sc.notes_county(notes)
    state = (row["Property State"] or "IL").strip().upper()
    closest = ""
    for street, city, zip_ in candidates(row, None):
        if not re.match(r"^\d", street or ""):
            continue
        try:
            m = sc.match(street, city, state, sc.zip5(zip_), "", county)
        except Exception as exc:                       # an API failure is not a miss
            return "error", f"{type(exc).__name__}: {exc}"
        if m and m[2]:
            c, ca, d, how = m
            if county and d.get("county") and sc.cty(d["county"]) != sc.cty(county):
                continue
            # A source ZIP that SiftMap contradicts, with a different city as well, is a different
            # place that merely shares a county ("Johnston City 62951" vs "Carterville 62918").
            z5 = sc.zip5(zip_)
            if z5 and ca["postal_code"] != z5 and sc.toks(ca["city"]) != sc.toks(city)                     and not (set(sc.toks(city)) & set(sc.toks(ca["city"]))):
                closest = closest or ca.get("street", "") + ", " + ca["city"] + " " + ca["postal_code"]
                continue
            apn = (d.get("apn") or "").strip()
            if not apn:
                continue
            # "405-411 GRAY Blvd" names a span of numbers. Taking the span's FIRST number is the
            # convention here; a match on any other number is a different record, so it is held.
            rng = re.match(r"^\s*(\d+)\s*-\s*\d+\s", street)
            got = re.match(r"^\s*(\w+)", ca["street"])
            if rng and got and got.group(1).upper() != rng.group(1).upper():
                closest = closest or f"{ca['street']}, {ca['city']} {ca['postal_code']}"
                continue
            return "match", {"street": ca["street"], "city": ca["city"], "zip": ca["postal_code"],
                             "apn": apn, "how": how}
        try:
            near = sc.ac("%s, %s, %s %s" % (street, city, state, zip_), 1)
            if near and not closest:
                closest = near[0].get("address") or ""
        except Exception:
            pass
    return "miss", (f"SiftMap could not confirm this address (closest: {closest})" if closest
                    else "SiftMap could not confirm this address")


def rematch(rows, workers: int = 3):
    """Annotate ``rows`` in place: ``_status`` in match/miss/error plus ``_fields`` or ``_reason``."""
    for r in rows:
        r["_orig"] = (r["Property Street"], r["Property Zip Code"], r["Foreclosure Case Number"])
    todo = [r for r in rows if not (r.get("APN") or "").strip()]
    with ThreadPoolExecutor(workers) as pool:
        for r, (status, payload) in zip(todo, pool.map(run_match, todo)):
            r["_status"] = status
            r["_fields" if status == "match" else "_reason"] = payload
    return todo


def apply(rows):
    """Rewrite matched rows with SiftMap's address; flag the rest. Returns ``(clean, flagged)``."""
    clean, flagged = [], []
    for r in rows:
        status = r.get("_status")
        reason, notes = split_review(r["Notes"])
        if status == "match":
            f = r["_fields"]
            r.update({"Notes": notes, "Property Street": f["street"], "Property City": f["city"],
                      "Property State": "IL", "Property Zip Code": f["zip"], "APN": f["apn"]})
            clean.append(r)
        elif status in ("miss", "error"):
            why = r["_reason"] if status == "miss" else f"SiftMap lookup failed ({r['_reason']})"
            r["Notes"] = f"REVIEW ADDRESS ({why}). {notes}" if not reason else \
                f"REVIEW ADDRESS ({reason}; {why}). {notes}"
            flagged.append(r)
        elif reason:                                    # untouched row that was already flagged
            flagged.append(r)
        else:
            clean.append(r)
    return clean, flagged


def _read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write(path, rows, cols):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--write", action="store_true", help="save; default is a report only")
    ap.add_argument("--all-states", default="")
    ap.add_argument("--need-review", default="")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)

    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(os.path.dirname(os.path.dirname(_HERE)), ".env"))
    except ImportError:
        pass

    rows = _read(a.csv)
    todo = rematch(rows, a.workers)
    n_match = sum(r["_status"] == "match" for r in todo)
    n_err = sum(r["_status"] == "error" for r in todo)
    print(f"{len(rows)} rows, {len(todo)} without an APN: {n_match} matched, "
          f"{len(todo) - n_match - n_err} unmatched, {n_err} errors")
    for r in todo[:200]:
        if r["_status"] == "match":
            f = r["_fields"]
            print(f"  OK   {r['Property Street']} | {r['Property City']} {r['Property Zip Code']}  ->  "
                  f"{f['street']} | {f['city']} {f['zip']} | {f['apn']}  [{f['how']}]")
        else:
            print(f"  MISS {r['Property Street']} | {r['Property City']} {r['Property Zip Code']}  "
                  f"({r['_reason']})")
    if n_err:
        print("lookup errors: nothing written; re-run when SiftMap answers")
        return 1
    if not a.write:
        return 0

    clean, flagged = apply(rows)
    ordered = flagged + clean
    _write(a.csv, ordered, COLS)
    print(f"wrote {a.csv}: {len(flagged)} flagged on top, {len(clean)} clean")

    if a.all_states and a.need_review:
        # Keep the combined files consistent: clean rows live in all-states, flagged rows in the
        # review file (reason in its own column). Rows are identified by what the source printed.
        orig = {r["_orig"] for r in rows}

        def key(r):
            return (r["Property Street"], r["Property Zip Code"], r["Foreclosure Case Number"])

        combined = [r for r in _read(a.all_states) if key(r) not in orig]
        combined += [{k: r.get(k, "") for k in COLS} for r in clean]
        review = [r for r in _read(a.need_review) if key(r) not in orig]
        for r in flagged:
            reason, notes = split_review(r["Notes"])
            review.append({**{k: r.get(k, "") for k in COLS}, "Notes": notes, "Review Reason": reason})
        _write(a.all_states, combined, COLS)
        _write(a.need_review, review, COLS + ["Review Reason"])
        print(f"synced {a.all_states} ({len(combined)} rows) and {a.need_review} ({len(review)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
