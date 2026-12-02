"""New York's 62 counties, plus the borough and place names notices use instead.

Column's own ``county`` field is unreliable ("Genesee, Orleans County, Wyoming
County, Livingston County", "Glendale", "Brookklyn"), so the county of a sale
is read from the notice's court caption first and this index is only used to
validate and spell it.
"""

from foreclosure_listings.counties import CountyIndex, county_key

COUNTIES = (
    "Albany", "Allegany", "Bronx", "Broome", "Cattaraugus", "Cayuga",
    "Chautauqua", "Chemung", "Chenango", "Clinton", "Columbia", "Cortland",
    "Delaware", "Dutchess", "Erie", "Essex", "Franklin", "Fulton", "Genesee",
    "Greene", "Hamilton", "Herkimer", "Jefferson", "Kings", "Lewis",
    "Livingston", "Madison", "Monroe", "Montgomery", "Nassau", "New York",
    "Niagara", "Oneida", "Onondaga", "Ontario", "Orange", "Orleans", "Oswego",
    "Otsego", "Putnam", "Queens", "Rensselaer", "Richmond", "Rockland",
    "St. Lawrence", "Saratoga", "Schenectady", "Schoharie", "Schuyler",
    "Seneca", "Steuben", "Suffolk", "Sullivan", "Tioga", "Tompkins", "Ulster",
    "Warren", "Washington", "Wayne", "Westchester", "Wyoming", "Yates",
)

assert len(COUNTIES) == 62, "New York has 62 counties"

INDEX = CountyIndex(COUNTIES)

# The five boroughs are counties under another name.
_ALIASES = {
    "brooklyn": "Kings", "manhattan": "New York", "staten island": "Richmond",
    "new york county": "New York", "city of new york": "",
}


def canonical(name: str) -> str:
    """Canonical county for a name, a borough, or "" when it is neither."""
    n = (name or "").strip()
    hit = INDEX.canonical(n)
    if hit:
        return hit
    return _ALIASES.get(n.lower(), "")


def is_county(name: str) -> bool:
    return bool(canonical(name))


def first_county_in(text: str) -> str:
    """First county named in a comma/and list such as Column's own field."""
    import re
    for part in re.split(r",|\band\b|/", text or ""):
        c = canonical(part)
        if c:
            return c
    return ""


__all__ = ["COUNTIES", "INDEX", "canonical", "is_county", "first_county_in", "county_key"]
