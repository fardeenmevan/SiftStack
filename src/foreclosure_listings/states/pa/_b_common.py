"""Helpers shared by the Pennsylvania group-B county sheriff sources.

Kept in one module so each source file is only the part that is particular to its site:
PDF fragments with coordinates, the street/city split for addresses that carry no comma,
municipality -> postal-city cleanup, status classification, and the pinned-intermediate TLS
adapter for the two counties whose servers send an incomplete certificate chain.
"""

import hashlib
import io
import re
import ssl
from datetime import date

from foreclosure_listings import normalize
from foreclosure_listings.models import SourceFetchError

# ── PDF fragments ──────────────────────────────────────────────────────


def pdf_pages(data: bytes) -> list:
    """Per page, a list of ``(x0, y0, text)`` text lines sorted top to bottom, left to right."""
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextLine

    pages = []
    for page in extract_pages(io.BytesIO(data), laparams=LAParams(boxes_flow=None)):
        out = []

        def walk(o):
            if isinstance(o, LTTextLine):
                t = normalize.clean_text(o.get_text())
                if t:
                    out.append((round(o.x0), round(o.y0), t))
            elif hasattr(o, "__iter__"):
                for c in o:
                    walk(c)

        walk(page)
        out.sort(key=lambda f: (-f[1], f[0]))
        pages.append(out)
    return pages


# ── dates ──────────────────────────────────────────────────────────────

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_LONG_DATE_RE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\b")


def parse_long_date(text: str):
    """"February 19 2027", "FEB 5, 2027", "Wednesday, January 20, 2027" -> date or None."""
    for m in _LONG_DATE_RE.finditer(text or ""):
        mon = _MONTHS.get(m.group(1)[:3].lower())
        if mon:
            try:
                return date(int(m.group(3)), mon, int(m.group(2)))
            except ValueError:
                continue
    return None


# ── status ─────────────────────────────────────────────────────────────

_DEAD_RE = re.compile(r"\b(stay|stayed|cancel|cancelled|canceled|withdrawn|dismiss|settled|sold|"
                      r"back to bank|to plaintiff|third party)\b", re.I)


def is_dead_status(text: str) -> bool:
    """True for a status that means the sale will not run (stayed, cancelled, already sold ...)."""
    return bool(_DEAD_RE.search(text or ""))


# ── municipality / city ────────────────────────────────────────────────

_MUNI_TAIL_RE = re.compile(
    r"\s+(?:township|twp|borough|boro|city|town)\.?$", re.I)


def muni_city(muni: str) -> str:
    """"UPPER DARBY TWP." -> "Upper Darby"; "CITY OF COATESVILLE" -> "Coatesville".

    The municipality is the only locality some lists publish. It is often, but not always, the
    postal city, so rows built from it carry ``raw["city_source"] = "municipality"``.
    """
    t = normalize.clean_text(muni).strip(" ,.")
    t = re.sub(r"^(?:city|borough|town|township)\s+of\s+", "", t, flags=re.I)
    t = _MUNI_TAIL_RE.sub("", t).strip(" ,.")
    return t.title()


# ── street / city split ────────────────────────────────────────────────

_ZIP_RE = re.compile(r"[\s,]*(?:\b(?:PA|PENNSYLVANIA)\b\.?[\s,]*)?(\d{5})(?:-\d{4})?\s*$", re.I)
_STATE_TAIL_RE = re.compile(r"[\s,]+(?:PA|PENNSYLVANIA)\.?\s*$", re.I)
_SUFFIXES = frozenset(k.upper() for k in normalize._SUFFIX) | frozenset(normalize._SUFFIX.values())
_DIRS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW"})
# The keyword must END at a word edge ("STE" inside "STEEPLEWOOD" is not a suite): it is followed by a
# dot, whitespace, "#" or a digit.
_UNIT_RE = re.compile(r"\s((?:APT|UNIT|STE|SUITE|BLDG)(?:\.\s*|\s+|(?=[#\d]))#?\s*[A-Za-z0-9-]+|#\s*[A-Za-z0-9-]+)(?=\s)", re.I)
_AKA_RE = re.compile(r"\bA\.?\s?K\.?\s?A\.?\b", re.I)

# Postal cities seen on the group-B lists. Only an aid: the suffix rule is the fallback and the
# row is flagged when it had to be used.
CITIES = frozenset(c.upper() for c in (
    "Kennett Square", "Malvern", "Coatesville", "Honey Brook", "West Chester", "Downingtown",
    "Exton", "Phoenixville", "Oxford", "Berwyn", "Paoli", "Chester Springs", "Spring City",
    "Elverson", "Parkesburg", "Atglen", "Avondale", "West Grove", "Devon", "Wayne", "Glen Mills",
    "Kimberton", "Pottstown", "Landenberg", "Cochranville", "Modena", "Thorndale", "Unionville",
    "Chadds Ford", "Lincoln University", "Downingtown", "Lionville", "Glenmoore", "Wagontown",
    "Danville", "Catawissa", "Washingtonville", "Mooresburg", "Turbotville", "Exchange",
    "Millville", "Bloomsburg", "Tunkhannock", "Dalton", "Noxen", "Mehoopany", "Falls", "Dallas",
    "Factoryville", "Laceyville", "Meshoppen", "Nicholson", "Lake Winola", "Lewistown",
    "McClure", "McVeytown", "Belleville", "Reedsville", "Burnham", "Yeagertown", "Milroy",
    "Allenwood", "Mifflintown",
))


def _street_end(text):
    """True when ``text`` still has a street suffix token followed by something (a city)."""
    toks = [x.upper().strip(".,") for x in text.split()]
    return any(t in _SUFFIXES for t in toks[2:-1])


def split_street_city(text: str, hints=()):
    """``(street, city, zip5, flag)`` for "123 MAIN ST CITY, PA 19000" with no comma before the city.

    ``hints`` are strings (a municipality column) tried first against the tail. ``flag`` is "" when
    the split is trustworthy. A trailing "A.K.A ..." alias is cut from the street.
    """
    t = normalize.clean_text(text)
    zipcode = ""
    for _ in range(2):          # "CITY, PA 19355" and the odd "CITY 19355, PA"
        m = _ZIP_RE.search(t)
        if m and not zipcode:
            zipcode = m.group(1)
            t = t[:m.start()].strip(" ,")
        t = _STATE_TAIL_RE.sub("", t).strip(" ,")
    if "," in t:
        street, _, city = t.rpartition(",")
        street = _AKA_RE.split(street)[0].strip(" ,")
        return street, city.strip(" ,"), zipcode, ""
    unit = ""
    um = _UNIT_RE.search(t)
    if um:
        unit = um.group(1)
        t = (t[:um.start()] + t[um.end():]).strip()
    toks = t.split()
    low = [x.upper().strip(".,") for x in toks]

    def build(k, flag=""):
        street_toks = toks[:-k]
        street = " ".join(street_toks)
        street = _AKA_RE.split(street)[0].strip(" ,")
        if unit:
            street = f"{street} {unit}"
        city = _AKA_RE.split(" ".join(toks[-k:]))[0]
        city = re.sub(r"[0-9]{5}", "", city).strip(" ,")
        return street, city, zipcode, flag

    # "POTTSTOWN AKA TOWNSHIP OF NORTH COVENTRY": the alias is not the postal city.
    mk = _AKA_RE.search(t)
    if mk and mk.start() > 0:
        t = t[:mk.start()].strip(" ,") if _street_end(t[:mk.start()]) else t
        toks = t.split()
        low = [x.upper().strip(".,") for x in toks]
    for h in hints:
        hw = normalize.clean_text(h).upper().strip(" .,").split()
        k = len(hw)
        if k and len(toks) > k + 1 and [x for x in low[-k:]] == [w.strip(".,") for w in hw]:
            return build(k)
    for k in (3, 2, 1):
        if len(toks) > k + 1 and " ".join(low[-k:]) in CITIES:
            return build(k)
    for i in range(len(toks) - 2, 1, -1):
        if low[i] in _SUFFIXES:
            j = i + 1
            if j < len(toks) and low[j] in _DIRS:
                j += 1
            if j < len(toks):
                return build(len(toks) - j, "city guessed from the street suffix")
    return t, "", zipcode, "no city could be separated from the street"


# ── TLS: incomplete certificate chain, pinned intermediate ─────────────


def mount_pinned_intermediate(session, host_prefix: str, aia_url: str, sha256_hex: str) -> None:
    """Make ``session`` trust ``host_prefix`` by supplying the intermediate its server omits.

    The two servers (Mifflin, Northampton) send only their leaf certificate, so OpenSSL, which does
    not follow the leaf's Authority Information Access link the way Windows and browsers do, cannot
    build the chain to a root it trusts. This downloads the issuing intermediate from the CA's own
    repository (the URL inside the leaf certificate), refuses it unless its SHA-256 equals the pinned
    value, and adds it as an extra trusted CA for this host ONLY. Verification stays on: the leaf must
    still be signed by that intermediate, which must still chain to a root already in the trust store.
    """
    from requests.adapters import HTTPAdapter

    try:
        resp = session.get(aia_url, timeout=30)
        resp.raise_for_status()
    except Exception as exc:
        raise SourceFetchError(f"could not download the issuing certificate {aia_url}: {exc}") from exc
    body = resp.content
    pem = body.decode("ascii", "ignore") if body.lstrip().startswith(b"-----BEGIN") else \
        ssl.DER_cert_to_PEM_cert(body)
    der = ssl.PEM_cert_to_DER_cert(pem)
    got = hashlib.sha256(der).hexdigest()
    if got != sha256_hex:
        raise SourceFetchError(
            f"the issuing certificate at {aia_url} has SHA-256 {got}, not the pinned {sha256_hex}: "
            "the CA or the host's chain changed, so review it before re-pinning")

    def _ctx():
        c = ssl.create_default_context()
        c.load_verify_locations(cadata=pem)
        return c

    class _Adapter(HTTPAdapter):
        def init_poolmanager(self, *a, **k):
            k["ssl_context"] = _ctx()
            return super().init_poolmanager(*a, **k)

        def proxy_manager_for(self, proxy, **k):
            k["ssl_context"] = _ctx()
            return super().proxy_manager_for(proxy, **k)

    session.mount(host_prefix, _Adapter())
