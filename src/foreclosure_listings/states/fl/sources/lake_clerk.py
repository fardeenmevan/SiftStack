"""Lake County Clerk foreclosure sales: the clerk's calendar, then the owner roll.

Lake publishes NO address for a sale. The process Fardeen specified (2026-12-04):

1. **The Foreclosure Sales Calendar** (``lakecountyclerkfl.gov/.../foreclosure-sales-calendar/``)
   is a wrapper around an embedded ASP.NET page, ``foreclosurecalendar.lakecountyclerkfl.gov``.
   Every upcoming sale is one ``event_item``: "Tue, 12/8", the time, a link to
   ``sale_details.aspx?id=N`` and ``2025CA002898: PLAINTIFF vs DEFENDANT ET AL`` (the
   defendant text is cut short). **The date carries no year** ("Tue, 12/8"); the year is the
   one whose weekday matches (``infer_date``). A cancelled sale keeps its row with a red
   reason ("Canceled Order"), and a case that was cancelled and re-set appears twice. 2026-12-04:
   90 rows, 86 distinct cases, 10 cancelled.
2. **Court Records** (``courtrecords.lakecountyclerk.org``) is the same ShowCase product Collier
   runs. Its anonymous login is the lower-case user ``public`` (``Public`` fails, and failures are
   counted "1/3", so the name is never guessed). ``sci/case/search?CaseNumber=2025CA002898`` finds
   the case and ``sci/case/{sid}/parties`` gives the plaintiff and every defendant, split into first
   and last name. ShowCase's own calendar has no "Judicial Sale" events, so the sale list comes
   from step 1 only.
3. **The owner.** The brief was to search each defendant on the Property Appraiser's site
   (``lakecopropappr.com``). That site is behind a Cloudflare challenge that answers 403 even to
   ``robots.txt``, and a challenge is not something this pipeline works around. The same data is
   published by the Florida Department of Revenue's Data Portal as the county's **NAL tax roll**
   (``Lake 45 Final NAL 2026.zip``, 18 MB, 215,805 parcels: owner, site address, parcel id,
   land use, living area, homestead exemption). That file is read instead, once per 30 days.

**What counts as a match** (the same discipline as Collier, because a wrong house is worse than a
missing one): a defendant matches a parcel when its surname tokens AND first name are on the
owner line ("BISHOP RILEY & TIFFANY" matches Riley Bishop and Tiffany Bishop); AKA names are
stripped; co-defendants that are banks, associations, tenants, heirs and government are never
owners; land-only parcels are dropped; parcels are ranked by how many DIFFERENT defendants point
at them, then by middle-name / suffix agreement, then by agreement with the case's homestead / non-homestead type (ShowCase's case type
says which), then by the owner living there. A tie at the top is **ambiguous** and filtered with
the candidates written to ``raw``; no match is filtered with that reason.

**Already covered by hand (Fardeen, 2026-12-04).** The 90 rows on the calendar that day were done
manually, so ``_state/lake_clerk/covered_cases.json`` holds ``{case: [sale dates]}`` and those
(case, date) pairs are filtered with that reason and never looked up. A date that was not on the
list, i.e. a postponement, is a new sale and ships as a new lead (the house rule). Written by
``--seed-covered``.

**Fetch and parse stay separate.** The roll slice, the party lists and the match decisions are
snapshots, so ``--replay`` re-renders without touching the network.
"""

import argparse
import csv
import io
import json
import logging
import re
import sys
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import ParseOutcome, SourceFetchError, Listing
from foreclosure_listings.states.fl import SOURCES
from foreclosure_listings.states.fl.counties import INDEX
from foreclosure_listings.states.fl.sources import collier as _c

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "lake_clerk")

PAGE = SPEC.common_url
CALENDAR = "https://foreclosurecalendar.lakecountyclerkfl.gov/default.aspx"
CALENDAR_BASE = "https://foreclosurecalendar.lakecountyclerkfl.gov"
SHOWCASE = "https://courtrecords.lakecountyclerk.org/"
API = SHOWCASE + "sci/"
COUNTY = INDEX.canonical("Lake")

PORTAL = "https://floridarevenue.com"
NAL_ROOT = "/property/dataportal/Documents/PTO Data Portal/Tax Roll Data Files/NAL"
ROLL_PREFIX = "Lake "
MAX_ROLL_AGE_DAYS = 30
MIN_ROLL_ROWS = 100_000          # Lake has ~216k parcels; far fewer means a truncated file

CACHE_NAME = "case_cache.json"
MANUAL_NAME = "manual_matches.csv"
COVERED_NAME = "covered_cases.json"
RETRY_UNRESOLVED_DAYS = 7
SALE_TIME_SUFFIX = " ET"

ROLL_COLS = ["PARCEL_ID", "DOR_UC", "OWN_NAME", "OWN_ADDR1", "PHY_ADDR1", "PHY_ADDR2", "PHY_CITY",
             "PHY_ZIPCD", "TOT_LVG_AREA", "ACT_YR_BLT", "NO_RES_UNTS", "EXMPT_01", "JV_HMSTD"]

# Defendants that are co-defendants, never the owner of the house. Collier's list WITHOUT
# "TRUSTEE": a Lake house is often owned by a trust whose trustee is the defendant.
_NOT_OWNER_RX = re.compile(
    r"\b(UNKNOWN|TENANTS?|PARTIES IN POSSESSION|HEIRS|BENEFICIARIES|DEVISEES|GRANTEES|"
    r"ASSIGNEES|LIENORS|CREDITORS|UNITED STATES|STATE OF|CLERK|DEPARTMENT|DEPT|"
    r"INTERNAL REVENUE|SECRETARY|COUNTY|CITY OF|ASSOCIATION|ASSOC|HOMEOWNERS?|"
    r"CONDOMINIUM|CONDO|BANK|MORTGAGE|MERS|CREDIT UNION|FINANCIAL|SAVINGS|LENDING|"
    r"CAPITAL ONE|HOUSING|FUND|DISTRICT|AUTHORITY|SERVICING|LOAN|SPOUSE)\b", re.I)
_AKA_RX = re.compile(r"\s+(?:A/?K/?A|F/?K/?A|N/?K/?A|AKA|FKA|NKA|ET AL|ET UX|ET VIR)\b.*$", re.I)
_TRUST_WORDS = {"TRUST", "TRUSTEE", "TRUSTEES", "LIFE", "ESTATE", "LIVING", "REVOCABLE", "FAMILY",
                "IRREVOCABLE", "AS", "THE", "OF", "OR", "AND", "TR", "TTEE", "EST"}
# Case types that can end in a judicial sale of real property. HOA lien foreclosures are filed as
# "Other Real Property Actions", so "foreclosure" alone would drop them; a negligence suit is not one.
_SALE_CASE_RX = re.compile(r"foreclos|real property|mortgage|lien", re.I)
_VACANT_UC = {"000", "010", "040", "099"}
_HOUSING_UC = {"001", "002", "003", "004", "005", "006", "007", "008", "009"}


# ── the calendar (pure) ────────────────────────────────────────────────

_ITEM_SPLIT = '<div class="event_item">'
_TIME_RX = re.compile(r"([A-Za-z]{3}),\s*(\d{1,2})/(\d{1,2})")
_RANGE_RX = re.compile(r"(\d{1,2}:\d{2} [AP]M)\s*-\s*(\d{1,2}:\d{2} [AP]M)")
_LINK_RX = re.compile(r'<a href="([^"]*sale_details\.aspx\?id=(\d+))"')
_SPAN_RX = re.compile(r"<span class='(pscalendar-[a-z]+)'>([^<]*)</span>")
_TYPE_RX = re.compile(r'event_type[^>]*>\s*([^<]+?)\s*</div', re.S)
_CASE_RX = re.compile(r"^(\d{4}[A-Z]{2}\d{5,7}):\s*(.*?)\s+vs\.?\s+(.*)$", re.S)
_WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def infer_date(weekday: str, month: int, day: int, run: date) -> date:
    """The date for a year-less "Tue, 12/8": the year whose weekday matches, nearest the run date.

    Raises ``ValueError`` when no date from 45 days back to 400 days ahead fits, which means the
    page's label is not what this parser thinks it is.
    """
    best = None
    for y in range(run.year - 1, run.year + 3):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if _WEEKDAYS[d.weekday()].lower() != weekday[:3].lower():
            continue
        if not (-45 <= (d - run).days <= 400):       # the calendar lists UPCOMING sales only
            continue
        if best is None or abs((d - run).days) < abs((best - run).days):
            best = d
    if best is None:
        raise ValueError(f"no year has {weekday} {month}/{day} near {run}")
    return best


def _text(fragment: str) -> str:
    return normalize.clean_text(re.sub(r"<[^>]+>", " ", fragment).replace("&nbsp;", " "))


def parse_calendar(html: str, run: date) -> list:
    """Every ``event_item`` as a dict. Raises ``ValueError`` on an item it cannot read.

    Never skips an item silently: the caller compares the count with the number of items on the
    page, and an unreadable item is a shape error, not a quiet gap.
    """
    out = []
    for n, item in enumerate(html.split(_ITEM_SPLIT)[1:]):
        t = _TIME_RX.search(item)
        spans = _SPAN_RX.findall(item)
        if not t or not spans:
            raise ValueError(f"calendar item {n} has no date or no case span")
        cls, label = spans[0]
        label = normalize.clean_text(label.replace("&amp;", "&"))
        cm = _CASE_RX.match(label)
        if not cm:
            raise ValueError(f"calendar item {n}: {label[:60]!r} is not 'CASE: PLAINTIFF vs DEFENDANT'")
        rng = _RANGE_RX.search(item)
        link = _LINK_RX.search(item)
        kind = _TYPE_RX.search(item)
        loc = item.split("<br />")[-1] if "<br />" in item else ""
        reason = ""
        for c, txt in spans[1:]:
            if c == "pscalendar-red" and txt.strip():
                reason = normalize.clean_text(txt)
        sale = infer_date(t.group(1), int(t.group(2)), int(t.group(3)), run)
        out.append({
            "case": cm.group(1), "plaintiff": cm.group(2).strip(), "defendants_text": cm.group(3).strip(),
            "date": sale.isoformat(), "date_label": t.group(0),
            "start": rng.group(1) if rng else "", "end": rng.group(2) if rng else "",
            "type": _text(kind.group(1)) if kind else "",
            "cancelled": cls == "pscalendar-cancelled" or bool(reason),
            "cancel_reason": reason or ("cancelled" if cls == "pscalendar-cancelled" else ""),
            "sale_id": link.group(2) if link else "",
            "url": (CALENDAR_BASE + "/" + link.group(1).lstrip("/")) if link else CALENDAR,
            "location": _text(loc).split("<")[0].strip(),
        })
    return out


def calendar_ok(html: str) -> bool:
    return "Foreclosure Sales (F) = Case Number - Plaintiff vs Defendant(s)" in html


# ── names and the roll (pure) ──────────────────────────────────────────


def tokens(text: str) -> list:
    return _c.tokens(text)


def classify_party(party: dict):
    """``("person", (last_tokens, first))``, ``("entity", key)`` or ``(None, "")``."""
    last = _AKA_RX.sub("", (party.get("lastName") or "")).strip()
    first = (party.get("firstName") or "").strip()
    full = _AKA_RX.sub("", (party.get("fullName") or last)).strip()
    if not full or _NOT_OWNER_RX.search(full):
        return None, ""
    if first:
        lt = [t for t in tokens(last) if t not in _c._SUFFIXES and t not in _TRUST_WORDS]
        ft = [t for t in tokens(first) if t not in _TRUST_WORDS]
        mt = tokens(party.get("middleName") or "")
        suffix = ""
        for t in tokens(party.get("nameSuffix") or party.get("suffixName") or "") + tokens(last):
            if t in _c._SUFFIXES:
                suffix = t
                break
        if lt and ft:
            return "person", (tuple(lt), ft[0], mt[0] if mt else "", suffix)
        return None, ""
    key = _c.entity_key(full)
    return ("entity", key) if len(key) >= 4 else (None, "")


def owner_tokens(owner: str) -> set:
    return {t for t in tokens(owner) if t not in _TRUST_WORDS}


def party_matches(kind: str, key, owner: str) -> bool:
    if kind == "entity":
        return _c.entity_key(owner) == key
    last, first = key[0], key[1]
    tk = owner_tokens(owner)
    if not set(last) <= tk:
        return False
    if first in tk:
        return True
    # The roll cuts OWN_NAME at 30 characters, so a final first name can arrive clipped.
    if len(owner.strip()) >= 29:
        tail = tokens(owner)[-1] if tokens(owner) else ""
        return len(tail) >= 4 and first.startswith(tail)
    return False


def _num(v) -> float:
    try:
        return float(str(v or "").strip() or 0)
    except ValueError:
        return 0.0


def name_fit(key, owner: str) -> int:
    """+1 / -1 / 0 each for the middle name and the suffix: does the owner line agree?

    "GREGORY JAMES C" fits James Carl Gregory, "GREGORY JAMES M III & PAULA M" does not. Only a
    ranking signal between parcels that already matched on surname and first name.
    """
    _, _, middle, suffix = key[0], key[1], key[2] if len(key) > 2 else "", key[3] if len(key) > 3 else ""
    tk = set(tokens(owner))
    fit = 0
    if middle:
        initials = {t for t in tk if len(t) == 1}
        if middle in tk or middle[0] in initials:
            fit += 1
        elif initials:
            fit -= 1
    if suffix:
        others = tk & (_c._SUFFIXES - {suffix})
        if suffix in tk:
            fit += 1
        elif others:
            fit -= 1
    return fit


def is_land_only(row: dict) -> bool:
    uc = (row.get("DOR_UC") or "").strip().zfill(3)
    if uc in _VACANT_UC:
        return True
    if uc in _HOUSING_UC:
        return False
    return _num(row.get("TOT_LVG_AREA")) <= 0 and _num(row.get("ACT_YR_BLT")) <= 0


def is_homestead(row: dict) -> bool:
    return _num(row.get("EXMPT_01")) > 0 or _num(row.get("JV_HMSTD")) > 0


def owner_occupied(row: dict) -> bool:
    site, mail = tokens(row.get("PHY_ADDR1") or ""), tokens(row.get("OWN_ADDR1") or "")
    return bool(site) and site == mail


def case_is_homestead(case_type: str):
    """True / False from ShowCase's case type, None when it says neither."""
    t = (case_type or "").lower()
    if "non-homestead" in t or "non homestead" in t:
        return False
    if "homestead" in t:
        return True
    return None


def resolve_case(defendants: list, roll: list, case_type: str = "") -> dict:
    """Pure: the parcel decision for one case, as a JSON-able dict."""
    wanted = []
    for i, p in enumerate(p for p in defendants if p.get("partyType") == "Defendant"):
        kind, key = classify_party(p)
        if kind:
            wanted.append((i, kind, key))
    base = {"status": "unresolved", "source": "auto", "reason": "", "candidates": [], "warnings": []}
    if not wanted:
        return {**base, "reason": "no defendant is a person or company that could own the house"}

    keys = {i: (kind, key) for i, kind, key in wanted}
    cands = {}
    for row in roll:
        hit = {i for i, kind, key in wanted if party_matches(kind, key, row.get("OWN_NAME", ""))}
        if hit:
            cands[row["PARCEL_ID"]] = (row, hit)

    def fit(v):
        return sum(name_fit(keys[i][1], v[0].get("OWN_NAME", "")) for i in v[1] if keys[i][0] == "person")
    if not cands:
        return {**base, "reason": "no parcel on the county tax roll has an owner matching any defendant"}

    improved = {k: v for k, v in cands.items()
                if not is_land_only(v[0]) and (v[0].get("PHY_ADDR1") or "").strip()}
    if not improved:
        return {**base, "reason": f"only land or address-less parcels match the defendants "
                                  f"({len(cands)}); not marketed"}

    want_h = case_is_homestead(case_type)

    def score(v):
        agree = 1 if (want_h is not None and is_homestead(v[0]) == want_h) else 0
        return (len(v[1]), fit(v), agree, owner_occupied(v[0]))

    ranked = sorted(improved.values(), key=score, reverse=True)
    top = ranked[0]
    tied = [v for v in ranked if score(v) == score(top)]
    if len(tied) > 1:
        return {**base, "reason": f"ambiguous: {len(tied)} improved parcels fit the defendants equally "
                                  f"(candidates are in the row's raw); not guessed",
                "candidates": [{"parcel": v[0]["PARCEL_ID"], "owner": v[0]["OWN_NAME"],
                                "address": v[0]["PHY_ADDR1"]} for v in tied[:10]]}
    row, hit = top
    occ = owner_occupied(row)
    warnings = []
    if len(hit) == 1 and not occ:
        warnings.append("matched on ONE defendant name and the owner does not live there; verify")
    if fit(top) < 0:
        warnings.append("the middle name or suffix on the owner line does not agree with the defendant; verify")
    # Homestead status ranks candidates but never warns: the roll's exemption is as of Jan 1, so a
    # new owner legitimately disagrees (auction.com confirmed three such houses).
    city = normalize.clean_text(row.get("PHY_CITY", ""))
    zip5 = (row.get("PHY_ZIPCD") or "").strip()[:5]
    return {**base, "status": "addressed",
            "street": normalize.standardize_street(normalize.clean_text(row["PHY_ADDR1"]).title()),
            "unit": normalize.clean_text(row.get("PHY_ADDR2", "")),
            "city": city.title() if city.isupper() else city, "zip": zip5 if zip5.isdigit() else "",
            "parcel": row["PARCEL_ID"].strip(), "owner": row.get("OWN_NAME", ""),
            "use": (row.get("DOR_UC") or "").strip(), "matched_defendants": len(hit),
            "owner_occupied": occ, "homestead": is_homestead(row), "warnings": warnings}


def apply_result(listing, result: dict) -> None:
    listing.raw["matched_by"] = ("operator-confirmed (manual_matches.csv)" if result.get("source") == "manual"
                                 else "Florida DOR tax roll (NAL), defendants to owners")
    if result.get("status") != "addressed":
        listing.raw["candidates"] = result.get("candidates", [])
        return
    listing.street, listing.unit = result["street"], result.get("unit", "")
    listing.city, listing.zip = result["city"], result.get("zip", "")
    listing.raw.update({"parcel_id": result.get("parcel", ""), "owner_of_record": result.get("owner", ""),
                        "use": result.get("use", ""), "matched_defendants": result.get("matched_defendants", 0),
                        "owner_occupied": result.get("owner_occupied", False),
                        "homestead_parcel": result.get("homestead", "")})
    listing.warnings.extend(result.get("warnings", []))


# ── the tax roll download ──────────────────────────────────────────────


def _roll_files(session):
    """``[(year, final?, name, server_relative_url)]`` for Lake, from the portal's own file API."""
    hdr = {"Accept": "application/json;odata=nometadata"}
    base = f"{PORTAL}/property/dataportal/_api/web/GetFolderByServerRelativeUrl"
    folders = session.get(f"{base}('{quote(NAL_ROOT)}')/Folders", headers=hdr, timeout=60)
    folders.raise_for_status()
    out = []
    for f in folders.json().get("value", []):
        m = re.fullmatch(r"(\d{4})([FP])", f.get("Name", ""))
        if not m:
            continue
        files = session.get(f"{base}('{quote(f['ServerRelativeUrl'])}')/Files?$select=Name,ServerRelativeUrl",
                            headers=hdr, timeout=60)
        files.raise_for_status()
        for x in files.json().get("value", []):
            if x["Name"].startswith(ROLL_PREFIX) and "NAL" in x["Name"] and x["Name"].endswith(".zip"):
                out.append((int(m.group(1)), m.group(2) == "F", x["Name"], x["ServerRelativeUrl"]))
    return sorted(out, reverse=True)


def ensure_roll(folder: Path, run_date: str, session=None, max_age_days: int = MAX_ROLL_AGE_DAYS):
    """``(zip_path, label, warning)``; ``zip_path`` is None when nothing usable exists."""
    folder.mkdir(parents=True, exist_ok=True)
    run = datetime.strptime(run_date, "%Y-%m-%d")
    cached = sorted(folder.glob("nal_*.zip"))
    newest = cached[-1] if cached else None
    if newest is not None:
        try:
            stamp = datetime.strptime(newest.stem.rsplit("_", 1)[-1], "%Y-%m-%d")
            if (run - stamp).days <= max_age_days:
                return newest, newest.stem, ""
        except ValueError:
            pass
    try:
        if session is None:
            import requests
            session = requests.Session()
            session.headers["User-Agent"] = "Mozilla/5.0 (compatible; SiftStack foreclosure listings)"
        files = _roll_files(session)
        if not files:
            raise SourceFetchError("no Lake NAL file on the Department of Revenue data portal")
        _, _, name, rel = files[0]
        resp = session.get(PORTAL + quote(rel), timeout=300)
        resp.raise_for_status()
        if resp.content[:2] != b"PK":
            raise SourceFetchError(f"{name} did not download as a zip ({len(resp.content)} bytes)")
        label = re.sub(r"\W+", "_", name.rsplit(".", 1)[0]).strip("_")
        dest = folder / f"nal_{label}_{run_date}.zip"
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(resp.content)
        tmp.replace(dest)
        for old in cached:
            if old != dest:
                old.unlink(missing_ok=True)
        return dest, f"{name} fetched {run_date}", ""
    except Exception as exc:   # noqa: BLE001 - degrade, say so, keep the case list
        warn = f"tax roll not downloaded ({type(exc).__name__}: {exc})"
        if newest is not None:
            return newest, newest.stem, warn + f"; using the cached {newest.name}"
        return None, "", warn


def slice_roll(zip_path: Path, wanted: list) -> tuple:
    """``(csv_text, rows_scanned)``: roll rows whose owner could be one of ``wanted`` (a superset)."""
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
    w.writerow(ROLL_COLS)
    scanned = 0
    with zipfile.ZipFile(zip_path) as z:
        with z.open(z.namelist()[0]) as fh:
            rd = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig", errors="replace", newline=""))
            missing = [c for c in ROLL_COLS if c not in (rd.fieldnames or [])]
            if missing:
                raise SourceFetchError(f"the tax roll lost column(s) {missing}; layout changed")
            for row in rd:
                scanned += 1
                owner = row.get("OWN_NAME") or ""
                if not owner.strip():
                    continue
                tk = set(tokens(owner))
                hit = any(party_matches(k, key, owner) for t in tk if t in by_last for k, key in by_last[t])
                if not hit and entities:
                    hit = _c.entity_key(owner) in entities
                if hit:
                    w.writerow([row.get(c, "") for c in ROLL_COLS])
    if scanned < MIN_ROLL_ROWS:
        raise SourceFetchError(f"the tax roll had only {scanned} rows; truncated")
    return out.getvalue(), scanned


# ── state files ────────────────────────────────────────────────────────


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_manual(folder: Path):
    """``({case: row}, raw_bytes)``; columns case_number, parcel, street, unit, city, zip, owner."""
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


def manual_result(row: dict) -> dict:
    city = normalize.clean_text(row.get("city", ""))
    return {"status": "addressed", "source": "manual",
            "street": normalize.standardize_street(normalize.clean_text(row["street"]).title()),
            "unit": normalize.clean_text(row.get("unit", "")),
            "city": city.title() if city.isupper() else city, "zip": (row.get("zip") or "").strip()[:5],
            "parcel": (row.get("parcel") or "").strip(), "owner": row.get("owner", ""), "use": "",
            "matched_defendants": 0, "owner_occupied": False, "warnings": [], "reason": "", "candidates": []}


def load_covered(folder: Path) -> dict:
    """``{case_number: [iso sale dates]}`` of sales already handled by hand."""
    data = _load_json(folder / COVERED_NAME)
    return {k: list(v) for k, v in (data.get("cases") or {}).items()}


# ── fetch ──────────────────────────────────────────────────────────────

SHOWCASE_UA = {"Accept": "application/json"}


def _showcase_headers(http):
    # The token response carries a bearer secret and a connection string, so it is requested on
    # the raw session and never becomes a snapshot. Lower-case "public" is the site's own
    # appSettings.publicUser; "Public" is a FAILED login and failures are counted.
    auth = http.session.post(API + "account/authenticate", json={"username": "public"}, timeout=45)
    if auth.status_code != 200 or "access_token" not in auth.text:
        raise SourceFetchError(f"Lake ShowCase anonymous login failed: HTTP {auth.status_code}")
    return {"Authorization": "Bearer " + auth.json()["access_token"], "Accept": "application/json"}


def _norm_case(number: str) -> str:
    """'35-2025-CA-002898-AXXX-01' -> '2025CA002898'."""
    m = re.search(r"(\d{4})-?([A-Z]{2})-?(\d{4,7})", (number or "").upper())
    return f"{m.group(1)}{m.group(2)}{m.group(3)}" if m else (number or "").upper()


def fetch(ctx, *, only=None, remember=True, include_covered=False):
    from foreclosure_listings import snapshots, writers

    key, http = SPEC.key, ctx.http
    folder = Path(writers.STATE_ROOT) / "lake_clerk"
    folder.mkdir(parents=True, exist_ok=True)
    docs, seq = [], 0

    page = http.get(key, CALENDAR, seq=seq, kind="html")
    page.request["role"] = "calendar"
    seq += 1
    docs.append(page)
    run = date.fromisoformat(ctx.run_date)
    items = parse_calendar(page.text, run) if calendar_ok(page.text) else []

    covered = {} if include_covered else load_covered(folder)
    manual, manual_raw = load_manual(folder)
    cache = _load_json(folder / CACHE_NAME)
    today = run

    def age(entry):
        try:
            return (today - date.fromisoformat(entry.get("resolved_on", ""))).days
        except ValueError:
            return 10 ** 6

    # Which cases need a lookup: live, in the lead window, not covered by hand, not cached.
    wanted_cases = {}
    for it in items:
        if it["cancelled"] or it["type"].lower() != "foreclosure":
            continue
        if date.fromisoformat(it["date"]) < ctx.window_start:
            continue
        if it["date"] in covered.get(it["case"], []):
            continue
        if only and it["case"] not in only:
            continue
        wanted_cases.setdefault(it["case"], it)

    entries, need = {}, []
    for cn in sorted(wanted_cases):
        hit = cache.get(cn)
        if cn in manual:
            mr = manual_result(manual[cn])
            same = (hit is not None and hit["result"].get("source") == "manual"
                    and hit["result"].get("street") == mr["street"])
            if same:
                entries[cn] = hit
            else:
                entries[cn] = {"resolved_on": ctx.run_date, "plaintiff": wanted_cases[cn]["plaintiff"],
                               "defendants": [], "case_type": "", "result": mr}
        elif hit and not include_covered and (hit["result"]["status"] == "addressed"
                                              or age(hit) < RETRY_UNRESOLVED_DAYS):
            entries[cn] = hit
        else:
            need.append(cn)

    status = {"calendar_rows": len(items), "new_cases": len(need), "cached_cases": len(entries)}
    parties, meta = {}, {}
    if need:
        hdr = _showcase_headers(http)
        for cn in need:
            s = http.get(key, API + "case/search", headers=hdr, kind="json", seq=seq,
                         params={"CaseNumber": cn, "OneRowPerCase": "true"})
            s.request.update({"role": "search", "case_number": cn})
            seq += 1
            docs.append(s)
            rows = [r for r in json.loads(s.text) if _norm_case(r.get("caseNumber")) == cn]
            # One search row per main party, each with its own sid but the same caseID.
            by_case = {}
            for r in rows:
                by_case.setdefault(r.get("caseID"), r)
            if len(by_case) > 1:
                fc = {k: v for k, v in by_case.items() if "foreclos" in (v.get("caseType") or "").lower()}
                by_case = fc or by_case
            if len(by_case) != 1:
                meta[cn] = {"sid": "", "case_type": "", "error": f"{len(by_case)} court cases match {cn}"}
                continue
            row = next(iter(by_case.values()))
            sid = row["sid"]
            if not _SALE_CASE_RX.search(row.get("caseType") or ""):
                meta[cn] = {"sid": sid, "case_type": row.get("caseType", ""),
                            "error": f"the court record says {row.get('caseType')!r}, not a foreclosure"}
                continue
            meta[cn] = {"sid": sid, "case_type": row.get("caseType", ""), "status": row.get("caseStatus", "")}
            p = http.get(key, f"{API}case/{sid}/parties", headers=hdr, kind="json", seq=seq)
            p.request.update({"role": "parties", "case_number": cn})
            seq += 1
            docs.append(p)
            parties[cn] = json.loads(p.text)

    auto = [cn for cn in need if cn in parties]
    wanted = []
    for cn in auto:
        for party in parties[cn]:
            if party.get("partyType") == "Defendant":
                kind, k = classify_party(party)
                if kind:
                    wanted.append((kind, k))
    roll, roll_ok = [], False
    if wanted:
        zp, label, warning = ensure_roll(folder, ctx.run_date)
        if zp:
            text, scanned = slice_roll(zp, wanted)
            roll, roll_ok = list(csv.DictReader(io.StringIO(text))), True
            status.update(roll=label, rows_scanned=scanned, warning=warning)
        else:
            status.update(error=warning or "the county tax roll could not be fetched")

    for cn in need:
        ps = parties.get(cn)
        cal = wanted_cases[cn]
        m = meta.get(cn, {})
        if ps is None:
            entries[cn] = {"resolved_on": ctx.run_date, "plaintiff": cal["plaintiff"], "defendants": [],
                           "case_type": "", "result": {"status": "unresolved", "source": "auto",
                           "candidates": [], "warnings": [],
                           "reason": m.get("error") or "the court record could not be read"}}
            continue
        plaintiff = "; ".join(p.get("fullName") or p.get("lastName", "") for p in ps
                              if (p.get("partyType") or "").startswith("Plaintiff"))
        defendants = [p.get("fullName") or p.get("lastName", "") for p in ps if p.get("partyType") == "Defendant"]
        can_match = any(d.get("partyType") == "Defendant" and classify_party(d)[0] for d in ps)
        if roll_ok or not can_match:
            result = resolve_case(ps, roll, m.get("case_type", ""))
            entries[cn] = {"resolved_on": ctx.run_date, "plaintiff": plaintiff or cal["plaintiff"],
                           "defendants": defendants, "case_type": m.get("case_type", ""), "result": result}
            if remember:
                cache[cn] = entries[cn]
        else:
            # The roll was unavailable: report it, but do NOT remember it, so the next run retries.
            entries[cn] = {"resolved_on": ctx.run_date, "plaintiff": plaintiff or cal["plaintiff"],
                           "defendants": defendants, "case_type": m.get("case_type", ""),
                           "result": {"status": "unresolved", "source": "auto", "candidates": [], "warnings": [],
                                      "reason": "no address yet: the county tax roll was not available"}}
    if remember:
        (folder / CACHE_NAME).write_text(json.dumps(cache, indent=1), encoding="utf-8")

    def doc(role, body, url, kind="json"):
        nonlocal seq
        d = snapshots.make_doc(key, kind, url, body, seq=seq, transport="http")
        d.request["role"] = role
        seq += 1
        docs.append(d)

    doc("resolved", json.dumps(entries).encode(), SHOWCASE)
    doc("covered", json.dumps(covered).encode(), "file://" + COVERED_NAME)
    if manual_raw:
        doc("manual", manual_raw, f"file://{MANUAL_NAME}", "text")
    doc("status", json.dumps(status).encode(), PORTAL)
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def _by_role(docs, role):
    return [d for d in docs if d.request.get("role") == role]


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    cal = next(iter(_by_role(docs, "calendar")), None)
    res = next(iter(_by_role(docs, "resolved")), None)
    if cal is None or res is None:
        out.shape_errors.append("no calendar page or no resolved-case document was fetched")
        return out
    if not calendar_ok(cal.text):
        out.shape_errors.append("the Lake foreclosure calendar no longer carries its "
                                "'Foreclosure Sales (F) = Case Number - Plaintiff vs Defendant(s)' legend")
        return out
    expected = cal.text.count(_ITEM_SPLIT)
    try:
        items = parse_calendar(cal.text, date.fromisoformat(ctx.run_date))
    except ValueError as exc:
        out.shape_errors.append(str(exc))
        return out
    if len(items) != expected:
        out.shape_errors.append(f"{expected} calendar items on the page but {len(items)} read")
        return out
    out.declared_total = expected
    out.header_seen = ["case", "plaintiff", "date", "time", "status"]

    resolved = json.loads(res.text)
    covered = {}
    for d in _by_role(docs, "covered"):
        covered = json.loads(d.text)
    status = {}
    for d in _by_role(docs, "status"):
        status = json.loads(d.text)
    if status.get("roll"):
        out.notes.append(f"{status.get('new_cases', 0)} new case(s) addressed from the county tax roll "
                         f"({status['roll']})" + (f"; {status['warning']}" if status.get("warning") else ""))
    elif status.get("error"):
        out.notes.append(f"NO ADDRESSES for new cases this run: {status['error']}. Retried next run.")
    else:
        out.notes.append(f"{status.get('cached_cases', 0)} case(s) already resolved on earlier runs; "
                         f"{status.get('new_cases', 0)} new (no tax roll needed)")
    if covered:
        out.notes.append(f"{sum(len(v) for v in covered.values())} sale(s) on {len(covered)} case(s) "
                         "were handled by hand and are not shipped again")

    seen_live, seen_emit, index = set(), set(), 0
    for it in items:
        out.rows_seen += 1
        index += 1
        sale = date.fromisoformat(it["date"])
        entry = resolved.get(it["case"])
        listing = Listing(
            source=SPEC.key, snapshot_sha=cal.sha256, row_index=index, county=COUNTY, sale_date=sale,
            sale_date_raw=it["date_label"], state="FL", case_number=it["case"],
            sale_time=(it["start"] + SALE_TIME_SUFFIX) if it["start"] else "",
            place_of_sale=it["location"], listing_url=it["url"],
            raw={"plaintiff": (entry or {}).get("plaintiff") or it["plaintiff"],
                 "defendants": (entry or {}).get("defendants") or [it["defendants_text"]],
                 "case_type": (entry or {}).get("case_type", ""), "sale_id": it["sale_id"],
                 "calendar_label": f"{it['date_label']} {it['start']}"})
        if it["type"].lower() != "foreclosure":
            listing.filter_reason = f"{it['type'] or 'unknown sale type'}: not a mortgage foreclosure"
        elif it["cancelled"]:
            listing.filter_reason = adapters.cancel_reason(it["cancel_reason"] or "cancelled")
        elif sale < ctx.window_start:
            listing.filter_reason = "sale is before the lead window"
        elif it["date"] in covered.get(it["case"], []):
            listing.filter_reason = "already handled by hand (seeded from the 2026-12-04 calendar)"
        elif (it["case"], it["date"]) in seen_live:
            listing.filter_reason = "the calendar lists this case on this date twice"
        elif entry is None:
            listing.filter_reason = "no address yet: this case was not resolved"
        if listing.filter_reason:
            out.filtered.append(listing)
            continue
        seen_live.add((it["case"], it["date"]))
        result = entry["result"]
        apply_result(listing, result)
        if result["status"] != "addressed":
            listing.filter_reason = result["reason"]
            out.filtered.append(listing)
            continue
        adapters.emit(out, listing, ctx, seen_emit, sha=res.sha256)
    return out


# ── command line ───────────────────────────────────────────────────────


def _context(run_day: date):
    from foreclosure_listings import transports
    from foreclosure_listings.models import FetchContext
    return FetchContext(state="FL", run_date=run_day.isoformat(), window_start=run_day,
                        http=transports.HttpTransport(), logger=logger)


def seed_covered(argv_date=None) -> int:
    """Record every (case, sale date) now on the calendar as handled by hand."""
    from foreclosure_listings import writers
    today = date.today()
    ctx = _context(today)
    page = ctx.http.get(SPEC.key, CALENDAR, seq=0, kind="html")
    if not calendar_ok(page.text):
        print("the calendar page did not look right; nothing seeded")
        return 1
    items = parse_calendar(page.text, today)
    folder = Path(writers.STATE_ROOT) / "lake_clerk"
    folder.mkdir(parents=True, exist_ok=True)
    cases = load_covered(folder)
    for it in items:
        dates = cases.setdefault(it["case"], [])
        if it["date"] not in dates:
            dates.append(it["date"])
    (folder / COVERED_NAME).write_text(json.dumps(
        {"seeded_on": today.isoformat(), "note": "handled by hand 2026-12-04 (Fardeen)",
         "cases": {k: sorted(v) for k, v in sorted(cases.items())}}, indent=1), encoding="utf-8")
    print(f"{len(items)} calendar rows -> {len(cases)} cases, "
          f"{sum(len(v) for v in cases.values())} (case, date) pairs written to {folder / COVERED_NAME}")
    return 0


def mark_shipped() -> int:
    """Record every live sale on the calendar as already shipped (Fardeen did them by hand).

    Seeds the covered list, resolves each live case (remembered in the case cache) and writes every
    ADDRESSED house into the property ledger as shipped, so another source or a rescheduled copy of the
    same house is not shipped again. Cases with no address stay covered by case number and date only.
    """
    from foreclosure_listings import ledger as ledger_mod
    from foreclosure_listings.models import ParseContext

    seed_covered()
    today = date.today()
    ctx = _context(today)
    docs = fetch(ctx, remember=True, include_covered=True)
    res = parse(docs, ParseContext(state="FL", run_date=ctx.run_date, window_start=today))
    led = ledger_mod.Ledger(ledger_mod.default_path())
    new = known = 0
    for l in res.listings:
        verdict = led.classify(l, today=today)
        if verdict.kind == ledger_mod.NEW:
            led.record(l, verdict, run_date=ctx.run_date)
            new += 1
        else:
            known += 1
    led.save(ctx.run_date)
    print(f"{res.rows_seen} calendar rows; {len(res.listings)} addressed houses -> {new} recorded in the ledger "
          f"as shipped, {known} already in it; {len(res.filtered)} rows have no address or are cancelled "
          f"(still covered by case number and date)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lake County foreclosure sale cases (and addresses when found)")
    ap.add_argument("--seed-covered", action="store_true",
                    help="mark every sale now on the calendar as handled by hand")
    ap.add_argument("--mark-shipped", action="store_true",
                    help="seed the covered list AND record every addressed live sale in the ledger as shipped")
    ap.add_argument("--cases", default="", help="comma-separated case numbers to test (default: all live)")
    ap.add_argument("--include-covered", action="store_true", help="look up covered cases too (testing)")
    ap.add_argument("--out", default="", help="CSV path (default: output/lake_clerk_cases_<date>.csv)")
    args = ap.parse_args(argv)
    if args.seed_covered:
        return seed_covered()
    if args.mark_shipped:
        return mark_shipped()

    import config
    from foreclosure_listings.models import ParseContext

    today = date.today()
    fctx = _context(today)
    only = {c.strip() for c in args.cases.split(",") if c.strip()} or None
    # remember=False: a test run must not write the case cache the real run reads.
    docs = fetch(fctx, only=only, remember=False, include_covered=args.include_covered)
    res = parse(docs, ParseContext(state="FL", run_date=fctx.run_date, window_start=today))
    path = Path(args.out) if args.out else Path(config.OUTPUT_DIR) / f"lake_clerk_cases_{today.isoformat()}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [(l, "") for l in res.listings] + [(l, l.filter_reason) for l in res.filtered]
    if only:
        rows = [r for r in rows if r[0].case_number in only]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Sale Date", "Time", "Case Number", "Plaintiff", "Defendants", "Parcel", "Address", "City",
                    "Zip", "Owner of Record", "Matched Defendants", "Owner Occupied", "Warnings",
                    "Candidates", "Status"])
        for l, why in sorted(rows, key=lambda r: (r[0].sale_date, r[0].case_number)):
            w.writerow([l.sale_date, l.sale_time, l.case_number, l.raw.get("plaintiff", ""),
                        " | ".join(l.raw.get("defendants", [])), l.raw.get("parcel_id", ""),
                        l.street + (f" # {l.unit}" if l.unit else ""), l.city, l.zip,
                        l.raw.get("owner_of_record", ""), l.raw.get("matched_defendants", ""),
                        l.raw.get("owner_occupied", ""), "; ".join(l.warnings),
                        " || ".join(f"{x['owner']} @ {x['address']} ({x['parcel']})"
                                    for x in l.raw.get("candidates", [])), why or "addressed"])
    print(f"{res.rows_seen} calendar rows (declared {res.declared_total}); {len(res.listings)} addressed, "
          f"{len(res.filtered)} not; wrote {path}")
    for n in res.notes:
        print("note:", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
