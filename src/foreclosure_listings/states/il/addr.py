"""Splitting "STREET CITY ZIP" lines that carry no comma between street and city.

Cook County Sheriff ("419 KENSINGTON DRIVE STREAMWOOD 60107") and Lake County's Civilview
listing ("3721 WILLOW CREST DRIVE ZION IL 60099") print the city straight after the street.
The city is found by matching the tail of the line against ``cities.CITIES`` (largest match
wins, so "WEST CHICAGO" beats "CHICAGO"). With no known city the last USPS suffix is used and
the row is flagged, because a street named "ST CHARLES RD" would otherwise be cut early.
"""

import re

from foreclosure_listings import normalize
from foreclosure_listings.states.il.cities import CITIES

_ZIP_RE = re.compile(r"[\s,]*(?:\b(?:IL|ILLINOIS)\b\.?[\s,]*)?(\d{5})(?:-\d{4})?\s*$", re.I)
_STATE_TAIL_RE = re.compile(r"[\s,]+(?:IL|ILLINOIS)\.?\s*$", re.I)
# normalize._SUFFIX keys are lowercase ("drive") and values uppercase ("DR"); compare upper-cased.
_SUFFIXES = frozenset(k.upper() for k in normalize._SUFFIX) | frozenset(normalize._SUFFIX.values())
_UNIT_RE = re.compile(r"\s((?:APT|UNIT|STE|SUITE|BLDG)\.?\s*#?\s*[A-Za-z0-9-]+|#\s*[A-Za-z0-9-]+)(?=\s)", re.I)
_DIRS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW"})


def split_street_city(text: str):
    """``(street, city, zip5, flag)``; ``flag`` is "" when the split is trustworthy."""
    t = normalize.clean_text(text)
    zipcode = ""
    m = _ZIP_RE.search(t)
    if m:
        zipcode = m.group(1)
        t = t[:m.start()].strip(" ,")
    t = _STATE_TAIL_RE.sub("", t).strip(" ,")
    if "," in t:
        # The source used commas after all: trust them.
        street, _, city = t.partition(",")
        return street.strip(), city.strip(" ,"), zipcode, ""
    # A unit written between street and city ("548 TIMBER RIDGE APT 207 CAROL STREAM") would
    # otherwise be read as part of the city. Lift it out and put it back after the street.
    unit = ""
    um = _UNIT_RE.search(t)
    if um:
        unit = um.group(1)
        t = (t[:um.start()] + t[um.end():]).strip()
    toks = t.split()
    for k in (3, 2, 1):
        if len(toks) > k + 1 and " ".join(toks[-k:]).upper().strip(".") in CITIES:
            return " ".join(toks[:-k] + ([unit] if unit else [])), " ".join(toks[-k:]), zipcode, ""
    # Fallback: the last suffix token (after the house number and one name token).
    for i in range(len(toks) - 2, 1, -1):
        if toks[i].upper().strip(".") in _SUFFIXES:
            j = i + 1
            if j < len(toks) and toks[j].upper().strip(".") in _DIRS:
                j += 1
            if j < len(toks):
                return (" ".join(toks[:j] + ([unit] if unit else [])), " ".join(toks[j:]), zipcode,
                        "city guessed from the street suffix")
    return t, "", zipcode, "no city could be separated from the street"
