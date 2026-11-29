"""Collier County Clerk foreclosure sales (ShowCase calendar), addressed through
the Property Appraiser's free owner roll.

Collier has no RealForeclose site and the clerk publishes NO address for a sale:
only a case number, a plaintiff and defendants. So this source is two stages.

**Stage 1, the clerk (the part that is a win on its own).** ShowCaseWeb is an
Angular app over a JSON API that needs only an anonymous token (verified
2026-11-29: ``POST sci/account/authenticate {"username": "Public"}``, and the
page itself says ``captchaEnabled: 0``).

* ``sci/calendar/summary`` (event type "Foreclosure Sale") lists each sale day
  with a ``courtEventCount``.
* ``sci/calendar/details`` lists that day's cases. **The declared count equals
  the number of DISTINCT case numbers**, not rows: a case can appear as two
  event rows (17 declared, 19 rows on 2026-12-03). That equality is the
  completeness assertion; a day that returns fewer cases than it declared fails
  the fetch.
* ``sci/case/{sid}/parties`` gives the plaintiff and every defendant.

**Stage 2, the appraiser.** The brief was to search each defendant on
collierappraiser.com. That site's ``robots.txt`` and ``/llms.txt`` allow
assistants to use the Property Search only through its own pages at one parcel
per 10 seconds and send automated clients to the free bulk **Data Downloads**
instead, so the join is done against ``int_parcels_csv`` (owner ``LAST, FIRST``,
site address, ``UseCode``): same data, one request, nothing scripted against
the search. The file may be fetched by an automated client **once per day per
file per address**, so it is cached under ``_state/collier`` and never
re-requested the same day; a failed download falls back to the newest cached
copy and says so.

**Fetch and parse stay separate.** The roll is 168 MB unzipped, so ``fetch``
keeps only the rows whose owner could be one of today's defendants and stores
that slice (plus the 4 KB use-code table) as a snapshot. ``parse`` never touches
the network and ``--replay`` re-matches from the saved bytes.

**What counts as a match, and what does not.** An address is shipped only when
it is the one improved parcel best supported by the defendants, never a guess:

* a defendant matches a parcel when its surname tokens and first name are both
  on one of the owner lines (so "Lageman, Char P" matches ``LAGEMAN, CHAR P``);
* land-only parcels (UseCode description ``VACANT ...`` or no improvements) are
  dropped, per the brief;
* parcels are ranked by how many DIFFERENT defendants point at them (a spouse
  confirming the owner is the strongest signal), then by owner-occupied (the
  mailing address is the site address);
* a tie at the top is **ambiguous** and filtered with the candidates written
  into ``raw`` for a human, and a case with no matching parcel is filtered
  with that reason. Either way the case number is still in the snapshot and in
  ``python -m foreclosure_listings.states.fl.sources.collier --cases``.

Government, association, bank/lender and "unknown/tenant/heirs" defendants are
never matched: they are co-defendants, not the owner.
"""

import argparse
import csv
import io
import json
import logging
import re
import sys
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import (
    Listing, ParseOutcome, SourceFetchError,
)
from foreclosure_listings.states.fl import SOURCES
from foreclosure_listings.states.fl.counties import INDEX

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "collier")

SITE = "https://cms.collierclerk.com/ShowCaseWeb/"
API = SITE + "sci/"
EVENT_TYPE_NAME = "Foreclosure Sale"
COUNTY = INDEX.canonical("Collier")

APPRAISER = "https://www.collierappraiser.com"
DOWNLOADS_PAGE = f"{APPRAISER}/Main_Data/DataDownloads.html"
PARCELS_ZIP = "int_parcels_csv.zip"
USECODES_ZIP = "int_usecodes_csv.zip"

LOOKAHEAD_DAYS = 180
CHUNK_DAYS = 60
MIN_ROLL_ROWS = 100_000          # the roll has ~298k; far fewer means a truncated file
KEEP_CACHE_DAYS = 7
MAX_ROLL_AGE_DAYS = 7        # reuse a cached roll this old rather than download another

SLICE_COLS = [
    "ParcelId", "Folio", "OwnerLine1", "OwnerLine2", "OwnerLine3", "OwnerLine4",
    "OwnerLine5", "OwnerCity", "OwnerState", "OwnerZip", "UseCode",
    "ImprovementsJustValue", "SiteStreetNumber", "SiteStreetName", "SiteStreetAddress",
    "SiteUnit", "SiteCity", "SiteZipCode", "TotalAcres", "TaxYear",
]

# Defendants that are co-defendants, never the owner of the foreclosed house.
_NOT_OWNER_RX = re.compile(
    r"\b(UNKNOWN|TENANTS?|PARTIES IN POSSESSION|HEIRS|BENEFICIARIES|DEVISEES|GRANTEES|"
    r"ASSIGNEES|LIENORS|CREDITORS|UNITED STATES|STATE OF|CLERK|DEPARTMENT|DEPT|"
    r"INTERNAL REVENUE|SECRETARY|COUNTY|CITY OF|ASSOCIATION|ASSOC|HOMEOWNERS?|"
    r"CONDOMINIUM|CONDO|BANK|MORTGAGE|MERS|CREDIT UNION|FINANCIAL|SAVINGS|LENDING|"
    r"CAPITAL ONE|HOUSING|FUND|TRUSTEE|DISTRICT|AUTHORITY|SERVICING|LOAN)\b", re.I)
_SUFFIXES = {"JR", "SR", "II", "III", "IV", "V", "ESQ"}
_ENTITY_STOP = {"LLC", "L", "C", "INC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LP",
                "LLP", "PLLC", "PA", "THE", "TRUST", "OF"}


# ── names (pure) ───────────────────────────────────────────────────────


def tokens(text: str) -> list:
    """Upper-case alphanumeric tokens. Backslash-free on purpose (see CLAUDE.md)."""
    cleaned = "".join(c if c.isalnum() else " " for c in (text or "").upper())
    return cleaned.split()


def entity_key(text: str) -> str:
    return " ".join(t for t in tokens(text) if t not in _ENTITY_STOP)


def classify_party(party: dict):
    """``("person", (last_tokens, first))``, ``("entity", key)`` or ``(None, "")``."""
    last = (party.get("lastName") or "").strip()
    first = (party.get("firstName") or "").strip()
    full = (party.get("fullName") or last).strip()
    if not full or _NOT_OWNER_RX.search(full):
        return None, ""
    if first:
        lt = [t for t in tokens(last) if t not in _SUFFIXES]
        ft = tokens(first)
        if lt and ft:
            return "person", (tuple(lt), ft[0])
        return None, ""
    key = entity_key(full)
    return ("entity", key) if len(key) >= 4 else (None, "")


def owner_lines(row: dict) -> list:
    """The name lines of an owner block: OwnerLine1-3 up to the first address-looking line."""
    out = []
    for col in ("OwnerLine1", "OwnerLine2", "OwnerLine3"):
        v = (row.get(col) or "").strip()
        if not v:
            continue
        if out and (v[:1].isdigit() or v.upper().startswith(("PO BOX", "P O BOX", "C/O"))):
            break
        out.append(v)
    return out


def party_matches(kind: str, key, lines: list) -> bool:
    for line in lines:
        tk = set(tokens(line))
        if kind == "person":
            last, first = key
            if set(last) <= tk and first in tk:
                return True
        elif entity_key(line) == key:
            return True
    return False


def is_land_only(row: dict, usecodes: dict) -> bool:
    desc = usecodes.get(str(row.get("UseCode") or "").strip(), "").upper()
    try:
        improved = float(row.get("ImprovementsJustValue") or 0) > 0
    except ValueError:
        improved = False
    return desc.startswith("VACANT") or not improved


def owner_occupied(row: dict) -> bool:
    mail = set()
    for col in ("OwnerLine2", "OwnerLine3", "OwnerLine4", "OwnerLine5"):
        mail |= set(tokens(row.get(col) or ""))
    number = (row.get("SiteStreetNumber") or "").strip()
    name = tokens(row.get("SiteStreetName") or "")
    return bool(number) and number in mail and bool(name) and set(name) <= mail


# ── the appraiser's bulk files ─────────────────────────────────────────


def _download(session, name: str, dest: Path) -> None:
    """Fetch one bulk zip through the appraiser's own download page. Raises on any doubt."""
    page = session.get(DOWNLOADS_PAGE, timeout=60)
    page.raise_for_status()
    m = re.search(r'href="(downloadgdfile\.asp\?[^"]*file=' + re.escape(name) + r'[^"]*)"', page.text)
    if not m:
        raise SourceFetchError(f"no download link for {name} on the appraiser's Data Downloads page")
    href = m.group(1).replace("&amp;", "&")
    resp = session.get(f"{APPRAISER}/Main_Data/{href}", timeout=300)
    resp.raise_for_status()
    body = resp.content
    if body[:2] != b"PK":
        raise SourceFetchError(f"{name} did not download as a zip (got {len(body)} bytes)")
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(body)
    tmp.replace(dest)


def ensure_roll(state_dir: Path, run_date: str, session=None, max_age_days: int = MAX_ROLL_AGE_DAYS):
    """``(parcels_zip, usecodes_zip, file_date, warning)``; paths are None if nothing usable.

    Reuses any cached copy no older than ``max_age_days`` (owners change slowly and a new
    case's defendant is its long-standing owner), so a normal day downloads nothing. The
    appraiser allows an automated client one request per file per day and blocks addresses
    that exceed it. A failed download falls back to the newest cached copy and says so.
    """
    folder = Path(state_dir) / "collier"
    folder.mkdir(parents=True, exist_ok=True)
    run = datetime.strptime(run_date, "%Y-%m-%d")
    warning = ""
    paths = {}
    for name in (PARCELS_ZIP, USECODES_ZIP):
        stem = name.rsplit("_csv.zip", 1)[0]
        cached = sorted(folder.glob(f"{stem}_*.zip"))
        newest = cached[-1] if cached else None
        age = None
        if newest is not None:
            try:
                age = (run - datetime.strptime(newest.stem.rsplit("_", 1)[-1], "%Y-%m-%d")).days
            except ValueError:
                age = None
        if newest is not None and age is not None and age <= max_age_days:
            paths[name] = newest
            continue
        today = folder / f"{stem}_{run_date}.zip"
        try:
            if session is None:
                import requests
                session = requests.Session()
                session.headers["User-Agent"] = "Mozilla/5.0 (compatible; SiftStack foreclosure listings)"
            _download(session, name, today)
            time.sleep(10)          # the site's own pace; also keeps two downloads apart
            paths[name] = today
        except Exception as exc:   # noqa: BLE001 - degrade, say so, keep the case numbers
            warning += f"; appraiser {name} not downloaded ({type(exc).__name__}: {exc})"
            if newest is not None:
                paths[name] = newest
                warning += f"; using the cached {newest.name}"
    cutoff = (run - timedelta(days=KEEP_CACHE_DAYS * 4)).strftime("%Y-%m-%d")
    for f in folder.glob("int_*.zip"):
        if f.stem.rsplit("_", 1)[-1] < cutoff:
            f.unlink(missing_ok=True)
    p, u = paths.get(PARCELS_ZIP), paths.get(USECODES_ZIP)
    file_date = p.stem.rsplit("_", 1)[-1] if p else ""
    return p, u, file_date, warning.strip("; ")


def read_usecodes(zip_path: Path) -> dict:
    with zipfile.ZipFile(zip_path) as z:
        text = z.read(z.namelist()[0]).decode("utf-8-sig", errors="replace")
    return {r["UseCode"].strip(): r["Description"].strip() for r in csv.DictReader(io.StringIO(text))}


def slice_roll(zip_path: Path, wanted: list) -> tuple:
    """``(csv_text, rows_scanned)``: roll rows whose owner could be one of ``wanted``.

    ``wanted`` is a list of ``(kind, key)`` from ``classify_party``. Loose on
    purpose (a superset); ``parse`` does the scoring.
    """
    csv.field_size_limit(10_000_000)
    by_last, entities = {}, set()
    for kind, key in wanted:
        if kind == "person":
            for t in key[0]:
                by_last.setdefault(t, []).append((kind, key))
        else:
            entities.add(key)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(SLICE_COLS)
    scanned = 0
    with zipfile.ZipFile(zip_path) as z:
        with z.open(z.namelist()[0]) as fh:
            rd = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig", errors="replace", newline=""))
            missing = [c for c in SLICE_COLS if c not in (rd.fieldnames or [])]
            if missing:
                raise SourceFetchError(f"the appraiser's parcel file lost column(s) {missing}; layout changed")
            for row in rd:
                scanned += 1
                lines = owner_lines(row)
                if not lines:
                    continue
                tk = set()
                for line in lines:
                    tk |= set(tokens(line))
                hit = any(party_matches(k, key, lines)
                          for t in tk if t in by_last for k, key in by_last[t])
                if not hit and entities:
                    hit = any(entity_key(line) in entities for line in lines)
                if hit:
                    w.writerow([row.get(c, "") for c in SLICE_COLS])
    if scanned < MIN_ROLL_ROWS:
        raise SourceFetchError(f"the appraiser's parcel file had only {scanned} rows; truncated")
    return out.getvalue(), scanned


# ── fetch ──────────────────────────────────────────────────────────────

CACHE_NAME = "case_cache.json"          # every case ever resolved, so a case is matched ONCE
MANUAL_NAME = "manual_matches.csv"      # operator-confirmed addresses; always win
RETRY_UNRESOLVED_DAYS = 14              # an unmatched case is retried after this long
FOOTNOTE_URL = "https://cms.collierclerk.com/"


def _mdy(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def _time_label(iso: str) -> str:
    dt = datetime.fromisoformat(iso[:19])
    return dt.strftime("%I:%M %p").lstrip("0")


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_manual(folder: Path):
    """``({case_base: row}, raw_bytes)`` from ``manual_matches.csv`` (may not exist).

    Columns: ``case_number, parcel, street, unit, city, zip, owner``. ``case_number`` may be
    the base ("11-2026-CC-002270"); it matches the full number by prefix. Written by hand from
    what an operator confirmed on the appraiser's site.
    """
    path = folder / MANUAL_NAME
    if not path.exists():
        return {}, b""
    raw = path.read_bytes()
    rows = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        base = (r.get("case_number") or "").strip()
        if base and (r.get("street") or "").strip():
            rows[base] = r
    return rows, raw


def manual_for(case_number: str, manual: dict):
    for base, row in manual.items():
        if case_number.startswith(base):
            return row
    return None


def manual_result(row: dict) -> dict:
    city = normalize.clean_text(row.get("city", ""))
    return {"status": "addressed", "source": "manual",
            "street": normalize.standardize_street(normalize.clean_text(row["street"]).title()),
            "unit": normalize.clean_text(row.get("unit", "")),
            "city": city.title() if city.isupper() else city,
            "zip": (row.get("zip") or "").strip()[:5],
            "parcel": (row.get("parcel") or "").strip(), "owner": row.get("owner", ""),
            "use": "", "matched_defendants": 0, "owner_occupied": False,
            "warnings": [], "reason": "", "candidates": []}


def resolve_case(ps: list, roll: list, usecodes: dict) -> dict:
    """Pure: the parcel decision for one case, as a JSON-able dict."""
    wanted = []
    for i, p in enumerate(p for p in ps if p.get("partyType") == "Defendant"):
        kind, key = classify_party(p)
        if kind:
            wanted.append((i, kind, key))
    base = {"status": "unresolved", "source": "auto", "reason": "", "candidates": [], "warnings": []}
    if not wanted:
        return {**base, "reason": "no defendant is a person or company that could own the house"}

    cands = {}
    for row in roll:
        lines = owner_lines(row)
        hit = {i for i, kind, key in wanted if party_matches(kind, key, lines)}
        if hit:
            cands[row["Folio"] or row["ParcelId"]] = (row, hit)
    if not cands:
        return {**base, "reason": "no parcel in the appraiser's owner roll matches any defendant"}

    improved = {k: v for k, v in cands.items() if not is_land_only(v[0], usecodes)}
    if not improved:
        return {**base, "reason": f"only land parcels match the defendants ({len(cands)}); land is not marketed"}

    def score(v):
        return (len(v[1]), owner_occupied(v[0]))

    ranked = sorted(improved.values(), key=score, reverse=True)
    top = ranked[0]
    tied = [v for v in ranked if score(v) == score(top)]
    if len(tied) > 1:
        return {**base, "reason": f"ambiguous: {len(tied)} improved parcels fit the defendants equally "
                                  f"(candidates are in the row's raw); not guessed",
                "candidates": [{"parcel": v[0]["Folio"], "owner": v[0]["OwnerLine1"],
                                "address": v[0]["SiteStreetAddress"]} for v in tied[:10]]}

    row, hit = top
    city = normalize.clean_text(row.get("SiteCity", ""))
    occ = owner_occupied(row)
    warnings = []
    if len(hit) == 1 and not occ:
        warnings.append("matched on ONE defendant name and the owner does not live there; verify")
    return {**base, "status": "addressed",
            "street": normalize.standardize_street(normalize.clean_text(row["SiteStreetAddress"]).title()),
            "unit": normalize.clean_text(row.get("SiteUnit", "")),
            "city": city.title() if city.isupper() else city,
            "zip": (row.get("SiteZipCode") or "").strip()[:5],
            "parcel": (row.get("Folio") or row.get("ParcelId") or "").strip(),
            "owner": row.get("OwnerLine1", ""), "use": usecodes.get(str(row.get("UseCode")).strip(), ""),
            "matched_defendants": len(hit), "owner_occupied": occ, "warnings": warnings}


def apply_result(listing, result: dict) -> None:
    listing.raw["matched_by"] = ("operator-confirmed (manual_matches.csv)" if result.get("source") == "manual"
                                 else "appraiser bulk owner roll")
    if result.get("status") != "addressed":
        listing.raw["candidates"] = result.get("candidates", [])
        return
    listing.street, listing.unit = result["street"], result.get("unit", "")
    listing.city, listing.zip = result["city"], result["zip"]
    listing.raw.update({"parcel_id": result.get("parcel", ""), "owner_of_record": result.get("owner", ""),
                        "use": result.get("use", ""), "matched_defendants": result.get("matched_defendants", 0),
                        "owner_occupied": result.get("owner_occupied", False)})
    listing.warnings.extend(result.get("warnings", []))


def _address_for(listing, ps, roll, usecodes):
    """Resolve and apply in one step. Returns ``(street, "")`` or ``("", reason)``."""
    result = resolve_case(ps, roll, usecodes)
    apply_result(listing, result)
    return result.get("street", ""), result.get("reason", "")


def fetch(ctx):
    from foreclosure_listings import snapshots, writers

    key = SPEC.key
    http = ctx.http
    folder = Path(writers.STATE_ROOT) / "collier"
    folder.mkdir(parents=True, exist_ok=True)
    # The token response carries a bearer secret and a connection string, so it is
    # requested on the raw session and never becomes a snapshot.
    auth = http.session.post(API + "account/authenticate", json={"username": "Public"}, timeout=45)
    if auth.status_code != 200 or "access_token" not in auth.text:
        raise SourceFetchError(f"ShowCase anonymous login failed: HTTP {auth.status_code}")
    hdr = {"Authorization": "Bearer " + auth.json()["access_token"], "Accept": "application/json"}

    docs, seq = [], 0

    def get(url, role, **kw):
        nonlocal seq
        d = http.get(key, url, headers=hdr, kind="json", seq=seq, **kw)
        d.request["role"] = role
        seq += 1
        return d

    types = get(API + "courteventtypes/list", "event_types")
    docs.append(types)
    tid = next((t["courtEventTypeID"] for t in json.loads(types.text)
                if (t.get("eventType") or "").strip().lower() == EVENT_TYPE_NAME.lower()), None)
    if tid is None:
        raise SourceFetchError(f"the court event type {EVENT_TYPE_NAME!r} is gone from ShowCase")

    days = {}
    cursor, horizon = ctx.window_start, ctx.window_start + timedelta(days=LOOKAHEAD_DAYS)
    while cursor <= horizon:
        chunk_end = min(cursor + timedelta(days=CHUNK_DAYS), horizon)
        s = get(API + "calendar/summary", "summary",
                params=dict(eventDate=_mdy(cursor), eventEndDate=_mdy(chunk_end), startTime="",
                            view=2, maxPerDay=6, courtEventTypeID=tid))
        docs.append(s)
        for ev in json.loads(s.text):
            if ev.get("totalSummary"):
                continue
            if datetime.fromisoformat(ev["courtEventDate"][:19]).date() >= ctx.window_start:
                days[(ev["courtEventDate"], ev["courtLocationID"])] = ev
        cursor = chunk_end + timedelta(days=1)

    case_sids = {}
    for (iso, loc), ev in sorted(days.items()):
        d = get(API + "calendar/details", "details",
                params=dict(searchDate=iso[:10], startTime=_time_label(iso), courtLocationID=loc,
                            courtEventTypeID=tid, eventView=0, title=ev.get("courtEvent", "")))
        cases = {r["caseNumber"]: r["sid"] for r in json.loads(d.text)}
        declared = ev.get("courtEventCount")
        if declared is not None and len(cases) < declared:
            raise SourceFetchError(f"{iso[:10]}: the calendar declared {declared} cases but "
                                   f"the day list carried {len(cases)}")
        d.request.update({"declared": declared, "day": iso})
        docs.append(d)
        case_sids.update(cases)

    # ── which cases still need an address ──────────────────────────────
    # A case is resolved ONCE and remembered, so a normal day (a few new cases) costs a
    # handful of requests and no owner-roll download at all.
    cache = _load_json(folder / CACHE_NAME)
    manual, manual_raw = load_manual(folder)
    today = date.fromisoformat(ctx.run_date)

    def age(entry):
        try:
            return (today - date.fromisoformat(entry.get("resolved_on", ""))).days
        except ValueError:
            return 10 ** 6

    entries, need = {}, []
    for cn in sorted(case_sids):
        m = manual_for(cn, manual)
        hit = cache.get(cn)
        if m is not None:
            mr = manual_result(m)
            same = (hit is not None and hit["result"].get("source") == "manual"
                    and hit["result"].get("street") == mr["street"]
                    and hit["result"].get("unit") == mr["unit"])
            if same:
                entries[cn] = hit
                continue
            need.append(cn)
        elif hit and (hit["result"]["status"] == "addressed" or age(hit) < RETRY_UNRESOLVED_DAYS):
            entries[cn] = hit
        else:
            need.append(cn)

    status = {"new_cases": len(need), "cached_cases": len(entries)}
    parties = {}
    for cn in need:
        p = get(f"{API}case/{case_sids[cn]}/parties", "parties")
        p.request["case_number"] = cn
        docs.append(p)
        parties[cn] = json.loads(p.text)

    auto = [cn for cn in need if manual_for(cn, manual) is None]
    roll, usecodes, roll_ok = [], {}, False
    wanted = []
    for cn in auto:
        for party in parties[cn]:
            if party.get("partyType") == "Defendant":
                kind, k = classify_party(party)
                if kind:
                    wanted.append((kind, k))
    if wanted:
        pz, uz, file_date, warning = ensure_roll(writers.STATE_ROOT, ctx.run_date)
        if pz and uz:
            text, scanned = slice_roll(pz, wanted)
            roll = list(csv.DictReader(io.StringIO(text)))
            usecodes = read_usecodes(uz)
            roll_ok = True
            status.update(file_date=file_date, rows_scanned=scanned, warning=warning)
        else:
            status.update(error=warning or "the appraiser's owner roll could not be fetched")

    for cn in need:
        ps = parties[cn]
        plaintiff = "; ".join(p.get("fullName") or p.get("lastName", "") for p in ps
                              if (p.get("partyType") or "").startswith("Plaintiff"))
        defendants = [p.get("fullName") or p.get("lastName", "") for p in ps if p.get("partyType") == "Defendant"]
        m = manual_for(cn, manual)
        can_match = any(d.get("partyType") == "Defendant" and classify_party(d)[0] for d in ps)
        if m is not None:
            result = manual_result(m)
        elif roll_ok or not can_match:
            result = resolve_case(ps, roll, usecodes)
        else:
            # The roll was unavailable: report it, but do NOT remember it, so the next run retries.
            entries[cn] = {"resolved_on": ctx.run_date, "plaintiff": plaintiff, "defendants": defendants,
                           "result": {"status": "unresolved", "source": "auto", "candidates": [],
                                      "warnings": [], "reason": "no address yet: the appraiser's owner roll "
                                                                "was not available"}}
            continue
        entries[cn] = cache[cn] = {"resolved_on": ctx.run_date, "plaintiff": plaintiff,
                                   "defendants": defendants, "result": result}
    (folder / CACHE_NAME).write_text(json.dumps(cache, indent=1), encoding="utf-8")

    resolved = snapshots.make_doc(key, "json", SITE, json.dumps(entries).encode(), seq=seq, transport="http")
    resolved.request["role"] = "resolved"
    seq += 1
    docs.append(resolved)
    if manual_raw:
        md = snapshots.make_doc(key, "text", f"file://{MANUAL_NAME}", manual_raw, seq=seq, transport="http")
        md.request["role"] = "manual"
        seq += 1
        docs.append(md)
    st = snapshots.make_doc(key, "json", DOWNLOADS_PAGE, json.dumps(status).encode(), seq=seq, transport="http")
    st.request["role"] = "roll_status"
    docs.append(st)
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def _by_role(docs, role):
    return [d for d in docs if d.request.get("role") == role]


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    detail_docs = _by_role(docs, "details")
    resolved_doc = next(iter(_by_role(docs, "resolved")), None)
    if not detail_docs or resolved_doc is None:
        out.shape_errors.append("no day list or no resolved-case document was fetched")
        return out
    resolved = json.loads(resolved_doc.text)
    status = {}
    for d in _by_role(docs, "roll_status"):
        status = json.loads(d.text)
    if status.get("file_date"):
        out.notes.append(f"{status.get('new_cases', 0)} new case(s) addressed from the appraiser's owner roll "
                         f"dated {status['file_date']}" + (f" ({status['warning']})" if status.get("warning") else ""))
    elif status.get("error"):
        out.notes.append(f"NO ADDRESSES for new cases this run: {status['error']}. Retried next run.")
    else:
        out.notes.append(f"{status.get('cached_cases', 0)} case(s) already resolved on earlier runs; "
                         f"{status.get('new_cases', 0)} new (no owner roll needed)")

    seen, index, total_declared = set(), 0, 0
    for dd in detail_docs:
        try:
            rows = json.loads(dd.text)
        except ValueError:
            out.shape_errors.append("a day list was not valid JSON")
            return out
        if rows and not {"caseNumber", "sid", "courtEventDate"} <= set(rows[0]):
            out.shape_errors.append("the day list lost caseNumber/sid/courtEventDate")
            return out
        total_declared += int(dd.request.get("declared") or 0)
        first = {}
        for r in rows:
            first.setdefault(r["caseNumber"], r)
        for case_number, ev in first.items():
            out.rows_seen += 1
            index += 1
            sale = datetime.fromisoformat(ev["courtEventDate"][:19])
            entry = resolved.get(case_number)
            listing = Listing(
                source=SPEC.key, snapshot_sha=dd.sha256, row_index=index, county=COUNTY,
                sale_date=sale.date(), sale_date_raw=ev["courtEventDate"], state="FL",
                case_number=case_number, sale_time=sale.strftime("%I:%M %p").lstrip("0") + " ET",
                place_of_sale=f"{ev.get('courtLocation', '')} {ev.get('courtRoom', '')}".strip(),
                listing_url=FOOTNOTE_URL,
                raw={"case_status": ev.get("caseStatus", ""), "sid": ev["sid"],
                     "plaintiff": (entry or {}).get("plaintiff") or (ev.get("name") or "").strip(" ,"),
                     "defendants": (entry or {}).get("defendants", []), "judge": ev.get("judgeName", "")},
            )
            if sale.date() < ctx.window_start:
                listing.filter_reason = "sale is before the lead window"
                out.filtered.append(listing)
                continue
            if entry is None:
                listing.filter_reason = "no address yet: this case was not resolved"
                out.filtered.append(listing)
                continue
            result = entry["result"]
            apply_result(listing, result)
            if result["status"] != "addressed":
                listing.filter_reason = result["reason"]
                out.filtered.append(listing)
                continue
            adapters.emit(out, listing, ctx, seen, sha=resolved_doc.sha256)

    out.declared_total = total_declared or None
    out.header_seen = ["caseNumber", "sid", "courtEventDate"]
    return out


# ── command line: the case list on its own ─────────────────────────────


def main(argv=None) -> int:
    """Write every upcoming case with plaintiff, defendants and the address match."""
    ap = argparse.ArgumentParser(description="Collier foreclosure sale cases (and addresses when found)")
    ap.add_argument("--out", default="", help="CSV path (default: output/collier_cases_<date>.csv)")
    args = ap.parse_args(argv)

    import config
    from foreclosure_listings import transports
    from foreclosure_listings.models import FetchContext, ParseContext

    today = date.today()
    fctx = FetchContext(state="FL", run_date=today.isoformat(), window_start=today,
                        http=transports.HttpTransport(), logger=logger)
    docs = fetch(fctx)
    res = parse(docs, ParseContext(state="FL", run_date=fctx.run_date, window_start=today))

    path = Path(args.out) if args.out else Path(config.OUTPUT_DIR) / f"collier_cases_{today.isoformat()}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [(l, "") for l in res.listings] + [(l, l.filter_reason) for l in res.filtered]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Sale Date", "Time", "Case Number", "Plaintiff", "Defendants", "Parcel", "Address",
                    "City", "Zip", "Owner of Record", "Matched Defendants", "Owner Occupied",
                    "Warnings", "Candidates", "Status"])
        for l, why in sorted(rows, key=lambda r: (r[0].sale_date, r[0].case_number)):
            w.writerow([l.sale_date, l.sale_time, l.case_number, l.raw.get("plaintiff", ""),
                        " | ".join(l.raw.get("defendants", [])), l.raw.get("parcel_id", ""),
                        l.street + (f" # {l.unit}" if l.unit else ""), l.city, l.zip,
                        l.raw.get("owner_of_record", ""), l.raw.get("matched_defendants", ""),
                        l.raw.get("owner_occupied", ""), "; ".join(l.warnings),
                        " || ".join(f"{x['owner']} @ {x['address']} ({x['parcel']})"
                                    for x in l.raw.get("candidates", [])),
                        why or "addressed"])
    print(f"{res.rows_seen} cases (declared {res.declared_total}); {len(res.listings)} addressed, "
          f"{len(res.filtered)} not; wrote {path}")
    for n in res.notes:
        print("note:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
