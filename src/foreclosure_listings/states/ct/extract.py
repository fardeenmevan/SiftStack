"""Pure text extraction for one Connecticut sale notice.

Connecticut foreclosure notices are filed by the court-appointed committee's
office and are formulaic, but every office words them a little differently:

    LEGAL NOTICE FORECLOSURE AUCTION SALE Docket No.: CV-25-6078427-S
    Case Name: ... Property Address: 105 Driscoll Drive, Uncasville, CT
    Property Type: Residential Date of Sale: December 19, 2026 Committee ...

Cue variants seen (2026-12-06): "Property:", "Property Address:", "Property
Addresses:", "ADDRESS:", no cue at all (address sits between the case name and
"PROPERTY TYPE"), "in the City of Danbury, County of Fairfield, and State of
CONNECTICUT", villages (Niantic, Uncasville) in place of the town, "a/k/a"
alternates, and dates as "SATURDAY, DECEMBER 12, 2026", "December 05, 2026, at
12:00 noon", "Saturday. November, 21, 2026" and "12/12/26 NOON".

Nothing here touches the network or the disk. What it cannot read it leaves
empty, and the adapter filters the notice with that reason instead of guessing:
a wrong address gets skip traced.
"""

import re
from datetime import date

from foreclosure_listings.states.ct import towns

_MONTHS = ("january february march april may june july august september october "
           "november december").split()
_MONTH_NUM = {m: i + 1 for i, m in enumerate(_MONTHS)}
_MON_RE = "|".join(m[:3] for m in _MONTHS)

_DATE_NAMED = re.compile(
    rf"\b({_MON_RE})[a-z]*\.?,?\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})", re.I)
_DATE_NUM = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
_TIME = re.compile(r"(\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\.?|noon)", re.I)


def clean(text: str) -> str:
    t = (text or "").replace("\xa0", " ").replace("\ufffd", " ")
    t = re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", t)         # newspaper column hyphen breaks
    return re.sub(r"\s+", " ", t).strip()


# ── run dates ──────────────────────────────────────────────────────────


def parse_run_dates(s: str) -> list:
    out = []
    for m in _DATE_NAMED.finditer(s or ""):
        d = _mk(m.group(1), m.group(2), m.group(3))
        if d:
            out.append(d)
    return out


def _mk(mon, day, year):
    try:
        return date(int(year), _MONTH_NUM[mon.lower()[:3] and next(
            k for k in _MONTHS if k.startswith(mon.lower()[:3]))], int(day))
    except (ValueError, StopIteration):
        return None


def _mk_num(m, d, y):
    y = int(y)
    if y < 100:
        y += 2000
    try:
        return date(y, int(m), int(d))
    except ValueError:
        return None


# ── what kind of notice ────────────────────────────────────────────────

_FORECLOSURE = re.compile(r"foreclos", re.I)
_SALE_WORDS = re.compile(
    r"(date\s+of\s+sale|auction\s+sale|foreclosure\s+(?:auction\s+)?sale|public\s+auction|"
    r"time\s+of\s+sale|committee\s+(?:of|for)\s+sale|committee\s+name|sale\s+date)", re.I)
_SHERIFF = re.compile(r"sheriff", re.I)
_SHERIFF_SALE = re.compile(r"(sheriff'?s?'?\s+(?:sale|auction)|levy|execution|will\s+(?:sell|be\s+sold)|public\s+(?:sale|auction))", re.I)
_TAX = re.compile(r"(12-157|tax\s+(?:sale|lien\s+sale)|tax\s+collectors?\b|delinquent\s+tax)", re.I)
_TAX_SALE = re.compile(
    r"(public\s+auction|will\s+(?:sell|be\s+sold|conduct\s+an\s+auction)|auction\s+and\s+sale|tax\s+sale)", re.I)
# A tax-sale RESULT ("the Town auctioned 3 Anderson Road ... was sold to ...") sells nothing any more.
_TAX_RESULT = re.compile(r"(redemption\s+period\s+expires|was\s+sold\s+to\b|\bauctioned\s+\d)", re.I)
_LIEN = re.compile(r"(lien\s+sale|notice\s+of\s+sale\s+of\s+(?:personal|vehicle)|self[-\s]?storage|storage\s+unit|"
                   r"mechanic'?s?\s+lien\s+sale|abandoned\s+vehicle)", re.I)
_SUMMONS = re.compile(r"\bsummons\b|order\s+of\s+notice|lis\s+pendens|notice\s+to\s+(?:creditors|appear)", re.I)


def notice_kind(text: str) -> str:
    """foreclosure_sale | sheriff_sale | tax_sale | lien_sale | other."""
    t = clean(text)
    head = t[:400]
    if _FORECLOSURE.search(t) and _SALE_WORDS.search(t) and not (
            _SUMMONS.search(head) and not re.search(r"date\s+of\s+sale|auction", t, re.I)):
        return "foreclosure_sale"
    if _LIEN.search(t):
        return "lien_sale"
    if _SHERIFF.search(t) and _SHERIFF_SALE.search(t) and re.search(r"\bsale\b|auction|sell", t, re.I):
        return "sheriff_sale"
    if _TAX.search(t) and _TAX_SALE.search(t) and not _TAX_RESULT.search(t) and re.search(
            r"\b(12-157|real\s+(?:estate|property)|propert(?:y|ies)|premises|parcel)\b", t, re.I):
        return "tax_sale"
    return "other"


# ── docket ─────────────────────────────────────────────────────────────

_DOCKET = re.compile(r"\b([A-Z]{3})?[\s-]*CV[\s-]*(\d{2})[\s=-]*(\d{7})[\s-]*S?\b", re.I)


def docket_core(text: str) -> str:
    """"KNL-CV25-6076180-S", "KNL CV 25-6076180-S" and "CV-25-6076180-S" all read CV256076180."""
    m = _DOCKET.search(text or "")
    return f"CV{m.group(2)}{m.group(3)}" if m else ""


def docket_display(text: str) -> str:
    m = _DOCKET.search(text or "")
    if not m:
        return ""
    prefix = (m.group(1) or "").upper()
    return f"{prefix}-CV-{m.group(2)}-{m.group(3)}-S" if prefix else f"CV-{m.group(2)}-{m.group(3)}-S"


# ── address ────────────────────────────────────────────────────────────

_LABELS = (r"property\s+type|property\s+description|date\s*[,:]?\s*(?:of|location)|date\s+of\s+sale|"
           r"sale\s+date|committee|terms\s+of\s+sale|deposit|bid\s+deposit|inspection|"
           r"docket|case\s+name|time\s+of\s+sale|see\s+(?:pending\s+|public/?\s*)?foreclosure")
_ADDR_CUE = re.compile(
    r"(?:property\s+address(?:es)?|property\s+location|address|premises|property)\s*(?::|-)\s*", re.I)
_BLOCK_END = re.compile(rf"\b(?:{_LABELS})\b", re.I)
_STATE = re.compile(r"\b(CT|Conn\.?|Connecticut)\b\.?", re.I)
_AKA = re.compile(r",?\s*\ba/?k/?a\b[^,]*?(?=,|$)", re.I)
_UNIT = re.compile(r"^(?:unit|apt|apartment|suite|ste|#)\b", re.I)
_SUFFIXES = {"road", "rd", "street", "st", "avenue", "ave", "drive", "dr", "lane", "ln", "court", "ct",
             "circle", "cir", "highway", "hwy", "way", "place", "pl", "boulevard", "blvd", "terrace",
             "ter", "trail", "path", "extension", "ext", "turnpike", "tpke", "pike", "parkway", "pkwy",
             "square", "sq", "crossing", "xing", "hill", "row", "green", "ridge", "run", "loop", "walk",
             "lakes", "park", "heights", "mews", "plaza", "alley", "bypass"}


def _addr_block(t: str):
    """The raw address text, found by cue, else between the case name and PROPERTY TYPE."""
    best = None
    for m in _ADDR_CUE.finditer(t):
        tail = t[m.end():]
        if not re.match(r"\s*\d", tail):          # an address starts with a house number
            continue
        end = _BLOCK_END.search(tail)
        block = tail[: end.start()] if end else tail[:120]
        best = block.strip(" ,.;")
        break
    if best:
        return best
    # No cue: the address sits right before "PROPERTY TYPE".
    m = re.search(r"property\s+type", t, re.I)
    if m:
        head = t[: m.start()]
        found = list(re.finditer(
            r"(\d{1,5}[A-Za-z]?(?:-\d+)?\s+[A-Za-z0-9 .'&-]{3,70}?,?\s+[A-Za-z .'-]{3,30}?,?\s+"
            r"(?:CT|Conn\.?|Connecticut)\b[\s,.]*(?:\d{5})?)", head, re.I))
        if found:
            return found[-1].group(1).strip(" ,.;")
    return ""


def _town_tail(words):
    """Longest tail (3, 2, 1 words) of ``words`` that is a known town or village."""
    for n in (3, 2, 1):
        if len(words) >= n:
            cand = " ".join(words[-n:])
            town, how = towns.resolve(cand)
            if how != "unknown":
                return cand, len(words) - n
    return "", len(words)


def parse_address(block: str) -> dict:
    """``{street, town, zip, multi}`` from one address block; empty fields when unreadable."""
    out = {"street": "", "town": "", "zip": "", "multi": False}
    b = clean(block)
    if not b:
        return out
    b = _AKA.sub("", b)

    m_in = re.search(
        r"^(.*?)\s+in\s+the\s+(?:City|Town|Borough)\s+of\s+([A-Za-z .'-]+?)\s*(?:,|\band\b|$)", b, re.I)
    if m_in:
        out["street"] = m_in.group(1).strip(" ,.")
        out["town"] = m_in.group(2).strip(" ,.")
        z = re.search(r"\b(\d{5})\b", b[m_in.end():])
        out["zip"] = z.group(1) if z else ""
        return _finish(out)

    ms = _STATE.search(b)
    head, tail = (b[: ms.start()], b[ms.end():]) if ms else (b, "")
    z = re.match(r"[\s,.]*(\d{5})(?!\d)", tail)
    out["zip"] = z.group(1) if z else ""
    head = head.strip(" ,.;")
    parts = [p.strip(" .") for p in head.split(",") if p.strip(" .")]
    # "9 East Lake Road. New Fairfield" -- a period where a comma belongs
    if len(parts) == 1 and re.search(r"\.\s+[A-Z]", parts[0]):
        bits = re.split(r"(?<=[a-z])\.\s+(?=[A-Z])", parts[0])
        if len(bits) > 1:
            parts = [p.strip() for p in bits]

    town = ""
    if len(parts) >= 2 and not _UNIT.match(parts[-1]) and not re.match(r"\d", parts[-1]):
        town = parts[-1]
        street = ", ".join(parts[:-1])
        # "Uncasville, Montville": the last part is the town and the one before is a village
        street_words = street.split()
        if _town_tail(street_words)[0] and not any(w.lower() in _SUFFIXES for w in street_words[-1:]):
            tw, cut = _town_tail(street_words)
            street = " ".join(street_words[:cut]).strip(" ,")
    elif parts:
        words = " ".join(parts).split()
        tw, cut = _town_tail(words)
        if tw and cut >= 2:
            town, street = tw, " ".join(words[:cut])
        else:
            # last street suffix marks the end of the street
            idx = max((i for i, w in enumerate(words) if w.lower().strip(".,") in _SUFFIXES), default=-1)
            if 0 <= idx < len(words) - 1:
                street, town = " ".join(words[: idx + 1]), " ".join(words[idx + 1:])
            else:
                street, town = " ".join(words), ""
    else:
        return out
    out["street"], out["town"] = street.strip(" ,."), town.strip(" ,.")
    return _finish(out)


def _finish(out: dict) -> dict:
    s = out["street"]
    # two properties sold together: "758R Colonel Ledyard Hwy & 12 Iron St"
    mm = re.split(r"\s+(?:&|and)\s+(?=\d)", s)
    if len(mm) > 1:
        out["multi"] = True
        s = mm[0]
    s = re.sub(r"\s+", " ", s).strip(" ,.")
    if not re.match(r"^\d", s):
        out["street"] = ""
        return out
    out["street"] = s
    return out


# ── date of sale ───────────────────────────────────────────────────────

_SALE_CUE = re.compile(
    r"(?:date\s*,?\s*(?:location\s*,?\s*)?(?:and\s+time\s+)?of\s+sale|date\s+of\s+sale|sale\s+date|"
    r"date\s*/\s*time\s*:|auction\s+date)\s*:?\s*", re.I)
_MOVED = re.compile(r"(postponed|adjourned|rescheduled|continued)", re.I)
_CANCEL = re.compile(r"\b(cancel+ed|withdrawn|stayed)\b", re.I)


def _first_date(s: str):
    best = None
    for m in _DATE_NAMED.finditer(s):
        d = _mk(m.group(1), m.group(2), m.group(3))
        if d and (best is None or m.start() < best[0]):
            best = (m.start(), d, m.group(0))
    for m in _DATE_NUM.finditer(s):
        d = _mk_num(*m.groups())
        if d and (best is None or m.start() < best[0]):
            best = (m.start(), d, m.group(0))
    return best


def parse_sale(t: str, after: int = 0) -> dict:
    """``{sale_date, sale_date_raw, sale_time, cancelled}``."""
    out = {"sale_date": None, "sale_date_raw": "", "sale_time": "", "cancelled": False}
    out["cancelled"] = bool(_CANCEL.search(t)) and not _first_date(t[_CANCEL.search(t).end():][:80] or "")
    seg = ""
    mv = _MOVED.search(t)
    if mv:
        nd = _first_date(t[mv.end(): mv.end() + 120])
        if nd:
            seg = t[mv.end() + nd[0]: mv.end() + nd[0] + 90]
    if not seg:
        m = _SALE_CUE.search(t)
        if m:
            seg = t[m.end(): m.end() + 120]
    if not seg:
        # no cue: first date after the address, skipping inspection dates
        tail = t[after:]
        for m in list(_DATE_NAMED.finditer(tail)) + list(_DATE_NUM.finditer(tail)):
            pre = tail[max(0, m.start() - 30): m.start()].lower()
            if "inspection" in pre or "run date" in pre:
                continue
            seg = tail[m.start(): m.start() + 90]
            break
    fd = _first_date(seg) if seg else None
    if fd:
        out["sale_date"], out["sale_date_raw"] = fd[1], fd[2]
        tm = _TIME.search(seg[fd[0] + len(fd[2]): fd[0] + len(fd[2]) + 60])
        if tm:
            tm_txt = re.sub(r"\s+", " ", tm.group(1)).strip()
            out["sale_time"] = "12:00 noon" if tm_txt.lower() == "noon" else tm_txt
    return out


# ── whole notice ───────────────────────────────────────────────────────


def extract(text: str) -> dict:
    t = clean(text)
    block = _addr_block(t)
    addr = parse_address(block)
    after = t.find(block) + len(block) if block and block in t else 0
    sale = parse_sale(t, after)
    pt = re.search(r"property\s+type\s*:\s*(.{0,80}?)(?=\s+(?:date|committee|property|deposit|bid)\b|$)", t, re.I)
    ptype = pt.group(1).strip() if pt else ""
    land = bool(addr["street"] and re.match(r"^0\b", addr["street"])) or (
        bool(re.search(r"^\W*(?:vacant\s+)?land\b", ptype, re.I)))
    return {
        "docket": docket_display(t), "docket_core": docket_core(t),
        "street": addr["street"], "town": addr["town"], "zip": addr["zip"],
        "multi": addr["multi"], "address_block": block,
        "sale_date": sale["sale_date"], "sale_date_raw": sale["sale_date_raw"],
        "sale_time": sale["sale_time"], "cancelled": sale["cancelled"],
        "property_type": ptype, "land": land,
    }


def group_key(e: dict, n: dict) -> str:
    if e.get("kind") == "tax_sale":
        street = re.sub(r"[^a-z0-9]", "", (e.get("street") or "").lower())
        return f"tax|{(e.get('town') or '').lower()}|{street}" if street else f"tax|{e.get('tax_key', n['id'])}"
    if e.get("docket_core"):
        return f"docket|{e['docket_core']}"
    street = re.sub(r"[^a-z0-9]", "", (e.get("street") or "").lower())
    if street:
        return f"addr|{street}|{(e.get('town') or '').lower()}"
    return f"id|{n['id']}"


# ── municipal tax-sale notices ─────────────────────────────────────────
#
# "PROPERTY AUCTION The tax collector of the Town of Vernon has levied upon the following properties
#  ... at 10:00 a.m. on February 4, 2027 ... 20 River Street (Volume 1265 Page 188) owned by ..."
#
# Three layouts seen (2026-12-06): "<street> (Volume N Page N) owned by", "N. <street> owned by"
# (Madison), and "Property described as <street> <village> CT Tax Assessor map" (Montville). Lots
# described only by acreage, unit-of-condominium or route ("Route 163") name no street and are
# counted but never shipped.

_STREET_BODY = r"[A-Za-z0-9][A-Za-z0-9 .'&-]{1,45}?"
_TAX_PATTERNS = (
    re.compile(r"(?:^|[.;]\s+|\)\s*\.?\s+)(?:Mobile\s+home\s+at\s+)?(\d{1,5}[A-Z]?(?:-\d+)?\s+" + _STREET_BODY +
               r"(?:,\s*(?:Unit|Apt|Trailer|Lot)\s*[\w#-]+)?)\s*(?:a/?k/?a[^()]*?)?"
               r"(?:,\s*[A-Z][A-Za-z ]+?\s+CT)?\s*\(\s*Vol", re.I),
    re.compile(r"\b\d{1,2}\.\s*(\d{1,5}[A-Z]?(?:-\d+)?\s+" + _STREET_BODY +
               r"(?:,\s*(?:Unit|Apt)\s*[\w#-]+)?)\s+owned\s+by", re.I),
    re.compile(r"Property\s+described\s+as\s+(\d{1,5}[A-Z]?(?:-\d+)?\s+" + _STREET_BODY +
               r")(?:\s+[A-Z][a-z]+)?,?\s+(?:CT|Connecticut)\b", re.I),
)
_TAX_WHEN = re.compile(
    r"(\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\.?)\s*,?\s*(?:on\s+)?(?:\w+day,?\s+)?"
    rf"(({_MON_RE})[a-z]*\.?,?\s+\d{{1,2}}(?:st|nd|rd|th)?\s*,?\s*\d{{4}})", re.I)
_TAX_TOWN = re.compile(r"(?:\b(?:Town|City|Borough)\s+of\s+)+([A-Za-z]+(?:\s+[A-Za-z]+)?)", re.I)
_STREET_WORD = re.compile(r"\b(" + "|".join(sorted(_SUFFIXES)) + r")\b\.?", re.I)


def tax_properties(text: str) -> dict:
    """``{town, sale_date, sale_date_raw, sale_time, streets, unaddressed}`` for one tax-sale notice."""
    t = clean(text)
    town = ""
    m = _TAX_TOWN.search(t)
    if m:
        town = m.group(1).strip()
        # "Town of Wolcott and slated" -- cut a trailing lowercase-led word the regex may have taken
        town = re.split(r"\s+(?:has|have|and|will|in)\b", town)[0]
    streets = []
    for rx in _TAX_PATTERNS:
        for mm in rx.finditer(t):
            for s in re.split(r"\s+and\s+(?=\d)", re.sub(r"\s+", " ", mm.group(1))):
                s = re.sub(r"\s+in\s+(?:the\s+)?(?:Town\s+of\s+)?[A-Z][A-Za-z ]*$", "", s).strip(" ,.")
                if _STREET_WORD.search(s) and s.lower() not in (x.lower() for x in streets):
                    streets.append(s)
    out = {"town": town, "streets": streets, "sale_date": None, "sale_date_raw": "", "sale_time": ""}
    w = _TAX_WHEN.search(t)
    if w:
        fd = _first_date(w.group(2))
        if fd:
            out["sale_date"], out["sale_date_raw"] = fd[1], fd[2]
            out["sale_time"] = re.sub(r"\s+", " ", w.group(1)).strip()
    else:
        fd = _first_date(t[(re.search(r"auction", t, re.I) or re.search(r".", t)).start():])
        if fd:
            out["sale_date"], out["sale_date_raw"] = fd[1], fd[2]
    return out
