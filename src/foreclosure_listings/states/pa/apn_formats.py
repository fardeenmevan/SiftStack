"""Pennsylvania parcel-number shapes: what a county prints vs. what SiftMap stores.

**Philadelphia** prints the 9-digit OPA account number bare (``882923790``); SiftMap stores it with a
dash after the first two digits (``88-2923790``), and its APN search only finds that form (Fardeen,
2026-12-06). Other PA counties have no verified shape yet, so they return None and the caller falls
back to the generic variants. Add a county only from verified (county parcel, SiftMap parcel) pairs.
The engine is foreclosure_listings.apn_shape.
"""

from foreclosure_listings.apn_shape import county_key, format_apn

FORMATS = {
    "philadelphia": {"identity": False, "templates": {"9": "##-#######"}, "n": 1, "lower": False,
                     "example": ("882923790", "88-2923790")},
}


def to_siftmap(county: str, apn: str):
    return format_apn(FORMATS.get(county_key(county)), apn)


def variants(county: str, apn: str) -> list:
    hit = to_siftmap(county, apn)
    return [hit] if hit else []
