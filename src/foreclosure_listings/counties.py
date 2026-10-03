"""County matching that survives how sources spell county names.

Each state pack declares its county list and wraps it in a ``CountyIndex``.
The index is used two ways: as a value validator for a County column (a column
of county names that stops looking like county names means the table moved),
and to cross-check Smarty's ``county_name`` against what a source claimed. A
disagreement there usually means the address matched the wrong property, which
is one of the better silent-corruption detectors available and costs nothing.
"""

import re


def county_key(name: str) -> str:
    """Fold the spellings that differ only cosmetically.

    "St. Clair", "St Clair" and "Saint Clair" are one county; so are "DeKalb"
    and "De Kalb", and "McMinn" and "Mc Minn". A trailing "County" is stripped
    because half the sources include it and half do not.
    """
    t = (name or "").strip().lower()
    t = re.sub(r"\bcounty\b", " ", t)
    t = t.replace("saint ", "st ")
    t = re.sub(r"[^a-z]", "", t)
    return t


class CountyIndex:
    """One state's counties, matched by ``county_key``."""

    def __init__(self, names):
        self.names = tuple(names)
        self._index = {county_key(c): c for c in self.names}
        if len(self._index) != len(self.names):
            raise ValueError("two county names fold to the same key")

    def canonical(self, name: str) -> str:
        """The canonical spelling, or "" if it is not a county of this state."""
        return self._index.get(county_key(name), "")

    def is_county(self, name: str) -> bool:
        return bool(self.canonical(name))
