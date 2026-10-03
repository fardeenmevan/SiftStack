"""Alabama's 67 counties. Matching rules live in ``foreclosure_listings.counties``."""

from foreclosure_listings.counties import CountyIndex

COUNTIES = (
    "Autauga", "Baldwin", "Barbour", "Bibb", "Blount", "Bullock", "Butler",
    "Calhoun", "Chambers", "Cherokee", "Chilton", "Choctaw", "Clarke", "Clay",
    "Cleburne", "Coffee", "Colbert", "Conecuh", "Coosa", "Covington",
    "Crenshaw", "Cullman", "Dale", "Dallas", "DeKalb", "Elmore", "Escambia",
    "Etowah", "Fayette", "Franklin", "Geneva", "Greene", "Hale", "Henry",
    "Houston", "Jackson", "Jefferson", "Lamar", "Lauderdale", "Lawrence",
    "Lee", "Limestone", "Lowndes", "Macon", "Madison", "Marengo", "Marion",
    "Marshall", "Mobile", "Monroe", "Montgomery", "Morgan", "Perry",
    "Pickens", "Pike", "Randolph", "Russell", "St. Clair", "Shelby", "Sumter",
    "Talladega", "Tallapoosa", "Tuscaloosa", "Walker", "Washington", "Wilcox",
    "Winston",
)

assert len(COUNTIES) == 67, "Alabama has 67 counties"

INDEX = CountyIndex(COUNTIES)
canonical = INDEX.canonical
is_county = INDEX.is_county
