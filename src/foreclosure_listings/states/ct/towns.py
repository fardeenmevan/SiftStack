"""Connecticut's 169 towns, plus the village names notices use instead.

Connecticut has no working counties, so for this state the "county" of a
listing is its town (see the pack docstring). Notices often name a village
("Niantic", "Uncasville", "Terryville") where the town is meant; the map below
turns the unambiguous ones into their town. A village that belongs to two
towns (Mystic, Georgetown) is NOT mapped: it is kept as published and reported,
because guessing the wrong town is worse than naming a village.
"""

from foreclosure_listings.counties import CountyIndex, county_key

TOWNS = (
    "Andover", "Ansonia", "Ashford", "Avon", "Barkhamsted", "Beacon Falls",
    "Berlin", "Bethany", "Bethel", "Bethlehem", "Bloomfield", "Bolton",
    "Bozrah", "Branford", "Bridgeport", "Bridgewater", "Bristol", "Brookfield",
    "Brooklyn", "Burlington", "Canaan", "Canterbury", "Canton", "Chaplin",
    "Cheshire", "Chester", "Clinton", "Colchester", "Colebrook", "Columbia",
    "Cornwall", "Coventry", "Cromwell", "Danbury", "Darien", "Deep River",
    "Derby", "Durham", "East Granby", "East Haddam", "East Hampton",
    "East Hartford", "East Haven", "East Lyme", "East Windsor", "Eastford",
    "Easton", "Ellington", "Enfield", "Essex", "Fairfield", "Farmington",
    "Franklin", "Glastonbury", "Goshen", "Granby", "Greenwich", "Griswold",
    "Groton", "Guilford", "Haddam", "Hamden", "Hampton", "Hartford",
    "Hartland", "Harwinton", "Hebron", "Kent", "Killingly", "Killingworth",
    "Lebanon", "Ledyard", "Lisbon", "Litchfield", "Lyme", "Madison",
    "Manchester", "Mansfield", "Marlborough", "Meriden", "Middlebury",
    "Middlefield", "Middletown", "Milford", "Monroe", "Montville", "Morris",
    "Naugatuck", "New Britain", "New Canaan", "New Fairfield", "New Hartford",
    "New Haven", "New London", "New Milford", "Newington", "Newtown",
    "Norfolk", "North Branford", "North Canaan", "North Haven",
    "North Stonington", "Norwalk", "Norwich", "Old Lyme", "Old Saybrook",
    "Orange", "Oxford", "Plainfield", "Plainville", "Plymouth", "Pomfret",
    "Portland", "Preston", "Prospect", "Putnam", "Redding", "Ridgefield",
    "Rocky Hill", "Roxbury", "Salem", "Salisbury", "Scotland", "Seymour",
    "Sharon", "Shelton", "Sherman", "Simsbury", "Somers", "South Windsor",
    "Southbury", "Southington", "Sprague", "Stafford", "Stamford", "Sterling",
    "Stonington", "Stratford", "Suffield", "Thomaston", "Thompson", "Tolland",
    "Torrington", "Trumbull", "Union", "Vernon", "Voluntown", "Wallingford",
    "Warren", "Washington", "Waterbury", "Waterford", "Watertown",
    "West Hartford", "West Haven", "Westbrook", "Weston", "Westport",
    "Wethersfield", "Willington", "Wilton", "Winchester", "Windham",
    "Windsor", "Windsor Locks", "Wolcott", "Woodbridge", "Woodbury",
    "Woodstock",
)

assert len(TOWNS) == 169, f"Connecticut has 169 towns, found {len(TOWNS)}"

INDEX = CountyIndex(TOWNS)

# Villages, boroughs and post-office names that belong to exactly one town.
VILLAGES = {
    "Uncasville": "Montville", "Oakdale": "Montville", "Niantic": "East Lyme",
    "Terryville": "Plymouth", "Unionville": "Farmington", "Amston": "Hebron",
    "Quaker Hill": "Waterford", "Gales Ferry": "Ledyard", "Noank": "Groton",
    "Pawcatuck": "Stonington", "Wauregan": "Plainfield", "Moosup": "Plainfield",
    "Central Village": "Plainfield", "Oneco": "Sterling", "Versailles": "Sprague",
    "Baltic": "Sprague", "Jewett City": "Griswold", "Hazardville": "Enfield",
    "Thompsonville": "Enfield", "Collinsville": "Canton", "Southport": "Fairfield",
    "Cos Cob": "Greenwich", "Riverside": "Greenwich", "Old Greenwich": "Greenwich",
    "Stony Creek": "Branford", "Pine Meadow": "New Hartford", "Rockfall": "Middlefield",
    "Higganum": "Haddam", "Moodus": "East Haddam", "Ivoryton": "Essex",
    "Centerbrook": "Essex", "Broad Brook": "East Windsor",
    "Warehouse Point": "East Windsor", "Quinebaug": "Thompson",
    "Dayville": "Killingly", "Danielson": "Killingly", "Taftville": "Norwich",
    "Yantic": "Norwich", "Sandy Hook": "Newtown", "Gaylordsville": "New Milford",
    "Northfield": "Litchfield", "Bantam": "Litchfield", "Forestville": "Bristol",
    "Tariffville": "Simsbury", "Weatogue": "Simsbury", "East Berlin": "Berlin",
    "Kensington": "Berlin", "Plantsville": "Southington", "Milldale": "Southington",
    "Yalesville": "Wallingford", "Oakville": "Watertown", "Woodmont": "Milford",
    "Devon": "Milford", "Lakeville": "Salisbury", "Falls Village": "Canaan",
    "Moosup ": "Plainfield", "Pequabuck": "Plymouth", "Wilsonville": "Thompson",
    "Nepaug": "New Hartford", "Hawleyville": "Newtown", "Cobalt": "East Hampton",
    "Lake Pocotopaug": "East Hampton", "Gilead": "Hebron", "Willimantic": "Windham",
    "South Glastonbury": "Glastonbury", "East Glastonbury": "Glastonbury",
    "Storrs": "Mansfield", "Storrs Mansfield": "Mansfield", "Mansfield Center": "Mansfield",
    "Rockville": "Vernon", "Poquonock": "Windsor", "Wilton Center": "Wilton",
    "Noroton": "Darien", "Noroton Heights": "Darien", "Glenville": "Greenwich",
    "Byram": "Greenwich", "Springdale": "Stamford", "Wallingford Center": "Wallingford",
    "Short Beach": "Branford", "Branford Center": "Branford", "Pomfret Center": "Pomfret",
    "Hanover": "Sprague", "Lake Waramaug": "Washington", "Marble Dale": "Washington",
    "Washington Depot": "Washington", "Bethlehem Village": "Bethlehem",
    "Georgetown": "",   # Redding / Wilton / Weston / Ridgefield: ambiguous, do not guess
    "Mystic": "",       # Stonington / Groton: ambiguous
}
_VILLAGES = {county_key(k): v for k, v in VILLAGES.items()}


def canonical(name: str) -> str:
    """The town for a town name or an unambiguous village, else ""."""
    n = (name or "").strip()
    hit = INDEX.canonical(n)
    if hit:
        return hit
    return _VILLAGES.get(county_key(n), "")


def is_village(name: str) -> bool:
    return county_key(name) in _VILLAGES


def title_case(name: str) -> str:
    """Title-case a place name ("OLD LYME" -> "Old Lyme") without breaking "McX" style."""
    return " ".join(w[:1].upper() + w[1:].lower() for w in (name or "").split())


def resolve(name: str):
    """``(town, how)``: ``how`` is "town", "village", or "unknown" (kept as published)."""
    n = title_case(" ".join((name or "").replace(",", " ").split()))
    if not n:
        return "", "unknown"
    if INDEX.canonical(n):
        return INDEX.canonical(n), "town"
    if county_key(n) in _VILLAGES:
        t = _VILLAGES[county_key(n)]
        return (t, "village") if t else (n, "unknown")
    return n, "unknown"


__all__ = ["TOWNS", "INDEX", "VILLAGES", "canonical", "is_village", "title_case", "resolve"]
