"""Illinois' 102 counties. Matching rules live in ``foreclosure_listings.counties``."""

from foreclosure_listings.counties import CountyIndex

COUNTIES = (
    "Adams", "Alexander", "Bond", "Boone", "Brown", "Bureau", "Calhoun", "Carroll", "Cass",
    "Champaign", "Christian", "Clark", "Clay", "Clinton", "Coles", "Cook", "Crawford",
    "Cumberland", "De Witt", "DeKalb", "Douglas", "DuPage", "Edgar", "Edwards", "Effingham",
    "Fayette", "Ford", "Franklin", "Fulton", "Gallatin", "Greene", "Grundy", "Hamilton",
    "Hancock", "Hardin", "Henderson", "Henry", "Iroquois", "Jackson", "Jasper", "Jefferson",
    "Jersey", "Jo Daviess", "Johnson", "Kane", "Kankakee", "Kendall", "Knox", "Lake", "LaSalle",
    "Lawrence", "Lee", "Livingston", "Logan", "Macon", "Macoupin", "Madison", "Marion",
    "Marshall", "Mason", "Massac", "McDonough", "McHenry", "McLean", "Menard", "Mercer",
    "Monroe", "Montgomery", "Morgan", "Moultrie", "Ogle", "Peoria", "Perry", "Piatt", "Pike",
    "Pope", "Pulaski", "Putnam", "Randolph", "Richland", "Rock Island", "Saline", "Sangamon",
    "Schuyler", "Scott", "Shelby", "St. Clair", "Stark", "Stephenson", "Tazewell", "Union",
    "Vermilion", "Wabash", "Warren", "Washington", "Wayne", "White", "Whiteside", "Will",
    "Williamson", "Winnebago", "Woodford",
)

assert len(COUNTIES) == 102, "Illinois has 102 counties"

INDEX = CountyIndex(COUNTIES)
canonical = INDEX.canonical
is_county = INDEX.is_county
