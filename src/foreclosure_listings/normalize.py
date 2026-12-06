"""Parse and normalize the messy bits: addresses, dates, money.

Two different jobs live here and they must not be confused.

**Display normalization** makes an address look right to a human. That already
exists elsewhere in this repo (``knox_ftm_pull.normalize_address`` title-cases
for SiftMap) and is not what this module does.

**Match normalization** makes two spellings of one address collapse to a single
key. Eight sources abbreviate differently -- "Court", "Ct", "CT." all appear --
so without the full suffix table the same house arrives as three properties and
gets skip traced three times.

The unit is extracted into its own field rather than dropped. Two condos share
a street address and are different properties; folding the unit away silently
merges them.

``split_address_block`` is a superset of ``dispo_buyers.split_mail``, which
handles comma and semicolon forms only. Foreclosure Hotline emits a newline
form and Brock & Scott spells the state out in full; both break ``split_mail``.
That function is load-bearing in a paid SmartSkip path, so it is left alone and
this one is written fresh.
"""

import hashlib
import re
from datetime import date, datetime

# ── Street suffixes ────────────────────────────────────────────────────
# USPS Publication 28 Appendix C1, trimmed to what actually shows up in
# residential foreclosure data. Every variant maps to the canonical
# abbreviation so "Court", "Ct" and "CRT" all become "CT".
_SUFFIX = {
    "alley": "ALY", "aly": "ALY",
    "annex": "ANX", "anx": "ANX",
    "arcade": "ARC", "arc": "ARC",
    "avenue": "AVE", "ave": "AVE", "av": "AVE", "aven": "AVE", "avn": "AVE",
    "bayou": "BYU", "byu": "BYU",
    "beach": "BCH", "bch": "BCH",
    "bend": "BND", "bnd": "BND",
    "bluff": "BLF", "blf": "BLF", "bluffs": "BLFS",
    "bottom": "BTM", "btm": "BTM",
    "boulevard": "BLVD", "blvd": "BLVD", "boul": "BLVD", "boulv": "BLVD",
    "branch": "BR", "br": "BR", "brnch": "BR",
    "bridge": "BRG", "brg": "BRG", "brdge": "BRG",
    "brook": "BRK", "brk": "BRK", "brooks": "BRKS",
    "burg": "BG", "bg": "BG",
    "bypass": "BYP", "byp": "BYP",
    "camp": "CP", "cp": "CP", "cmp": "CP",
    "canyon": "CYN", "cyn": "CYN", "cnyn": "CYN",
    "cape": "CPE", "cpe": "CPE",
    "causeway": "CSWY", "cswy": "CSWY",
    "center": "CTR", "ctr": "CTR", "cen": "CTR", "cnter": "CTR", "centre": "CTR",
    "circle": "CIR", "cir": "CIR", "circ": "CIR", "crcl": "CIR",
    "cliff": "CLF", "clf": "CLF", "cliffs": "CLFS",
    "club": "CLB", "clb": "CLB",
    "common": "CMN", "cmn": "CMN", "commons": "CMNS",
    "corner": "COR", "cor": "COR", "corners": "CORS",
    "course": "CRSE", "crse": "CRSE",
    "court": "CT", "ct": "CT", "crt": "CT", "courts": "CTS",
    "cove": "CV", "cv": "CV", "coves": "CVS",
    "creek": "CRK", "crk": "CRK",
    "crescent": "CRES", "cres": "CRES",
    "crest": "CRST", "crst": "CRST",
    "crossing": "XING", "xing": "XING", "crssng": "XING",
    "crossroad": "XRD", "xrd": "XRD",
    "curve": "CURV", "curv": "CURV",
    "dale": "DL", "dl": "DL",
    "dam": "DM", "dm": "DM",
    "divide": "DV", "dv": "DV",
    "drive": "DR", "dr": "DR", "driv": "DR", "drv": "DR", "drives": "DRS",
    "estate": "EST", "est": "EST", "estates": "ESTS",
    "expressway": "EXPY", "expy": "EXPY", "express": "EXPY",
    "extension": "EXT", "ext": "EXT",
    "fall": "FALL", "falls": "FLS", "fls": "FLS",
    "ferry": "FRY", "fry": "FRY",
    "field": "FLD", "fld": "FLD", "fields": "FLDS",
    "flat": "FLT", "flt": "FLT", "flats": "FLTS",
    "ford": "FRD", "frd": "FRD",
    "forest": "FRST", "frst": "FRST",
    "forge": "FRG", "frg": "FRG",
    "fork": "FRK", "frk": "FRK", "forks": "FRKS",
    "fort": "FT", "ft": "FT",
    "freeway": "FWY", "fwy": "FWY",
    "garden": "GDN", "gdn": "GDN", "gardens": "GDNS", "gdns": "GDNS",
    "gateway": "GTWY", "gtwy": "GTWY",
    "glen": "GLN", "gln": "GLN",
    "green": "GRN", "grn": "GRN",
    "grove": "GRV", "grv": "GRV", "groves": "GRVS",
    "harbor": "HBR", "hbr": "HBR", "harbour": "HBR",
    "haven": "HVN", "hvn": "HVN",
    "heights": "HTS", "hts": "HTS", "height": "HTS",
    "highway": "HWY", "hwy": "HWY", "highwy": "HWY", "hiway": "HWY",
    "hill": "HL", "hl": "HL", "hills": "HLS", "hls": "HLS",
    "hollow": "HOLW", "holw": "HOLW", "hollows": "HOLW",
    "island": "IS", "is": "IS", "islands": "ISS",
    "junction": "JCT", "jct": "JCT",
    "key": "KY", "ky": "KY", "keys": "KYS",
    "knoll": "KNL", "knl": "KNL", "knolls": "KNLS",
    "lake": "LK", "lk": "LK", "lakes": "LKS",
    "landing": "LNDG", "lndg": "LNDG",
    "lane": "LN", "ln": "LN",
    "light": "LGT", "lgt": "LGT",
    "loaf": "LF", "lf": "LF",
    "lock": "LCK", "lck": "LCK",
    "lodge": "LDG", "ldg": "LDG",
    "loop": "LOOP",
    "mall": "MALL",
    "manor": "MNR", "mnr": "MNR", "manors": "MNRS",
    "meadow": "MDW", "mdw": "MDW", "meadows": "MDWS", "mdws": "MDWS",
    "mews": "MEWS",
    "mill": "ML", "ml": "ML", "mills": "MLS",
    "mission": "MSN", "msn": "MSN",
    "motorway": "MTWY",
    "mount": "MT", "mt": "MT",
    "mountain": "MTN", "mtn": "MTN", "mountains": "MTNS",
    "neck": "NCK", "nck": "NCK",
    "orchard": "ORCH", "orch": "ORCH",
    "oval": "OVAL",
    "overpass": "OPAS",
    "park": "PARK", "parks": "PARK",
    "parkway": "PKWY", "pkwy": "PKWY", "pky": "PKWY", "parkwy": "PKWY",
    "pass": "PASS", "passage": "PSGE",
    "path": "PATH",
    "pike": "PIKE",
    "pine": "PNE", "pines": "PNES",
    "place": "PL", "pl": "PL",
    "plain": "PLN", "pln": "PLN", "plains": "PLNS",
    "plaza": "PLZ", "plz": "PLZ",
    "point": "PT", "pt": "PT", "points": "PTS",
    "port": "PRT", "prt": "PRT", "ports": "PRTS",
    "prairie": "PR", "pr": "PR",
    "radial": "RADL",
    "ramp": "RAMP",
    "ranch": "RNCH", "rnch": "RNCH",
    "rapid": "RPD", "rapids": "RPDS",
    "rest": "RST", "rst": "RST",
    "ridge": "RDG", "rdg": "RDG", "ridges": "RDGS",
    "river": "RIV", "riv": "RIV",
    "road": "RD", "rd": "RD", "roads": "RDS",
    "route": "RTE", "rte": "RTE",
    "row": "ROW",
    "run": "RUN",
    "shoal": "SHL", "shoals": "SHLS",
    "shore": "SHR", "shr": "SHR", "shores": "SHRS",
    "spring": "SPG", "spg": "SPG", "springs": "SPGS", "spgs": "SPGS",
    "spur": "SPUR",
    "square": "SQ", "sq": "SQ", "squares": "SQS",
    "station": "STA", "sta": "STA",
    "stream": "STRM", "strm": "STRM",
    "street": "ST", "st": "ST", "str": "ST", "strt": "ST", "streets": "STS",
    "summit": "SMT", "smt": "SMT",
    "terrace": "TER", "ter": "TER", "terr": "TER",
    "throughway": "TRWY",
    "trace": "TRCE", "trce": "TRCE",
    "track": "TRAK", "trak": "TRAK",
    "trail": "TRL", "trl": "TRL",
    "trailer": "TRLR", "trlr": "TRLR",
    "tunnel": "TUNL", "tunl": "TUNL",
    "turnpike": "TPKE", "tpke": "TPKE",
    "underpass": "UPAS",
    "union": "UN", "un": "UN",
    "valley": "VLY", "vly": "VLY", "valleys": "VLYS",
    "viaduct": "VIA",
    "view": "VW", "vw": "VW", "views": "VWS",
    "village": "VLG", "vlg": "VLG", "villages": "VLGS",
    "ville": "VL",
    "vista": "VIS", "vis": "VIS",
    "walk": "WALK", "walks": "WALK",
    "wall": "WALL",
    "way": "WAY", "wy": "WAY", "ways": "WAYS",
    "well": "WL", "wells": "WLS",
}

_DIRECTIONAL = {
    "north": "N", "n": "N", "south": "S", "s": "S",
    "east": "E", "e": "E", "west": "W", "w": "W",
    "northeast": "NE", "ne": "NE", "northwest": "NW", "nw": "NW",
    "southeast": "SE", "se": "SE", "southwest": "SW", "sw": "SW",
}

_ORDINAL = {
    "first": "1ST", "second": "2ND", "third": "3RD", "fourth": "4TH",
    "fifth": "5TH", "sixth": "6TH", "seventh": "7TH", "eighth": "8TH",
    "ninth": "9TH", "tenth": "10TH", "eleventh": "11TH", "twelfth": "12TH",
}

# Unit designators. "#" is included because Halliday writes "219 Pleasure
# Point Road #B3".
#
# The word boundary belongs to the keyword alternative ONLY. Putting a leading
# \b in front of the whole group silently kills the "#" case: in "Road #B3"
# the characters either side of the boundary are a space and a "#", both
# non-word, so \b never matches and the unit stays glued to the street. That
# shipped in the first version and the fixture test below exists to keep it
# from coming back.
_UNIT_RE = re.compile(
    # "(?:NO...)?": Massachusetts writes "Unit No. 9" / "Unit No.79", and the
    # "No." is not the unit.
    r"(?:\b(APT|APARTMENT|UNIT|STE|SUITE|BLDG|BUILDING|LOT|RM|ROOM|FL|FLOOR|TRLR|PMB)\.?\s*"
    r"(?:NO\b\.?\s*)?|#\s*)"
    r"([A-Za-z0-9-]+)\s*$",
    re.I,
)

_STATE_NAMES = {
    "alabama": "AL", "georgia": "GA", "mississippi": "MS", "tennessee": "TN",
    "florida": "FL", "texas": "TX", "illinois": "IL", "louisiana": "LA",
    "south carolina": "SC", "north carolina": "NC", "virginia": "VA",
    "arkansas": "AR", "kentucky": "KY", "missouri": "MO",
    "massachusetts": "MA",
    "ohio": "OH",
    "connecticut": "CT", "pennsylvania": "PA",
}

# The comma is optional because RAS Crane writes "MEMPHIS, TN, 38125"; without
# it the ZIP was peeled off alone and the bare "TN" became the city.
_ZIP_TAIL_RE = re.compile(r"\b([A-Za-z]{2}),?\s+(\d{5})(?:-\d{4})?\s*$")
_ZIP_ONLY_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\s*$")


# ── Street normalization ───────────────────────────────────────────────


def extract_unit(street: str):
    """Split a trailing unit designator off a street line.

    Returns ``(street_without_unit, unit)``. A bare trailing "#" with nothing
    after it is noise and is dropped rather than becoming a unit.
    """
    s = (street or "").strip().rstrip(",")
    m = _UNIT_RE.search(s)
    if not m:
        return s, ""
    unit = m.group(2).strip().upper()
    if not unit:
        return s, ""
    return s[: m.start()].strip().rstrip(",").strip(), unit


def normalize_street(street: str) -> str:
    """Canonical uppercase form of a street line, for matching only.

    Not for display. Punctuation goes, suffixes and directionals collapse to
    their USPS abbreviation, and spelled-out ordinals become digits so
    "Fifth Avenue" and "5th Ave" are one key.
    """
    # County-road spellings are collapsed here as well as in
    # standardize_street, and that is load-bearing rather than tidy: the
    # ledger keys on this function, so if display standardization turned
    # "375 Co Rd 361" into "375 County Road 361" while the key did not follow,
    # the house would hash differently on the next run and be re-emitted as a
    # brand new lead. One property, two paid skip traces.
    s = _expand_county_road((street or "").upper())
    s = s.replace("&", " AND ")
    s = re.sub(r"[.,;:'\"()]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""

    tokens = s.split(" ")
    out = []
    last = len(tokens) - 1
    for i, tok in enumerate(tokens):
        low = tok.lower()
        if low in _ORDINAL:
            out.append(_ORDINAL[low])
            continue
        # Directionals only count where address grammar puts them:
        #   <number> <pre-directional> <name> <suffix> <post-directional>
        # so index 0 or 1 (a pre-directional sits AFTER the house number --
        # "3506 South Georgetown Dr"), or the final token ("305 McNutt Dr NW").
        # A directional word anywhere else is part of the street name.
        if low in _DIRECTIONAL and (i <= 1 or i == last):
            out.append(_DIRECTIONAL[low])
            continue
        if low in _SUFFIX and i > 0:
            out.append(_SUFFIX[low])
            continue
        out.append(tok)
    return " ".join(out)


# ── Display standardization ────────────────────────────────────────────

# County roads are street NAMES, not Publication 28 suffixes, and the
# publishers spell them four different ways: "Co Rd 361", "County Rd 90",
# "County Road 588", "County Highway 57". Smarty returns the spelled-out
# form, so that is the one to converge on -- choosing it means a row
# standardized here and a row verified by Smarty are the same string rather
# than two spellings of it.
#
# "CO" is matched as a whole word only, so "Cove Road" and "Rico Rd" are left
# alone.
_COUNTY_ROAD_RE = re.compile(
    r"\b(?:CO|CTY|COUNTY)\.?\s+(RD|ROAD|HWY|HIGHWAY|LN|LINE)\b\.?", re.I)

_COUNTY_ROAD_WORD = {
    "RD": "County Road", "ROAD": "County Road",
    "HWY": "County Highway", "HIGHWAY": "County Highway",
    "LN": "County Line", "LINE": "County Line",
}

_ORDINAL_CASE_RE = re.compile(r"^(\d+)(ST|ND|RD|TH)$", re.I)


def _expand_county_road(s: str) -> str:
    return _COUNTY_ROAD_RE.sub(
        lambda m: _COUNTY_ROAD_WORD[m.group(1).upper()], s or "")


_UNAMBIGUOUS_SUFFIX = frozenset({
    "street", "avenue", "road", "drive", "lane", "court", "boulevard", "place", "terrace",
    "parkway", "circle", "highway", "turnpike", "trail"})


def standardize_street(street: str) -> str:
    """USPS-style display form of a street line, for the deliverable.

    A sibling of ``normalize_street``, not a replacement. That one builds a
    matching key and can be as aggressive as it likes, because its output is
    only ever compared against its own output. This one is read by a
    skip-trace vendor, so it changes only the tokens address grammar lets it
    identify with confidence -- the suffix slot, the two directional slots,
    ordinal casing and county-road naming -- and leaves every other token
    byte-identical. Title-casing the whole line would be the obvious shortcut
    and it would turn "McNutt" into "Mcnutt".

    Output form deliberately matches Smarty's ``delivery_line_1`` ("519
    Auburn Ave", not "519 AUBURN AVE"), so a row standardized locally and a
    row verified by Smarty are one string instead of two spellings.

    **The suffix slot is positional, and that is the whole difficulty.** A
    suffix word is only a suffix where address grammar puts one: last, or
    second-to-last behind a post-directional, and only with at least one token
    of actual street NAME in front of it. Without that last condition
    "5200 Avenue Q" becomes "5200 Ave Q" (there "Avenue" is the name) and
    "108 W Green" becomes "108 W Grn" -- GREEN really is a Publication 28
    suffix, but a street cannot be a number, a directional and a suffix with
    no name at all.
    """
    s = re.sub(r"\s+", " ", (street or "").strip()).strip(" ,").strip()
    if not s:
        return ""
    s = _expand_county_road(s)
    s = re.sub(r"\s+", " ", s).strip()

    tokens = s.split(" ")
    last = len(tokens) - 1

    # A post-directional needs a number, a name and a suffix ahead of it, so
    # the earliest it can sit is index 3. Anything earlier is a street named
    # after a direction ("100 North", "12 West Lane").
    def _k(tok):
        return tok.lower().strip('.')

    post_dir = last if last >= 3 and _k(tokens[last]) in _DIRECTIONAL else -1

    # A pre-directional sits immediately after the house number.
    pre_dir = 1 if last >= 3 and _k(tokens[1]) in _DIRECTIONAL else -1

    suffix_at = post_dir - 1 if post_dir != -1 else last

    # Where the street NAME can start. A directional right after the house
    # number consumes that slot whether or not it is being abbreviated, which
    # is what makes "108 W Green" keep its Green: name_from becomes 2, the
    # suffix slot is still 2, and a line cannot be a number, a directional and
    # a suffix with no name at all. The same test leaves the genuinely
    # ambiguous "12 West Lane" alone, which is the right way to be wrong.
    name_from = 2 if last >= 2 and _k(tokens[1]) in _DIRECTIONAL else 1
    # "38 South Street", "628 North Avenue": a SPELLED-OUT cardinal is the street's name, and the
    # word after it is unmistakably the suffix. (A bare letter, "108 W Green", is still left alone.)
    if (last == 2 and _k(tokens[1]) in ("north", "south", "east", "west")
            and _k(tokens[2]) in _UNAMBIGUOUS_SUFFIX):
        name_from = 1
    if not (suffix_at >= name_from + 1 and _k(tokens[suffix_at]) in _SUFFIX):
        suffix_at = -1

    out = []
    for i, tok in enumerate(tokens):
        if i == suffix_at:
            out.append(_SUFFIX[_k(tok)].title())
            continue
        if i in (pre_dir, post_dir):
            out.append(_DIRECTIONAL[_k(tok)])
            continue
        m = _ORDINAL_CASE_RE.match(tok)
        if m:
            out.append(m.group(1) + m.group(2).lower())
            continue
        out.append(tok)
    return " ".join(out)


def zip5(z: str) -> str:
    m = re.match(r"^\s*(\d{5})", z or "")
    return m.group(1) if m else ""


def property_key(street: str, unit: str, zipcode: str) -> str:
    """Identity of a *house*. The ledger keys on this.

    Deliberately excludes the sale date, so a postponed auction is recognised
    as the same property rather than as a new lead. Also excludes the case
    number: eight vendors control their own numbering, and any one of them
    renumbering would make all their listings look new and trigger a flood of
    duplicate paid skip traces.
    """
    raw = f"{normalize_street(street)}|{(unit or '').upper()}|{zip5(zipcode)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def merge_key(street: str, unit: str, zipcode: str, sale_date) -> str:
    """Identity of a *sale event*. The combined CSV dedupes on this."""
    d = sale_date.isoformat() if isinstance(sale_date, date) else str(sale_date or "")
    raw = f"{normalize_street(street)}|{(unit or '').upper()}|{zip5(zipcode)}|{d}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# ── Address block splitting ────────────────────────────────────────────


def split_address_block(text: str):
    """Split a free-form address block into ``(street, city, state, zip)``.

    Handles every form these eight sources actually emit:

        "1605 Sandstone Court, Montgomery"                  (no state, no zip)
        "3506 S Georgetown Dr, Montgomery, AL 36109"
        "308 Early Harvest Court\\nHarvest AL 35749"          (newline)
        "1078 County Road 7 Woodville, Alabama 35776"        (state spelled out)

    Missing pieces come back empty rather than guessed. An invented city is
    worse than a blank one, because Smarty will happily verify a real address
    in the wrong town.
    """
    t = (text or "").replace("\r", "\n").strip()
    if not t:
        return "", "", "", ""

    # A run of two or more spaces is a separator, not whitespace. Brock &
    # Scott renders "1078 County Road 7   Woodville, Alabama 35776" in a
    # single cell with three spaces where other sites put a <br>. Promote it
    # to a newline BEFORE collapsing whitespace -- collapsing first destroys
    # the only signal that says where the street ends.
    t = re.sub(r"[ \t]{2,}", "\n", t)
    t = re.sub(r"[ \t]+", " ", t)
    # A newline is a stronger separator than a comma, so it wins.
    parts = [p.strip().strip(",") for p in t.split("\n") if p.strip()]
    if len(parts) >= 2:
        street = parts[0]
        tail = " ".join(parts[1:])
    else:
        street, tail = None, t

    state, zipcode = "", ""

    def _peel(s: str):
        """Take a trailing 'ST 12345', 'State Name 12345' or bare zip off s."""
        nonlocal state, zipcode
        s = s.strip().strip(",").strip()
        m = _ZIP_TAIL_RE.search(s)
        if m:
            state, zipcode = m.group(1).upper(), m.group(2)
            return s[: m.start()].strip().strip(",").strip()
        for name, abbr in _STATE_NAMES.items():
            m2 = re.search(rf"\b{re.escape(name)}\b\s*,?\s*(\d{{5}})?(?:-\d{{4}})?\s*$", s, re.I)
            if m2:
                state = abbr
                zipcode = m2.group(1) or ""
                return s[: m2.start()].strip().strip(",").strip()
        m3 = _ZIP_ONLY_RE.search(s)
        if m3:
            zipcode = m3.group(1)
            return s[: m3.start()].strip().strip(",").strip()
        m4 = re.search(r",\s*([A-Za-z]{2})\s*$", s)
        if m4:
            state = m4.group(1).upper()
            return s[: m4.start()].strip()
        return s

    tail = _peel(tail)

    if street is None:
        # Single line: the last comma-separated chunk is the city.
        chunks = [c.strip() for c in tail.split(",") if c.strip()]
        if len(chunks) >= 2:
            street = ", ".join(chunks[:-1])
            city = chunks[-1]
        else:
            # No comma at all: "1078 County Road 7 Woodville" -- the city is
            # the trailing capitalized run. Too ambiguous to guess safely, so
            # the whole thing stays as street and Smarty sorts it out.
            street, city = tail, ""
    else:
        chunks = [c.strip() for c in tail.split(",") if c.strip()]
        city = chunks[-1] if chunks else ""
        if len(chunks) > 1:
            street = f"{street}, {', '.join(chunks[:-1])}"

    return street.strip().strip(","), city.strip().strip(","), state, zipcode


# ── Dates and money ────────────────────────────────────────────────────

_DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%m-%d-%Y", "%b %d, %Y", "%B %d, %Y")


def parse_date(text: str):
    """Parse a sale date. Returns a ``date`` or None -- never a guess."""
    t = (text or "").strip()
    if not t:
        return None
    t = re.sub(r"\s+", " ", t)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", t)
    if m:
        mo, dy, yr = (int(g) for g in m.groups())
        if yr < 100:
            yr += 2000
        try:
            return date(yr, mo, dy)
        except ValueError:
            return None
    return None


def fmt_date_notes(d) -> str:
    """``MM-DD-YYYY``, the format the Notes column is specified in."""
    return d.strftime("%m-%d-%Y") if isinstance(d, date) else ""


def parse_money(text: str) -> str:
    """Normalize a bid to a plain decimal string, or empty.

    ``0.00`` is treated as *absent*, not as a zero bid. Every one of these
    sites publishes 0.00 to mean "opening bid not yet set", and carrying it
    through as a number would put a literal $0 in front of a buyer.
    """
    t = (text or "").strip()
    if not t:
        return ""
    m = re.search(r"[\d,]+(?:\.\d{1,2})?", t)
    if not m:
        return ""
    val = m.group(0).replace(",", "")
    try:
        if float(val) == 0:
            return ""
    except ValueError:
        return ""
    return val


def clean_text(text: str) -> str:
    """Collapse whitespace and non-breaking spaces from a scraped cell."""
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def cell_text(text: str) -> str:
    """Clean a table cell while PRESERVING a multi-space column separator.

    Use this, not ``clean_text``, when pulling cells out of a table. Brock &
    Scott packs street and city into one cell divided by a run of spaces where
    other sites use a <br>, and ``clean_text`` flattens that run to a single
    space -- destroying the only evidence of where the street ends and handing
    ``split_address_block`` an unsplittable blob. The city then silently
    vanishes into the street and the row ships with no city at all.

    Runs of two or more spaces become newlines, which every downstream
    splitter already treats as a hard separator; single spaces collapse as
    usual.
    """
    t = (text or "").replace("\xa0", " ")
    t = re.sub(r"[ \t]{2,}", "\n", t)
    t = re.sub(r"[ \t]+", " ", t)
    return "\n".join(line.strip() for line in t.split("\n") if line.strip())
