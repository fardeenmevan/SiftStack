"""Rewrite a county's parcel number into the shape SiftMap stores it in.

SiftMap's APN search only finds a parcel in the shape it STORES, which is per county, and it is
CASE-SENSITIVE: letters are stored lowercase (``49-41-11-af-0240`` is found, ``49-41-11-AF-0240``
is not). A state pack holds a ``FORMATS`` table built from verified (auction parcel, SiftMap
parcel) pairs; this is the engine that applies one entry.

An entry is ``{"templates": {alnum_length: template}, "lower": bool, "identity": bool}``:

* ``templates``: ``#`` stands for one letter or digit, everything else is a literal separator.
  Keyed by how many letters+digits the parcel has, so a county that mixes two lengths keeps both.
* ``identity``: the county already prints the parcel exactly as SiftMap stores it (Miami-Dade,
  Marion), so only case needs care.
* ``lower``: every SiftMap sample with a letter had only lowercase letters.

Nothing here guesses. A parcel whose length has no template, or a county with no entry, returns
None and the caller falls back to the generic variants.
"""

import re


def alnum(apn: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (apn or "").upper())


def fill(template: str, chars: str) -> str:
    it = iter(chars)
    return "".join(next(it) if c == "#" else c for c in template)


def county_key(county: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (county or "").lower()).strip("_")


def format_apn(fmt: dict, apn: str):
    """``apn`` in the shape ``fmt`` describes, or None when it cannot be done safely."""
    chars = alnum(apn)
    if not fmt or not chars or not re.search(r"\d", chars):
        return None
    if fmt.get("identity"):
        out = (apn or "").strip()
        return out.lower() if fmt.get("lower") else out
    templates = {int(k): v for k, v in (fmt.get("templates") or {}).items()}
    out = None
    if len(chars) in templates:
        out = fill(templates[len(chars)], chars)
    else:
        # SiftMap keeps a leading zero the auction drops (or the reverse).
        for length in sorted(templates):
            if length > len(chars) and chars.lstrip("0") == chars.zfill(length).lstrip("0"):
                out = fill(templates[length], chars.zfill(length))
                break
        stripped = chars.lstrip("0")
        if out is None and stripped and len(stripped) in templates and len(stripped) < len(chars):
            out = fill(templates[len(stripped)], stripped)
    if out is None:
        return None
    return out.lower() if fmt.get("lower") else out
