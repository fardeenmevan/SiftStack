"""Connecticut's 8 counties, used ONLY to validate a firm's County column.

Connecticut counties have no function, so a CT listing's ``county`` is its
town (see the pack docstring and ``towns.py``). A firm table such as Brock &
Scott's still carries a County column, so that column is validated against
this list; the value that ships is the town.
"""

from foreclosure_listings.counties import CountyIndex

COUNTIES = ("Fairfield", "Hartford", "Litchfield", "Middlesex",
            "New Haven", "New London", "Tolland", "Windham")

assert len(COUNTIES) == 8, "Connecticut has 8 (non-functioning) counties"

INDEX = CountyIndex(COUNTIES)
canonical = INDEX.canonical
is_county = INDEX.is_county
