"""Pennsylvania counties on Civilview (Tyler "Sales Web"): Lehigh.

The reading logic is ``firms.civilview`` (a reusable version of what Illinois's Lake County
module does); Illinois's own module is untouched. Verified live 2026-12-06: 159 rows over
four sale dates in one GET, no cookie, no robots.txt (404).
"""

from foreclosure_listings.models import SourceSpec

STATE = "PA"

# Postal cities of Lehigh County (and the few Lehigh sheriff rows that use a neighbouring one). The
# list is matched against the END of the address, longest first, so a city made of suffix words
# ("CENTER VALLEY", "LAURYS STATION") is not cut at the suffix.
LEHIGH_CITIES = (
    "ALLENTOWN", "BETHLEHEM", "WHITEHALL", "EMMAUS", "CATASAUQUA", "MACUNGIE", "SLATINGTON",
    "COOPERSBURG", "COPLAY", "ALBURTIS", "BREINIGSVILLE", "OREFIELD",
    "SCHNECKSVILLE", "SLATEDALE", "GERMANSVILLE", "FOUNTAIN HILL", "CENTER VALLEY", "LAURYS STATION",
    "NEW TRIPOLI", "ZIONSVILLE", "TREXLERTOWN", "FOGELSVILLE", "NEFFS", "WALNUTPORT", "WESCOSVILLE",
    "LIMEPORT", "MERTZTOWN", "HELLERTOWN", "NORTHAMPTON", "KUTZTOWN", "ORWIGSBURG", "BANGOR",
)

CIVILVIEW = {
    "lehigh": dict(county="Lehigh", cities=LEHIGH_CITIES),
}

SPECS = [
    SourceSpec(
        key="lehigh_civilview", name="Lehigh County Sheriff (Civilview)", state=STATE,
        common_url="https://salesweb.civilview.com/Sales/SalesSearch?countyId=51",
        transport="http", trust=85, expected_min_rows=30, expected_max_rows=1500,
        notes="firms/civilview.py. 159 rows over 4 sale dates 2026-12-06, in one GET. Columns: Sheriff #, "
              "Sales Date, Plaintiff, Defendant, Address ('STREET CITY PA ZIP', no comma), Attorney, "
              "Parcel #, Court Case #. Upcoming sales only (a 32-page sample showed only Scheduled / "
              "Continued histories), so no status column and no detail requests.",
    ),
]
