"""Florida parcel-number shapes: what the county's auction page prints vs. what SiftMap stores.

Example (Broward, 6175 NW 57th St, Tamarac): the clerk's list says 494111-AF-0240; SiftMap
stores 49-41-11-af-0240, and its APN search is case-sensitive, so only that exact form finds it.
The engine is foreclosure_listings.apn_shape.

FORMATS was built from verified (auction parcel, SiftMap parcel) pairs (apn_pairs.json,
about 2,100 live pairs from the 2026-12-02 run plus closed sales for quiet counties). A county is
listed only with at least 3 verified pairs whose characters match SiftMap's exactly. Every one
did; 25 print the parcel exactly as SiftMap stores it (identity) and 20 need a rewrite.

**Not mapped (no verified pair, so nothing is guessed):** Brevard, Calhoun, Hernando, Suwannee,
and every county we have no source for. A county or a parcel length with no entry returns None and the caller falls back to the
generic variants.
"""

from foreclosure_listings.apn_shape import county_key, format_apn

# county key -> {"identity": bool, "templates": {alnum_length: template}, "n": pairs, "lower": bool}
FORMATS = {
    "alachua": {"identity": True, "templates": {}, "n": 36, "lower": False, "example": ('01408-091-000', '01408-091-000')},
    "baker": {"identity": False, "templates": {'18': '##-##-##-####-####-####'}, "n": 5, "lower": True, "example": ('041S21000000000025', '04-1s-21-0000-0000-0025')},
    "bay": {"identity": True, "templates": {}, "n": 15, "lower": False, "example": ('02501-009-000', '02501-009-000')},
    "broward": {"identity": False, "templates": {'12': '##-##-##-##-####'}, "n": 80, "lower": True, "example": ('474233100360', '47-42-33-10-0360')},
    "charlotte": {"identity": True, "templates": {}, "n": 87, "lower": False, "example": ('402102226011', '402102226011')},
    "citrus": {"identity": False, "templates": {'21': '###-###-##-####-#####-####'}, "n": 15, "lower": True, "example": ('17E18S090010 00040 0260', '17e-18s-09-0010-00040-0260')},
    "clay": {"identity": False, "templates": {'17': '##-##-##-######-###-##'}, "n": 10, "lower": False, "example": ('200823-002538-000-00', '20-08-23-002538-000-00')},
    "collier": {"identity": True, "templates": {}, "n": 35, "lower": False, "example": ('18211160006', '18211160006')},
    "duval": {"identity": True, "templates": {}, "n": 292, "lower": False, "example": ('000204-0000', '000204-0000')},
    "escambia": {"identity": False, "templates": {'16': '##-##-##-####-###-###'}, "n": 236, "lower": True, "example": ('000S008006237001', '00-0s-00-8006-237-001')},
    "flagler": {"identity": True, "templates": {}, "n": 10, "lower": True, "example": ('07-11-31-7023-00220-0380', '07-11-31-7023-00220-0380')},
    "gilchrist": {"identity": False, "templates": {'18': '##-##-##-####-####-####'}, "n": 4, "lower": False, "example": ('040916-00000002-0190', '04-09-16-0000-0002-0190')},
    "gulf": {"identity": True, "templates": {}, "n": 3, "lower": True, "example": ('01834-000R', '01834-000r')},
    "hendry": {"identity": False, "templates": {'18': '#-##-##-##-###-####-####'}, "n": 8, "lower": True, "example": ('1 29 43 17 040 0000-006.0', '1-29-43-17-040-0000-0060')},
    "highlands": {"identity": True, "templates": {}, "n": 139, "lower": False, "example": ('A-22-33-28-010-0430-0020', 'A-22-33-28-010-0430-0020')},
    "hillsborough": {"identity": False, "templates": {'10': '######-####'}, "n": 30, "lower": False, "example": ('0037250000', '003725-0000')},
    "indian_river": {"identity": False, "templates": {'21': '##-##-##-#####-####-#####.#'}, "n": 4, "lower": False, "example": ('31382400001247000017.0', '31-38-24-00001-2470-00017.0')},
    "jackson": {"identity": True, "templates": {}, "n": 12, "lower": True, "example": ('02-6N-13-0130-00B0-0005', '02-6n-13-0130-00b0-0005')},
    "lake": {"identity": False, "templates": {'18': '##-##-##-####-###-#####'}, "n": 18, "lower": True, "example": ('02-22-24-000200000500', '02-22-24-0002-000-00500')},
    "lee": {"identity": True, "templates": {}, "n": 123, "lower": True, "example": ('01-43-25-00-00003.0060', '01-43-25-00-00003.0060')},
    "leon": {"identity": False, "templates": {'13': '##-##-##-###-###.#'}, "n": 3, "lower": False, "example": ('2116080000280', '21-16-08-000-028.0')},
    "manatee": {"identity": False, "templates": {'10': '#####-####-#', '9': '####-####-#'}, "n": 49, "lower": False, "example": ('1293600001', '12936-0000-1')},
    "marion": {"identity": True, "templates": {}, "n": 14, "lower": False, "example": ('0051-113-021', '0051-113-021')},
    "martin": {"identity": True, "templates": {}, "n": 23, "lower": False, "example": ('08-38-41-010-002-00200-9', '08-38-41-010-002-00200-9')},
    "miami_dade": {"identity": True, "templates": {}, "n": 41, "lower": False, "example": ('01-3122-052-2400', '01-3122-052-2400')},
    "monroe": {"identity": True, "templates": {}, "n": 10, "lower": False, "example": ('00089430-000000', '00089430-000000')},
    "nassau": {"identity": True, "templates": {}, "n": 3, "lower": True, "example": ('00-00-31-1600-0162-0010', '00-00-31-1600-0162-0010')},
    "okaloosa": {"identity": True, "templates": {}, "n": 3, "lower": True, "example": ('09-2N-25-0000-0008-0110', '09-2n-25-0000-0008-0110')},
    "okeechobee": {"identity": True, "templates": {}, "n": 3, "lower": True, "example": ('1-19-37-34-0010-00018-0000', '1-19-37-34-0010-00018-0000')},
    "orange": {"identity": False, "templates": {'15': '##-##-##-####-##-###'}, "n": 8, "lower": False, "example": ('122328818701502', '12-23-28-8187-01-502')},
    "osceola": {"identity": False, "templates": {'18': '##-##-##-####-####-####'}, "n": 4, "lower": False, "example": ('262630061300010120', '26-26-30-0613-0001-0120')},
    "palm_beach": {"identity": False, "templates": {'17': '##-##-##-##-##-###-####'}, "n": 313, "lower": False, "example": ('00404215000007330', '00-40-42-15-00-000-7330')},
    "pasco": {"identity": True, "templates": {}, "n": 38, "lower": True, "example": ('03-25-16-0260-00000-1590', '03-25-16-0260-00000-1590')},
    "pinellas": {"identity": False, "templates": {'18': '##-##-##-#####-###-####'}, "n": 32, "lower": False, "example": ('162816498500121205', '16-28-16-49850-012-1205')},
    "polk": {"identity": False, "templates": {'18': '##-##-##-######-######'}, "n": 111, "lower": False, "example": ('23-28-01-0180-0004-0171', '23-28-01-018000-040171')},
    "putnam": {"identity": True, "templates": {}, "n": 43, "lower": False, "example": ('01-11-26-8241-0190-0330', '01-11-26-8241-0190-0330')},
    "santa_rosa": {"identity": True, "templates": {}, "n": 5, "lower": True, "example": ('02-1N-28-0000-11500-0000', '02-1n-28-0000-11500-0000')},
    "sarasota": {"identity": False, "templates": {'10': '####-##-####'}, "n": 17, "lower": False, "example": ('0048070060', '0048-07-0060')},
    "seminole": {"identity": True, "templates": {}, "n": 41, "lower": True, "example": ('01-20-30-504-2800-0060', '01-20-30-504-2800-0060')},
    "st_johns": {"identity": False, "templates": {'10': '######-####'}, "n": 24, "lower": False, "example": ('0007181380', '000718-1380')},
    "st_lucie": {"identity": True, "templates": {}, "n": 27, "lower": False, "example": ('1301-612-0110-000-0', '1301-612-0110-000-0')},
    "sumter": {"identity": True, "templates": {}, "n": 3, "lower": False, "example": ('J23-075', 'J23-075')},
    "volusia": {"identity": False, "templates": {'12': '####-##-##-####'}, "n": 57, "lower": True, "example": ('323104001590', '3231-04-00-1590')},
    "walton": {"identity": True, "templates": {}, "n": 10, "lower": True, "example": ('01-3N-20-28020-000-0490', '01-3n-20-28020-000-0490')},
    "washington": {"identity": True, "templates": {}, "n": 109, "lower": False, "example": ('00000000-00-1539-0000', '00000000-00-1539-0000')},
}


def to_siftmap(county: str, apn: str):
    """The parcel in the shape SiftMap stores for county, or None when it is not known."""
    return format_apn(FORMATS.get(county_key(county)), apn)


def variants(county: str, apn: str) -> list:
    """Search strings to try for this parcel, the verified SiftMap shape first."""
    hit = to_siftmap(county, apn)
    return [hit] if hit else []
