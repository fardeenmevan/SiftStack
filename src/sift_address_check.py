"""Check an auction/foreclosure skip-trace list against SiftMap and write an upload-ready import CSV plus a
review CSV. READ-ONLY against DataSift: it never uploads; the operator uploads the import file by hand.

    python src/sift_address_check.py "C:/Users/me/Downloads/PF Xome Auction-com List 11-26-2026_SkipTrace.csv" \
        --out output/Sift_Imports            # date is read from the file name, or pass --date 11-26-2026

Input columns: Notes, Property Street, Property City, Property State, Property Zip Code, Foreclosure Case Number, APN.
Output: "<base>_Sift_Import.csv" (Notes, Property*, Owner First/Last, Mailing*, APN, Foreclosure Case Number; no Tags
or Lists columns) and "<base>_Need_Review.csv" (original columns + Review Reason).

Matching, in order (each stage only accepts a single clear winner; a miss goes to review, never a guess):
  1. quick: house number + street name tokens + ZIP/city agreement
  2. APN search (dashed / undashed / letter-trimmed variants), accepted only when the detail APN equals the source
  3. house number + fuzzy street name (suffix-agnostic), units compared EXACTLY in SiftMap's "# N" form,
     location verified by ZIP/city or by the COUNTY named in the notice
  4. street-name sweep inside the ZIP, compared by APN
Lessons behind each rule: memory file feedback-sift-import-manual.md (11-24 and 11-26 hand-corrected review rows).
"""
import argparse, csv, difflib, json, os, re, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAP = "https://map.reisift.io"

# ---------------------------------------------------------------- API
_KEY = None
def key():
    global _KEY
    if _KEY: return _KEY
    var = os.environ.get("SIFT_API_KEY_VAR", "SIFT_API_FARDEEN")
    _KEY = os.environ.get(var)
    if not _KEY:
        sys.path.insert(0, os.path.join(ROOT, "src")); cwd = os.getcwd(); os.chdir(ROOT)
        try:
            from datasift_api_upload import env
            _KEY = env()[var]
        finally:
            os.chdir(cwd)
    return _KEY

def call(path, method="GET", body=None):
    h = {"authorization": "Api-Key " + key(), "content-type": "application/json", "accept": "application/json",
         "origin": "https://beta.reisift.io", "referer": "https://beta.reisift.io/"}
    for a in range(6):
        req = urllib.request.Request(MAP + path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                t = r.read().decode(); return r.status, (json.loads(t) if t[:1] in ("{", "[") else t)
        except urllib.error.HTTPError as e:
            b = e.read().decode()
            if e.code == 429:
                m = re.search(r"(\d+) second", b); ra = e.headers.get("Retry-After") if e.headers else None
                time.sleep(float(ra) if ra and ra.replace(".", "").isdigit() else (int(m.group(1)) + 1 if m else 5)); continue
            if e.code >= 500: time.sleep(2 ** a); continue
            return e.code, b[:600]
        except (urllib.error.URLError, OSError):
            time.sleep(3 * (a + 1))
    return 0, "gave up"

def ac(q, n=10):
    s, r = call("/properties/search-autocomplete/", "POST", {"search": q, "limit": n})
    return [c for c in (r.get("data") or []) if c.get("searchType") in (None, "address")] if s == 200 and isinstance(r, dict) else []

def detail(i):
    s, d = call("/properties/detail/%s/" % i)
    return d if s == 200 and isinstance(d, dict) else None

# ---------------------------------------------------------------- text helpers
SUF = {"STREET": "ST", "AVENUE": "AVE", "ROAD": "RD", "DRIVE": "DR", "LANE": "LN", "COURT": "CT", "CIRCLE": "CIR",
       "PLACE": "PL", "BOULEVARD": "BLVD", "TERRACE": "TER", "TRAIL": "TRL", "PARKWAY": "PKWY", "HIGHWAY": "HWY"}
ORD = {"FIRST": "1ST", "SECOND": "2ND", "THIRD": "3RD", "FOURTH": "4TH", "FIFTH": "5TH", "SIXTH": "6TH",
       "SEVENTH": "7TH", "EIGHTH": "8TH", "NINTH": "9TH", "TENTH": "10TH"}
DIR = {"N", "S", "E", "W", "NE", "NW", "SE", "SW"}
FULLDIR = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W", "NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW"}
SUFFIXES = set(SUF) | set(SUF.values()) | {"WAY", "LOOP", "CV", "PT", "RUN", "PASS", "ROW", "WALK", "SQ", "ALY", "XING"}
ROUTEISH = {"HWY", "HIGHWAY", "RT", "RTE", "ROUTE", "CR", "SR", "FM", "RR", "US", "STATE", "ROAD", "RD", "COUNTY", "CO"}
UNIT = re.compile(r"\s+(UNIT|APT|STE|SPC|LOT|#)\s*\S+$", re.I)

def norm_apn(a): return re.sub(r"[^A-Z0-9]", "", (a or "").upper()).lstrip("0")
def toks(s): return re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper().replace("'", "")).split()
def nu(u): return re.sub(r"[^A-Z0-9]", "", (u or "").upper()).lstrip("0")
def cty(c): return re.sub(r"\b(COUNTY|PARISH)\b", "", re.sub(r"[^A-Z ]", "", (c or "").upper().replace("ST.", "SAINT").replace("ST ", "SAINT "))).replace(" ", "")

def zip5(z):
    z = re.sub(r"\D", "", z or "")
    return z.zfill(5)[:5] if 3 <= len(z) <= 5 else (z[:5] if len(z) >= 5 else "")

def canon(street):
    """Comparable street-name key: no house number/unit/directionals, abbreviations unified, no spaces."""
    t = toks(UNIT.sub("", street.upper()))[1:]
    out = []
    for i, w in enumerate(t):
        w = SUF.get(ORD.get(w, w), ORD.get(w, w))
        if w in DIR: continue
        if w in ("HWY", "HIGHWAY") or (w == "CR" and i == 0) or (w == "ST" and i == 0 and len(t) > 1):
            w = {"HWY": "HWY", "HIGHWAY": "HWY", "CR": "COUNTYRD", "ST": "SAINT"}[w]
        if w == "RD" and i == 0: w = "ROAD"
        if w == "AVE" and i == 0: w = "AVENUE"
        out.append(w)
    return "".join(out).replace("COUNTYROAD", "COUNTYRD").replace("ROADS", "RD")

def core(street):
    """Street name only: no number, unit, directionals or suffix (so Ford Ave == Ford St)."""
    t = toks(UNIT.sub("", street.upper()))[1:]
    t = [{"RT": "ROUTE", "RTE": "ROUTE"}.get(w, w) for w in t if w not in DIR and w not in FULLDIR]
    if len(t) > 1 and t[0] == "STATE" and t[1] in ("HWY", "HIGHWAY"): t = t[1:]
    # PA state routes: "PA-309", "State Route 309", "SR 309 Hwy" and "Route 309" are one road (2026-12-06).
    if len(t) > 1 and t[0] == "STATE" and t[1] == "ROUTE": t = t[1:]
    if len(t) > 1 and t[0] in ("PA", "SR") and t[1].isdigit(): t = ["ROUTE"] + t[1:]
    while len(t) > 1 and t[-1] in SUFFIXES: t = t[:-1]
    return canon("0 " + " ".join(t)) if t else ""

def split_addr(a):
    """'street, city, ST 12345' -> parts (also used for owner mailing addresses)."""
    p = [x.strip() for x in (a or "").split(",")]
    if len(p) < 3: return None
    m = re.match(r"^([A-Z]{2})\s+(\d{5})", p[-1])
    return {"street": ", ".join(p[:-2]), "city": p[-2], "state": m.group(1), "postal_code": m.group(2)} if m else None

def cand_unit(street):
    m = re.search(r"(?:#|UNIT|APT|STE|SPC|LOT)\s*#?\s*([A-Z0-9-]+)\s*$", street.upper())
    return m.group(1) if m else None

def notes_county(n):
    m = re.match(r"^(.*?) County, ([A-Z]{2}) ", n or "")
    return (m.group(1), m.group(2)) if m else ("", "")


# ---------------------------------------------------------------- source cleanup helpers (safe, deterministic)
_ALIAS_TAIL = re.compile(r"(?i)\s+(?:a/?k/?a|f/?k/?a)\b.*$")

def _within_one(a, b):
    """True when a and b differ by one substituted, inserted or deleted letter."""
    if a == b: return True
    if abs(len(a) - len(b)) > 1: return False
    if len(a) == len(b):
        d = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        return len(d) == 1 or (len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))

def _typo_fix(s):
    """Repair a one-letter typo in a DIRECTIONAL after the house number ('1618 NIRTH 30th St') or in the
    final SUFFIX word ('2124 E 42nd STREEET', '504 PEACOCK STRETE'). Never touches a word that is already a
    valid suffix/direction, never the street name itself, and needs 5+ letters so short names stay put."""
    t = s.split()
    if len(t) >= 3 and re.match(r"^\d", t[0]):
        w = t[1].upper()
        if len(w) == 5 and w not in FULLDIR and w not in DIR:
            for full in ("NORTH", "SOUTH"):
                if sum(x != y for x, y in zip(w, full)) == 1:
                    t[1] = full if t[1].isupper() else full.title(); break
        w = t[-1].upper().strip(".")
        if len(w) >= 5 and not w.endswith("S") and w not in SUFFIXES and w not in SUF:
            for full in ("STREET", "AVENUE", "ROAD", "DRIVE", "COURT", "LANE", "CIRCLE", "BOULEVARD"):
                if _within_one(w, full):
                    t[-1] = full if t[-1].isupper() else full.title(); break
    return " ".join(t)

def alias_variants(street):
    """The street as written, then each 'a/k/a' / 'f/k/a' alias that carries its own house number."""
    out = [street]
    for m in re.finditer(r"(?i)\b(?:a/?k/?a|f/?k/?a)\s+(\d.*?)(?=\s+(?:a/?k/?a|f/?k/?a)\b|$)", street or ""):
        out.append(m.group(1).strip())
    return out

# ---------------------------------------------------------------- source cleanup
def clean_src(street, z):
    """Fix source-side junk. Returns (street_without_unit, unit, zip5_or_empty, house_numbers)."""
    s = re.sub(r"\s+", " ", (street or "").strip())
    s = _ALIAS_TAIL.sub("", s)                                                       # '... A/K/A 81 PHEASANT RUN'
    s = re.sub(r"(?i)\s+(?:and|&)\s*$", "", s)                                       # '21 E BUTLER DR AND'
    s = _typo_fix(s)
    s = re.sub(r"(?i)([a-z])(apt|unit|ste)\b\s*", r"\1 \2 ", s)                      # 'Loopapt 109'
    s = re.sub(r"(?i)\b(North|South|East|West)\s+(N|S|E|W)\b$", lambda m: FULLDIR[m.group(1).upper()] + m.group(2).upper(), s)
    s = re.sub(r"(?i)\b(North|South|East|West)\s+(North|South|East|West)\b$", lambda m: FULLDIR[m.group(1).upper()] + FULLDIR[m.group(2).upper()], s)
    unit = None
    m = re.search(r"(?i)\s+(?:unit|apt|ste|spc|lot|#)\s*#?\s*([A-Z0-9-]+)$", s)
    if m:
        unit = m.group(1).upper(); s = s[:m.start()]
    else:
        t = s.split()
        if len(t) >= 3 and t[-2].upper().strip(".") in ROUTEISH:
            pass                                                                     # 'Highway 6': the number is the road
        elif len(t) >= 4 and t[-2].upper().strip(".") in SUFFIXES and (
                (re.fullmatch(r"[A-Z]?\d+[A-Z0-9]*", t[-1], re.I)) or (len(t[-1]) == 1 and t[-1].isalpha() and t[-1].upper() not in DIR)):
            unit = t[-1].upper(); s = " ".join(t[:-1])                               # 'Aster Ct 9'
    hns = []
    m = (re.match(r"^(\d+)-(\d+)\s+(.*)$", s) or re.match(r"^(\d+)\s+(\d{3,})\s+(.*)$", s)
         or re.match(r"(?i)^(\d+)\s+(?:and|&)\s+(\d+)\s+(.*)$", s))               # '330 AND 400 Valley Rd\'
    if m and not re.match(r"(?i)^(st|nd|rd|th)\b", m.group(3)):
        hns = [m.group(1), m.group(2)]; s = m.group(1) + " " + m.group(3)            # '19768 19800 S Elm Ave'
    m = re.match(r"^(\d+)([A-Z])\s+(.*)$", s, re.I)
    if m:
        unit = unit or m.group(2).upper(); s = m.group(1) + " " + m.group(3)         # '308A Truman St'
    zz = re.sub(r"\D", "", z or "")
    return s, unit, (zz if len(zz) == 5 else ""), hns

def street_aliases(rest, county):
    out, w = [], rest.split()
    if w and county:                                                                 # 'Mc 8063' -> 'Marion County 8063'
        init = "".join(x[0] for x in county.upper().split())
        if w[0].upper() in (init, init + "O") and len(w[0]) <= 3:
            out.append(" ".join([county + " County"] + w[1:]))
    ab = " ".join(SUF.get(x.upper(), x) if x.upper() in SUF else x for x in w)   # 'Lake Shore Drive' -> 'Lake Shore Dr'
    out.append(ab)
    out += [re.sub(r"(?i)\b(Rt|Rte)\b", "Route", rest), re.sub(r"(?i)^State (Hwy|Highway)\b", "Highway", rest),
            re.sub(r"(?i)\bHwy\b", "Highway", rest)]
    return [x for i, x in enumerate(out) if x and x != rest and x not in out[:i]]

def apn_variants(a):
    a = (a or "").strip()
    if not a or re.fullmatch(r"\d(\.\d+)?E\+\d+", a, re.I): return []            # Excel scientific notation: digits are gone
    out = [a, re.sub(r"[^A-Za-z0-9]", "", a), re.sub(r"[-\s]", "", a)]
    out += [x[:-1] for x in list(out) if len(x) > 6 and x[-1].isalpha()]              # 036062-0000R -> 036062-0000
    out += ["0" + x for x in list(out) if x.isdigit()]
    # SiftMap's APN search is case-sensitive and stores letters in lowercase ("49-41-11-af-0240"
    # is found, "49-41-11-AF-0240" is not), so every variant with a letter is also tried lowercased.
    # Appended last, so the order of the existing tries (and every existing match) is unchanged.
    out += [x.lower() for x in list(out) if x != x.lower()]
    seen, r = set(), []
    for x in out:
        if x and x not in seen: seen.add(x); r.append(x)
    return r

# ---------------------------------------------------------------- matching stages
def quick(street, city, state, z):
    """Stage 1: the plain match (house number, a shared street-name token, ZIP or city agreement)."""
    hn = (toks(street) or [""])[0]
    def nt(s):
        return {x for x in toks(s)[1:] if x not in SUFFIXES and x not in DIR and x not in ("APT", "UNIT", "STE") and not x.isdigit()}
    for c in ac("%s, %s, %s %s" % (street, city, state, z), 5):
        ca = split_addr(c.get("address"))
        if not ca or ca["state"] != state or (toks(ca["street"]) or [""])[0] != hn: continue
        if not (nt(street) & nt(ca["street"])): continue
        if ca["postal_code"] != z and toks(ca["city"]) != toks(city): continue
        u = cand_unit(street); cu = cand_unit(ca["street"])
        if (u or cu) and nu(u) != nu(cu): continue                                   # unit must agree exactly
        return c, ca, detail(c["id"]), "quick"
    return None

def state_apn_variants(apn, state, county):
    """The parcel in the shape SiftMap stores for this county, where a state pack has verified it
    (Ohio, Florida: foreclosure_listings/states/<st>/apn_formats.py). Empty when unknown."""
    try:
        from foreclosure_listings import siftmap_resolve
        return siftmap_resolve.state_variants(state, county, apn)
    except Exception:
        return []

def by_apn(apn, state, county):
    for v in list(dict.fromkeys(state_apn_variants(apn, state, county) + apn_variants(apn))):
        for c in ac(v, 6):
            ca = split_addr(c.get("address"))
            if not ca or ca["state"] != state: continue
            d = detail(c["id"])
            if d and norm_apn(d.get("apn")) in (norm_apn(apn), norm_apn(v)) and (not county or cty(d.get("county")) == cty(county)):
                return c, ca, d, "APN"
    return None

def sweep_by_apn(base, z, state, apn, county, maxd=10):
    want = {norm_apn(v) for v in apn_variants(apn)}
    if not want: return None
    name, n = " ".join(toks(base)[1:]), 0
    for q in ("%s, %s %s" % (name, state, z), "%s %s" % (name, state)):
        for c in ac(q, 25):
            ca = split_addr(c.get("address"))
            if not ca or ca["state"] != state or (z and ca["postal_code"] != z): continue
            if difflib.SequenceMatcher(None, core(base), core(ca["street"])).ratio() < 0.75: continue
            if n >= maxd: return None
            n += 1; d = detail(c["id"])
            if d and norm_apn(d.get("apn")) in want and (not county or cty(d.get("county")) == cty(county)):
                return c, ca, d, "APN+street sweep"
    return None

def relaxed_ok(unit, hn):
    """A source unit may be dropped when SiftMap's record has none ONLY when it is plainly noise: the
    unit repeats the house number ('9 Woodchuck Way # 9'). A real unit that SiftMap lacks stays a miss."""
    return nu(unit) == nu(hn)

def by_house(street, city, state, z, county):
    base, unit, zz, hns = clean_src(street, z)
    if not hns:
        m = re.match(r"^\d+", base); hns = [m.group(0)] if m else []
    if not hns: return None
    key_, best, seen = core(base), [], set()
    rest = base.split(" ", 1)[1] if " " in base else ""
    for hn in hns:
        b = "%s %s" % (hn, rest); qs = []
        if unit: qs += ["%s # %s, %s, %s %s" % (b, unit, city, state, zz), "%s # %s, %s %s" % (b, unit, state, zz)]
        qs += ["%s, %s, %s %s" % (b, city, state, zz), "%s %s, %s %s" % (hn, core(base).lower(), state, zz),
               "%s, %s %s" % (hn, state, zz), "%s %s, %s" % (hn, city, state), "%s, %s" % (b, state)]
        if county: qs.append("%s, %s County, %s" % (b, county, state))
        for al in street_aliases(rest, county):
            if unit: qs.append("%s %s # %s, %s %s" % (hn, al, unit, state, zz))
            qs += ["%s %s, %s %s" % (hn, al, state, zz), "%s %s, %s" % (hn, al, state)]
        for q in qs:
            for c in ac(q):
                if c["id"] in seen: continue
                seen.add(c["id"]); ca = split_addr(c.get("address"))
                if not ca or ca["state"] != state: continue
                m = re.match(r"^\d+", ca["street"])
                if not m or m.group(0) != hn: continue
                r = difflib.SequenceMatcher(None, key_, core(ca["street"])).ratio()
                if r < 0.80: continue
                cu = cand_unit(ca["street"])
                if unit and cu is None and not relaxed_ok(unit, hn): continue         # SiftMap has no unit: only noise may be dropped
                if unit and cu is not None and nu(cu) != nu(unit): continue           # a different unit is a different property
                if not unit and cu: continue
                best.append((r, c, ca))
    out = []
    for r, c, ca in sorted(best, key=lambda x: -x[0]):
        loc = (zz and ca["postal_code"] == zz) or toks(ca["city"]) == toks(city)
        d = detail(c["id"])
        ok_county = bool(county and d and cty(d.get("county")) == cty(county))
        zip_exact = bool(zz and ca["postal_code"] == zz)   # street + ZIP identical: the city is SiftMap's to name
        if d and county and d.get("county") and not ok_county and not zip_exact: continue              # wrong county: reject even if ZIP/city agree
        if loc or ok_county:
            out.append((r, c, ca, d, "house+fuzzy %.2f %s" % (r, "loc" if loc else "county")))
    if not out: return None
    tied = [o for o in out if o[0] == out[0][0]]
    if len({canon(o[2]["street"]) + str(cand_unit(o[2]["street"])) for o in tied}) > 1:
        # Two different properties tie on the street NAME (core() drops the suffix, so "65th Ter" and "65th St" both
        # score 1.0). Break the tie only when exactly one of them has the source's own suffix; otherwise do not guess.
        same = [o for o in tied if canon(o[2]["street"]) == canon(base)]
        if len({canon(o[2]["street"]) + str(cand_unit(o[2]["street"])) for o in same}) != 1:
            return None
        out = same + [o for o in out if o not in same]
    r, c, ca, d, how = out[0]
    return c, ca, d, how

def match(street, city, state, z, apn, county):
    """Try the street as written; a row that carries 'a/k/a <number> ...' then tries each alias too."""
    for variant in alias_variants(street):
        r = _match1(variant, city, state, z, apn, county)
        if r: return r
    return None

def _match1(street, city, state, z, apn, county):
    base, unit, zz, hns = clean_src(street, z)
    r = quick(street, city, state, zz or z)
    r = r or (by_apn(apn, state, county) if apn else None)
    r = r or by_house(street, city, state, z, county)
    if not r and apn: r = sweep_by_apn(base, zz, state, apn, county)
    return r

# ---------------------------------------------------------------- owner + APN + output
ENTITY = re.compile(r"\b(LLC|L\s?L\s?C|INC|CORP|CORPORATION|COMPANY|TRUST|TRUSTEES?|TR|TRS|TRE|TRST|EST|ESTATE OF|BANK|ASSOCIATION|ASSN|LP|LLP|PLLC|LTD|INSURANCE|TRUSTE|ASSOCIATES|PARTNERS(HIP)?|HOLDINGS?|PROPERTIES|INVESTMENTS?|ESTATE|MORTGAGE|FUND|GROUP|CHURCH|HOMES|REALTY|VENTURES|CAPITAL|SERVICES|ENTERPRISES|REVOCABLE|HOUSING|AUTHORITY|SECRETARY|DEVELOPMENT|MANAGEMENT|MINISTRIES|FOUNDATION|CO)\b\.?", re.I)
def tc(s): return s.title() if s.isupper() or s.islower() else s

def owner(full, first, last):
    full, first, last = (full or "").strip(), (first or "").strip(), (last or "").strip()
    if ENTITY.search(full) or ENTITY.search(last) or not (first or last):
        return "", tc(full or last)
    if first and last and len(full.split()) >= 2: return tc(first), tc(last)
    t = (full or last).replace(",", " ").split()
    if len(t) in (2, 3) and "&" not in t and t[0].upper() not in ("ST", "DE", "LA", "VAN", "VON", "MC", "DEL") \
            and (len(t) == 2 or len(t[2].rstrip(".")) == 1):
        return tc(t[1]), tc(t[0])                                                     # county order LAST FIRST [M]
    return "", tc(full or last)

def final_apn(src, sm):
    src, sm = (src or "").strip(), (sm or "").strip()
    if re.fullmatch(r"\d(\.\d+)?E\+\d+", src, re.I): return sm                        # Excel scientific notation
    if sm and re.fullmatch(r"\d{2}-\d{2}-(19|20)\d{2}", src) and re.fullmatch(r"\d{2}-\d{2}-00\d{2}", sm) and src[:6] == sm[:6]:
        return sm                                                                     # Excel turned the APN into a date
    return src or sm

COLS = ["Notes", "Property Street", "Property City", "Property State", "Property Zip Code", "Owner First Name", "Owner Last Name",
        "Mailing Street", "Mailing City", "Mailing State", "Mailing Zip Code", "APN", "Foreclosure Case Number"]

def process(i, r):
    street = " ".join((r.get("Property Street") or "").split()); city = (r.get("Property City") or "").strip()
    st = (r.get("Property State") or "").strip().upper(); z = zip5(r.get("Property Zip Code"))
    county, nst = notes_county(r.get("Notes"))
    issues = []
    if not re.match(r"^\d", street): issues.append("street missing or has no house number")
    if not city: issues.append("city missing")
    if not re.fullmatch(r"[A-Z]{2}", st): issues.append("state missing")
    if nst and st and nst != st: issues.append("state %s does not match notes county state %s" % (st, nst))
    m = None
    if not issues:
        # a unit number sitting in the ZIP field is junk, not a reason to give up: the county still anchors the match
        m = match(street, city, st, z, (r.get("APN") or "").strip(), county)
        if not m or not m[2]:
            issues.append("no confident SiftMap match")
            near = ac("%s, %s, %s %s" % (street, city, st, z), 1)
            if near: issues[0] += " (closest: %s)" % near[0].get("address")
    if issues: return i, None, issues
    c, ca, d, how = m
    oi, o = d.get("owner_info") or {}, c.get("owner") or {}
    full = oi.get("owner_name") or o.get("full_name") or ""
    f, l = owner(full, o.get("first_name"), o.get("last_name"))
    if not (f or l): return i, None, ["SiftMap has no owner name"]
    mail = split_addr(oi.get("owner_mail_address") or c.get("mailing_address")) or ca
    return i, {"Notes": r["Notes"], "Property Street": ca["street"], "Property City": ca["city"], "Property State": ca["state"],
               "Property Zip Code": ca["postal_code"], "Owner First Name": f, "Owner Last Name": l,
               "Mailing Street": mail.get("street", ""), "Mailing City": mail.get("city", ""), "Mailing State": mail.get("state", ""),
               "Mailing Zip Code": mail.get("postal_code", ""), "APN": final_apn(r.get("APN"), d.get("apn")),
               "Foreclosure Case Number": r.get("Foreclosure Case Number", ""),
               "_in_account": bool(c.get("in_my_account"))}, how

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src"); ap.add_argument("--out", default=os.path.join(ROOT, "output", "Sift_Imports"))
    ap.add_argument("--date"); ap.add_argument("--name", help="output base name (default: PF Xome Auction-com List <date>)"); ap.add_argument("--workers", type=int, default=3); ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    date = a.date or (re.search(r"(\d{2}-\d{2}-\d{4})", os.path.basename(a.src)) or [None, time.strftime("%m-%d-%Y")])[1]
    rows = list(csv.DictReader(open(a.src, encoding="utf-8-sig")))[: a.limit]
    res, lock, n = {}, threading.Lock(), [0]
    def run(ir):
        try: out = process(*ir)
        except Exception as e: out = (ir[0], None, ["error: %s" % e])
        with lock:
            n[0] += 1
            if n[0] % 100 == 0: print("%d/%d" % (n[0], len(rows)), flush=True)
        return out
    with ThreadPoolExecutor(a.workers) as ex:
        for i, ok, info in ex.map(run, enumerate(rows)): res[i] = (ok, info)
    good = [res[i][0] for i in range(len(rows)) if res[i][0]]
    # SiftMap already says whether the property is in the account (free, from the autocomplete hit).
    # The import file keeps its columns; the flag goes to a sidecar so "how many are new" is answerable.
    in_acct = [dict(g) for g in good if g.get("_in_account")]
    for g in good + in_acct:
        g.pop("_in_account", None)
    bad = [{**rows[i], "Review Reason": "; ".join(res[i][1])} for i in range(len(rows)) if not res[i][0]]
    os.makedirs(a.out, exist_ok=True)
    base = a.name or "PF Xome Auction-com List %s" % date
    p1, p2 = os.path.join(a.out, base + "_Sift_Import.csv"), os.path.join(a.out, base + "_Need_Review.csv")
    with open(p1, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, COLS); w.writeheader(); w.writerows(good)
    with open(p2, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, list(rows[0].keys()) + ["Review Reason"]); w.writeheader(); w.writerows(bad)
    p3 = os.path.join(a.out, base + "_Already_In_Sift.csv")
    with open(p3, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, COLS); w.writeheader(); w.writerows(in_acct)
    print("already in the Sift account: %d of %d imported  (new to the account: %d)"
          % (len(in_acct), len(good), len(good) - len(in_acct)))
    back = list(csv.DictReader(open(p1, encoding="utf-8")))
    fails = [b for b in back if not (b["Property Street"] and b["Property City"] and re.fullmatch(r"\d{5}", b["Property Zip Code"]) and (b["Owner First Name"] or b["Owner Last Name"]))]
    assert len(back) + len(bad) == len(rows), "row count mismatch"
    print("import %d  review %d  self-check failures %d" % (len(back), len(bad), len(fails))); print(p1); print(p2)
    return 1 if fails else 0

if __name__ == "__main__":
    sys.exit(main())
