"""Massachusetts' 14 counties. Matching rules live in ``foreclosure_listings.counties``."""

from foreclosure_listings.counties import CountyIndex

COUNTIES = (
    "Barnstable", "Berkshire", "Bristol", "Dukes", "Essex", "Franklin",
    "Hampden", "Hampshire", "Middlesex", "Nantucket", "Norfolk", "Plymouth",
    "Suffolk", "Worcester",
)

assert len(COUNTIES) == 14, "Massachusetts has 14 counties"

INDEX = CountyIndex(COUNTIES)
canonical = INDEX.canonical
is_county = INDEX.is_county
