"""Pure text extraction for one New York foreclosure-sale notice.

New York notices are free text that a newspaper (or an ad-invoice wrapper
around it) has line-broken and hyphenated, so there is no table to read. The
fields we need are formulaic enough that regex gets most of them:

    "...Referee will sell at public auction at the Chemung County Courthouse,
     ... on the 16th day of December, 2026 at 2:00 PM. ... Premises known as
     52 Crestview Drive West, Pine City, NY 14871. (Tax Parcel: 109.09-4-1)"

What regex cannot read confidently goes to a review queue (``review.py``)
instead of being guessed: a wrong address is worse than a missing one because
it gets skip traced.

Nothing here touches the network or the disk.
"""

import re
from datetime import date

MONTHS = ("January|February|March|April|May|June|July|August|September|"
          "October|November|December")
_MONTH_NUM = {m.lower(): i + 1 for i, m in enumerate(MONTHS.split("|"))}

# ── text cleanup ───────────────────────────────────────────────────────

# Newspaper column breaks: "Ref- eree", "De- cember", "Court- house".
_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-\s+(?=[a-z])")
# The same break in an ALL-CAPS notice: "ADMIN- ISTRATOR".
_HYPHEN_BREAK_CAPS = re.compile(r"(?<=[A-Z]{2})-\s+(?=[A-Z]{2})")


def clean(text: str) -> str:
    t = (text or "").replace(" ", " ").replace("\x94", '"').replace("\x93", '"')
    t = _HYPHEN_BREAK.sub("", t)
    t = _HYPHEN_BREAK_CAPS.sub("", t)
    return re.sub(r"\s+", " ", t).strip()


# ── is it a foreclosure SALE notice ────────────────────────────────────

_FORECLOSURE = re.compile(
    r"(judg?ment\s+(?:of|for|in)\s+foreclosure|foreclosure\s+(?:and|&)\s+sale|"
    r"action\s+to\s+foreclose|foreclosure\s+action|foreclosure\s+sale)", re.I)
_SALE = re.compile(
    r"(will\s+sell|be\s+sold|to\s+be\s+sold|sell\s+at|public\s+auction|"
    r"notice\s+of\s+sale|referee'?s?\s+sale|sale\s+of\s+the\s+premises)", re.I)
# A summons that starts a foreclosure case mentions "foreclose" and a mortgaged
# premises but sells nothing, so it never carries a sale date.
_SUMMONS = re.compile(r"\bSUMMONS\b|you\s+are\s+hereby\s+summoned", re.I)
_AUCTION_VERB = re.compile(
    r"(will\s+sell|to\s+be\s+sold|sell\s+at\s+public\s+auction|"
    r"will\s+be\s+sold|offered\s+for\s+sale)", re.I)


def is_sale_notice(text: str) -> bool:
    t = clean(text)
    if not (_FORECLOSURE.search(t) and _SALE.search(t)):
        return False
    if _SUMMONS.search(t[:600]) and not _AUCTION_VERB.search(t):
        return False
    return True


# ── address ────────────────────────────────────────────────────────────

_SUFFIX = (
    r"Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Court|Ct|Boulevard|Blvd|"
    r"Place|Pl|Way|Terrace|Ter|Parkway|Pkwy|Circle|Cir|Highway|Hwy|Turnpike|Tpke|"
    r"Trail|Trl|Path|Square|Sq|Plaza|Loop|Ridge|Run|Row|Walk|Crescent|Cres|"
    r"Alley|Park|Pike|Point|Pt|Heights|Hts|Hollow|Mews|Bend|Cove|Landing|"
    r"Grove|Green|Glen|Gate|Close|Commons|Crossing|Extension|Ext|Expressway|"
    r"Lake|Hill|Mountain|Mtn|Island|Isle|Manor|Meadow|Orchard|Overlook|Pass|"
    r"Pond|Ranch|Spur|Station|Vista|Woods|Branch|Brook|Bridge|Camp|Cut|Dale|"
    r"Estates|Field|Fields|Forest|Garden|Gardens|Harbor|Haven|Knoll|Lodge|"
    r"Mill|Neck|Peak|Pines|Plain|Port|Rise|River|Rock|Shore|Springs|"
    r"Summit|Union|Valley|View|Village|Wood"
)
_DIR = r"(?:N|S|E|W|NE|NW|SE|SW|North|South|East|West|Northeast|Northwest|Southeast|Southwest)"
_ROUTE = (r"(?:(?:State|County|US|U\.S\.|NYS|NY|Co\.?)\s+)?(?:Route|Rte\.?|Rt\.?|Highway|Hwy\.?|"
          r"Road|Rd\.?|Cr|CR)\s+\d+[A-Za-z]?(?:\s*-\s*\d+)?")
_UNIT = r"(?:\s+(?:#\s*)?(?:\d{1,3}[A-Za-z]{1,2}|[A-Za-z]\d{1,3})(?=\s*,)|,?\s*(?:Apt\.?|Apartment|Unit|Suite|Ste\.?|Fl\.?|Floor|#)\s*[\w\-]+)?"
_NUM = r"\d[\dA-Za-z]*(?:\s*[-–/]\s*\d+[A-Za-z]?)?"
_NAME_WORD = r"[A-Za-z0-9.'&#’\-]+"

STREET_RE = re.compile(
    r"(?P<street>" + _NUM + r"\s+(?:" + _ROUTE + r"|(?:" + _NAME_WORD + r"\s+){0,5}?(?:" + _SUFFIX +
    r")\b\.?(?:\s+" + _DIR + r"\b\.?)?)" + _UNIT + r")", re.I)

# A street with no suffix at all ("5763 Sodus Shores, Sodus, NY 14551"). Only trusted when it
# sits right after a STRONG cue and is followed by ", City, NY".
_BARE_STREET = re.compile(
    r"(?P<street>" + _NUM + r"\s+(?:" + _NAME_WORD + r"\s+){0,3}?" + _NAME_WORD + r")"
    r"(?=\s*,\s*[A-Za-z][A-Za-z .'-]{1,30},\s*(?:NY|N\.Y\.|New\s+York)\b)", re.I)

# Words that are a street suffix on their own AND a normal street name, so the
# lazy match above can stop on them too early ("201 Park" -> "201 Park Avenue").
_STRONG = re.compile(
    r"(?<![A-Za-z])\s*(Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Court|Ct|Boulevard|Blvd|Place|Pl|Way|"
    r"Terrace|Ter|Parkway|Pkwy|Circle|Cir|Highway|Hwy|Turnpike|Tpke|Trail|Trl)\b\.?"
    r"(?:\s+" + _DIR + r"\b\.?)?", re.I)

_SEG_END = re.compile(
    r"(?<![A-Za-z])(Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Court|Ct|Boulevard|Blvd|Place|Pl|Way|Terrace|"
    r"Parkway|Pkwy|Circle|Cir|Highway|Hwy|Turnpike|Tpke|Trail)\.?(?:\s+" + _DIR + r"\.?)?\s*$", re.I)

_AFTER = re.compile(
    r"^[\s,.;:\-]*(?:(?:Village|Town|City|Hamlet)\s+of\s+)?"
    r"(?P<city>[A-Za-z][A-Za-z ./'\-]{1,50}?)\s*[,.]?\s*"
    r"(?:(?<![A-Za-z])(?:NY|N\.Y\.|New\s+York)\b[.,\s]*(?P<zip>\d{5})?|(?P<zip2>\d{5})\b)", re.I)
# "Stafford aka Town of Stafford", "Suffern a/k/a Airmont": the first name is kept and the other is
# carried as an alias for a human (or SiftMap) to pick. It must never be glued into the city, and
# NY must not be matched as the tail of a word (it turned Stony Point into "Sto", Albany into "Alba").
_CITY_ALIAS = re.compile(r"^(?P<c>.+?)\s+(?:a\s*/\s*k\s*/\s*a|k\s*/\s*a|aka)\s+(?P<a>.+)$", re.I)
_BOROUGH = re.compile(r"borough\s*[:\-]?\s*(Brooklyn|Manhattan|Bronx|Queens|Staten\s+Island)", re.I)
_ZIP_ANY = re.compile(r"\b(\d{5})(?:-\d{4})?\b")

# STRONG cues name the property outright. WEAK ones ("known as", "k/a", "located at") also
# introduce the courthouse and the law firm, so they are only used when no strong cue yields
# a street, and never when courthouse words sit just before them.
_STRONG_CUES = re.compile(
    r"(mortgaged\s+property\s*[:\-]|property\s+address\s*(?:is|:)?|street\s+address"
    r"(?:\s+of\s+the\s+(?:premises|property))?\s*(?:is|:)?|"
    r"(?:premises|property|prem\.?)\s+(?:is\s+)?(?:more\s+)?(?:commonly\s+)?"
    r"(?:known|designated|described|located|k\s*/\s*a)"
    r"(?:\s+(?:as|at|by))?\s*(?:the\s+)?(?:street\s+address\s*)?[:\-]?|"
    r"(?:commonly|more\s+commonly)\s+known\s+as\s*:?)", re.I)
_WEAK_CUES = re.compile(
    r"(known\s+as\s*:?|\bk\s*/\s*a\b|\ba\s*/\s*k\s*/\s*a\b|located\s+at\s*:?)", re.I)
_VENUE = re.compile(
    r"(court\s*house|courts?\s+facility|municipal|county\s+(?:building|office)|lobby|rotunda|steps|"
    r"auction\s+(?:at|in)|sell\s+at|to\s+be\s+held|held\s+at|attorney|law\s+(?:office|firm)|esq|llp|pllc)", re.I)

_NOT_STREET = re.compile(
    r"\b(courthouse|court\s*house|county\s+court|supreme\s+court|municipal\s+center|"
    r"government\s+center|city\s+hall|town\s+hall|law\s+office|attorneys?|esq\b|llp|pllc|"
    r"plaintiff|ocwen\s+loan|mortgage\s+servic)", re.I)


def _case_city(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip(" ,.")
    return s.title() if s.isupper() else s


_COOP_ADDR = (
    re.compile(r"Address:\s*(?:Unit|Apt)\.?\s*/?\s*(?:Apt\.?)?\s*#?\s*(?P<unit>[\w-]+)\s*,\s*"
               r"(?P<street>\d[^,]{3,60}?),\s*(?P<city>[A-Za-z .'\-]+?),\s*(?:New\s+York|NY)\s*(?P<zip>\d{5})?", re.I),
    re.compile(r"Proprietary\s+Lease\s+to\s+(?P<street>\d[^,]{3,60}?),\s*#?(?P<unit>[\w-]+)\s*,\s*"
               r"(?P<city>[A-Za-z .'\-]+?),\s*(?:New\s+York|NY)\s*(?P<zip>\d{5})?", re.I),
)


def extract_address(text: str) -> dict:
    """First street address that follows a premises cue, or {}.

    Cue-anchored on purpose: the courthouse, the law firm and the lender all
    have street addresses in the same notice and none of them is the property.
    Co-op notices state the shareholder's address outright and are read first:
    without that rule two different co-ops both read the courthouse's street.
    """
    t = clean(text)
    for _p in _COOP_ADDR:
        cm = _p.search(t)
        if cm:
            return {"street": re.sub(r"\s+", " ", cm.group("street")).strip(" ,.") + " Apt " + cm.group("unit"),
                    "city": _case_city(cm.group("city")), "zip": cm.group("zip") or "",
                    "aliases": [], "alias_city": ""}
    cues = list(_STRONG_CUES.finditer(t)) + [
        c for c in _WEAK_CUES.finditer(t) if not _VENUE.search(t[max(0, c.start() - 90): c.start()])]
    strong_ends = {c.end() for c in _STRONG_CUES.finditer(t)}
    for cue in cues:
        window = t[cue.end(): cue.end() + 220]
        m = STREET_RE.match(window.lstrip(" :,-"))
        if not m:
            m = STREET_RE.search(window[:90])
            if not m and cue.end() in strong_ends:
                m = _BARE_STREET.match(window.lstrip(" :,-"))
            if not m:
                continue
        street = re.sub(r"\s+", " ", m.group("street")).strip(" ,.")
        if _NOT_STREET.search(window[:max(0, m.start())]) and m.start() > 25:
            continue
        end = m.end()
        # "9 Lake Region Boulevard": the lazy match stops on the first suffix word ("Lake"). If the
        # text up to the next comma ENDS in a strong suffix, that whole segment is the street.
        _lead = window.lstrip(" :,-")
        seg = re.match(r"[^,;]{3,70}", _lead)
        if (seg and seg.start() == m.start() and seg.end() > m.end() and _SEG_END.search(seg.group(0))
                and re.fullmatch(r"[A-Za-z .'-]+", seg.group(0)[m.end() - m.start():])
                and not re.search(r"\b(?:a\s*/\s*k\s*/\s*a|k\s*/\s*a|aka|and|&)\b", seg.group(0), re.I)):
            street = re.sub(r"\s+", " ", seg.group(0)).strip(" ,.")
            m = seg
            end = seg.end()
        # A weak suffix ("Park", "Forest") may be followed by the real one.
        ext = _STRONG.match(window.lstrip(" :,-")[m.end():]) if True else None
        if ext and not _STRONG.search(m.group("street")[-12:]):
            street = (street + " " + ext.group(0).strip()).strip(" ,.")
            end += ext.end()
        after = re.sub(r"\((?:Town|Village|City|Hamlet)\s+of[^)]*\)", " ", window.lstrip(" :,-")[end:end + 110])[:90]
        city, zip_, alias_city = "", "", ""
        # "97 Route 139 a/k/a 97 Primrose Street, Somers, NY": step over the alias.
        al = re.match(r"\s*,?\s*(?:a\s*/\s*k\s*/\s*a|k\s*/\s*a|aka)\s+", after, re.I)
        if al:
            sm = STREET_RE.match(after[al.end():])
            if sm:
                after = after[al.end() + sm.end():]
        am = _AFTER.match(after)
        if am:
            city = _case_city(am.group("city"))
            if re.match(r"(?:a\s*/\s*k\s*/\s*a|k\s*/\s*a|aka)\b", city, re.I):
                city = ""                      # "...a/k/a Unit 149-63 258th Street, Rosedale": an alias street, not a city
            cm = _CITY_ALIAS.match(city)
            if cm:
                city = _case_city(cm.group("c"))
                alias_city = _case_city(re.sub(r"^(?:Village|Town|City|Hamlet)\s+of\s+", "", cm.group("a"), flags=re.I))
            zip_ = am.group("zip") or am.group("zip2") or ""
            if re.fullmatch(r"(ny|n\.y\.|usa|county|city|state)", city, re.I)                     or re.search(r"\b(county|state)\s+of\b", city, re.I):
                city = ""
        if not zip_:
            zm = _ZIP_ANY.search(after[:60])
            zip_ = zm.group(1) if zm else ""
        bm = _BOROUGH.search(t[cue.end(): cue.end() + 260])
        if bm and (not city or re.search(r"\b(county|city)\s+of\b", after[:40], re.I)):
            city = bm.group(1).title()
        # Alias forms ("1702/1708 Clay Avenue a/k/a 300 East 174th Street") are
        # kept so a human can see the property has more than one address.
        rest = t[cue.end() + end: cue.end() + end + 160]
        more = [re.sub(r"\s+", " ", a.group("street")).strip(" ,.")
                for a in STREET_RE.finditer(rest)][:2]
        return {"street": street, "city": city, "zip": zip_, "aliases": more, "alias_city": alias_city}
    return {}


# ── dates ──────────────────────────────────────────────────────────────

_DATE_PATTERNS = (
    re.compile(r"(?P<d>\d{1,2})(?:st|nd|rd|th)?\s+day\s+of\s+(?P<m>" + MONTHS + r"),?\s+(?P<y>\d{4})", re.I),
    re.compile(r"(?P<m>" + MONTHS + r")\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y>\d{4})", re.I),
    re.compile(r"(?P<mn>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{2,4})"),
)


def _to_date(m):
    g = m.groupdict()
    try:
        y = int(g["y"])
        y += 2000 if y < 100 else 0
        mo = int(g["mn"]) if g.get("mn") else _MONTH_NUM[g["m"].lower()]
        return date(y, mo, int(g["d"]))
    except (KeyError, ValueError):
        return None


def first_date(segment: str) -> tuple:
    """(date, end offset) of the earliest date in ``segment``."""
    best = None
    for p in _DATE_PATTERNS:
        m = p.search(segment)
        if m and (best is None or m.start() < best[0].start()):
            d = _to_date(m)
            if d:
                best = (m, d)
    return (best[1], best[0].end()) if best else (None, 0)


_AUCTION_ANCHOR = re.compile(
    r"(will\s+sell|to\s+be\s+sold|sell\s+at\s+public|at\s+public\s+auction|public\s+auction|"
    r"will\s+be\s+sold|offered\s+for\s+sale)", re.I)
_COOP = re.compile(r"(cooperative\s+(?:apartment|corporation|housing)|shares\s+of\s+capital\s+stock|"
                   r"proprietary\s+lease)", re.I)
_TIME_RE = re.compile(r"\b(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?\s?m\.?|noon))", re.I)
_MOVED_RE = re.compile(
    r"(adjourn\w*|postpone\w*|re-?schedul\w*|continued|moved|reset)\s+(?:\w+\s+){0,6}?"
    r"(?:to|until|for|on)\s+", re.I)
_CANCEL_RE = re.compile(
    r"(sale\s+(?:is\s+|has\s+been\s+|was\s+)?(?:hereby\s+)?(?:cancel+ed|discontinued|vacated|withdrawn|stayed)|"
    r"(?:cancel+ed|discontinued|withdrawn)\s+sale|notice\s+of\s+cancel+ation)", re.I)


def extract_sale(text: str) -> dict:
    """Sale date/time, and whether the notice says the sale moved or died.

    The date is the first one AFTER the auction verb, because the judgment date
    ("entered on April 18, 2025") always comes first and is not the sale.
    """
    t = clean(text)
    out = {"sale_date": None, "sale_time": "", "moved_from": None, "cancelled": False,
           "flags": []}
    if _CANCEL_RE.search(t[:1200]):
        out["cancelled"] = True

    anchor = _AUCTION_ANCHOR.search(t)
    seg = t[anchor.start(): anchor.start() + 700] if anchor else t[:1500]
    d, end = first_date(seg)
    out["sale_date"] = d
    tm = _TIME_RE.search(seg[end: end + 80]) if d else None
    out["sale_time"] = re.sub(r"\s+", " ", tm.group(1)).upper().replace(".", "") if tm else ""

    mv = _MOVED_RE.search(t)
    if mv:
        nd, _ = first_date(t[mv.end(): mv.end() + 90])
        if nd:
            out["flags"].append("moved")
            if d and nd != d:
                out["moved_from"] = d
            out["sale_date"] = nd
    return out


# ── other identifiers ──────────────────────────────────────────────────

_INDEX = re.compile(
    r"(?:index|case|docket|civil\s+action)\s*(?:no\.?|number|#)?\s*[:.#]?\s*(?:no\.?\s*)?"
    r"(\d:\d{2}-cv-\d+(?:-[A-Z]+)*"                        # federal: 2:25-cv-05951-AMD-ARL
    r"|\d?\s?[A-Z]{2,5}-?\d{4}-?\s?\d{3,7}"                # upstate: EFCA2025-002815, EFC-2025-1294, 3 EF2025- 280591
    r"|[A-Z]{0,3}\s?\d[\dA-Za-z]*(?:\s*[-/]\s*[\dA-Za-z]+){0,3})", re.I)
_PARCEL = re.compile(
    r"(?:tax\s+(?:map\s+)?(?:parcel|id|account)|parcel\s+(?:id|no\.?|number)|"
    r"tax\s+map\s+(?:no\.?|number))\s*(?:no\.?|#|:)?\s*"
    r"(\d[\d.\-/ ]{3,28}\d)", re.I)
_SBL = re.compile(r"(?:section|sec\.?)\s*([\d.]+)[,;\s]+block\s*([\d.]+)[,;\s]+lot\s*([\d.]+)", re.I)
_BLOCK_LOT = re.compile(r"block\s*[:#]?\s*(\d+)[,;\s]+lot\s*[:#]?\s*(\d+)", re.I)
_PLAINTIFF = re.compile(
    r"([A-Z][A-Za-z0-9&.,' \-]{4,90}?),?\s*(?:pltf|plaintiff)", re.I)
_COUNTY_OF = re.compile(
    r"(?:supreme\s+court|county\s+court|state\s+of\s+new\s+york)[^.]{0,40}?"
    r"county\s+of\s+([A-Za-z][A-Za-z .]{2,30}?)(?=[\s,.]|$)", re.I)
_COUNTY_OF_ANY = re.compile(r"county\s+of\s+([A-Za-z][A-Za-z .]{2,24}?)(?=[\s,.]|$)", re.I)
_BRONX_STYLE = re.compile(r"supreme\s+court[.,]?\s+([A-Za-z]+)\s+county", re.I)


def index_number(text: str) -> str:
    m = _INDEX.search(clean(text))
    return re.sub(r"\s+", "", m.group(1)).strip("-./").upper() if m else ""


def tax_parcel(text: str) -> str:
    t = clean(text)
    m = _SBL.search(t)
    if m:
        return f"Section {m.group(1)} Block {m.group(2)} Lot {m.group(3)}"
    m = _PARCEL.search(t)
    if m:
        return re.sub(r"\s+", "", m.group(1)).strip(".-")
    m = _BLOCK_LOT.search(t)
    return f"Block {m.group(1)} Lot {m.group(2)}" if m else ""


def plaintiff(text: str) -> str:
    m = _PLAINTIFF.search(clean(text)[:700])
    return re.sub(r"\s+", " ", m.group(1)).strip(" ,.") if m else ""


def court_county(text: str) -> str:
    t = clean(text)
    for p in (_COUNTY_OF, _BRONX_STYLE, _COUNTY_OF_ANY):
        m = p.search(t[:900])
        if m:
            return m.group(1).strip(" .,")
    return ""


def extract(text: str) -> dict:
    """Everything the notice states about the sale, plus what is missing."""
    addr = extract_address(text)
    sale = extract_sale(text)
    missing = []
    if _COOP.search(clean(text)):
        sale["flags"].append("cooperative")
    if not addr.get("street"):
        missing.append("street")
    if not sale["sale_date"]:
        missing.append("sale_date")
    return {
        **addr, **sale,
        "index_no": index_number(text), "tax_parcel": tax_parcel(text),
        "plaintiff": plaintiff(text), "court_county": court_county(text),
        "missing": missing,
    }


_KEEP_UPPER = re.compile(r"^(?:[NSEW]{1,2}|NYS|NY|US|[IVX]+|\d.*)$")


def polish_street(street: str) -> str:
    """Display clean-up for shapes this source prints; never changes which house it is."""
    s = re.sub(r"\s+", " ", street or "").strip()
    s = re.sub(r"^(\d+)([NSEW])\s", lambda m: f"{m.group(1)} {m.group(2)} ", s)           # 763E 217th St
    s = re.sub(r"\b(?:Co|Cty|County)\.?\s+(?:Rt|Rte|Route)\.?\s*(?=\d)", "County Route ", s, flags=re.I)
    out = []
    for tok in s.split(" "):
        core = tok.strip(".,#")
        out.append(tok.title() if (len(core) > 1 and core.isupper() and not _KEEP_UPPER.match(core)) else tok)
    return " ".join(out)
