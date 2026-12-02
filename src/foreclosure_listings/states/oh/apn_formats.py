"""Per-county parcel-number shapes: what the sheriff's auction page prints vs. what SiftMap stores.

Example (Summit, 1397 Carey Ave, Akron 44314): the auction page says ``6823603``; SiftMap stores
``68-23603``. SiftMap's APN search only finds a parcel in the shape it STORES, and that shape is
per county, so ``to_siftmap`` rewrites an auction parcel into it.

``FORMATS`` is GENERATED from live (auction parcel, SiftMap parcel) pairs by
``tools/build_oh_apn_formats.py`` -- each entry was verified against real properties whose SiftMap
record had the same characters and the same county. A template is ``#`` for each letter or digit
with the separators written out literally, keyed by how many letters+digits the parcel has.
A county missing from the table, or a parcel whose length has no template, is returned unchanged
(``to_siftmap`` returns ``None`` so the caller can fall back to the generic variants).
"""

import re

# county key -> {"templates": {alnum_length: template}, "n": verified pairs, "example": (auction, siftmap)}
FORMATS = {
    "adams": {"templates": {'13': '###-##-##-###.###'}, "n": 10, "lower": False, "example": ('0160000092000', '016-00-00-092.000')},
    "allen": {"templates": {'14': '##-####-##-###.###'}, "n": 13, "lower": False, "example": ('25-1910-19-006.000', '25-1910-19-006.000')},
    "ashland": {"templates": {'13': '###-###-#-####-##'}, "n": 10, "lower": False, "example": ('A01-012-0-0010-01', 'A01-012-0-0010-01')},
    "ashtabula": {"templates": {'12': '##-###-##-###-##'}, "n": 7, "lower": False, "example": ('030200000500', '03-020-00-005-00')},
    "athens": {"templates": {'13': '###-########-##'}, "n": 3, "lower": False, "example": ('M040090012700', 'M04-00900127-00')},
    "auglaize": {"templates": {'11': '###-###-###-##'}, "n": 9, "lower": False, "example": ('B0503100701', 'B05-031-007-01')},
    "belmont": {"templates": {'10': '##-#####-###'}, "n": 10, "lower": False, "example": ('17-01578.000', '17-01578-000')},
    "brown": {"templates": {'12': '##-######-##-##'}, "n": 8, "lower": False, "example": ('29-054880.0000', '29-054880-00-00')},
    "butler": {"templates": {'14': '#####-###-###-###'}, "n": 7, "lower": False, "example": ('D2020 147 000 061', 'D2020-147-000-061')},
    "carroll": {"templates": {'12': '##-#######.###'}, "n": 4, "lower": False, "example": ('10-0001296.000', '10-0001296.000')},
    "champaign": {"templates": {'16': '###-##-##-##-##-###-##'}, "n": 10, "lower": False, "example": ('B04-02-12-08-00-024-00', 'B04-02-12-08-00-024-00')},
    "clark": {"templates": {'16': '###-##-#####-###-###'}, "n": 13, "lower": False, "example": ('0300500035310002', '030-05-00035-310-002')},
    "clermont": {"templates": {'10': '##-##-###-###'}, "n": 8, "lower": True, "example": ('032023D186.', '03-20-23d-186')},
    "clinton": {"templates": {'15': '###-##-##-##-####-##'}, "n": 7, "lower": False, "example": ('160030305000000', '160-03-03-05-0000-00')},
    "columbiana": {"templates": {'10': '##-#####-###'}, "n": 9, "lower": False, "example": ('06-00113.000', '06-00113-000')},
    "coshocton": {"templates": {'13': '#############'}, "n": 5, "lower": False, "example": ('013-00000152-00', '0130000015200')},
    "crawford": {"templates": {'12': '##-#######.###'}, "n": 7, "lower": False, "example": ('07-0001166.000', '07-0001166.000')},
    "cuyahoga": {"templates": {'8': '###-##-###'}, "n": 5, "lower": False, "example": ('10821032', '108-21-032')},
    "darke": {"templates": {'18': '###-#-###-##-##-##-#####'}, "n": 10, "lower": False, "example": ('A05440930030111701', 'A05-4-409-30-03-01-11701')},
    "defiance": {"templates": {'13': '#############'}, "n": 10, "lower": False, "example": ('B011039003700', 'B011039003700')},
    "delaware": {"templates": {'14': '###-###-##-###-###'}, "n": 9, "lower": False, "example": ('318-311-17-051-000', '318-311-17-051-000')},
    "erie": {"templates": {'10': '##-#####-###'}, "n": 12, "lower": False, "example": ('12-00415.000', '12-00415-000')},
    "fairfield": {"templates": {'10': '##-#####-###'}, "n": 8, "lower": False, "example": ('024-01786.00', '02-40178-600')},
    "fayette": {"templates": {'14': '###-###-#-##-###-##'}, "n": 10, "lower": False, "example": ('060-009-0-03-276-00', '060-009-0-03-276-00')},
    "franklin": {"templates": {'9': '###-######'}, "n": 6, "lower": False, "example": ('010012621', '010-012621')},
    "fulton": {"templates": {'13': '##-######-##.###'}, "n": 9, "lower": False, "example": ('08-018284-00.000', '08-018284-00.000')},
    "gallia": {"templates": {'11': '###########'}, "n": 9, "lower": False, "example": ('00100301300', '00100301300')},
    "geauga": {"templates": {'8': '##-######'}, "n": 10, "lower": False, "example": ('02-044000', '02-044000')},
    "greene": {"templates": {'18': '###-####-####.#-####.##'}, "n": 8, "lower": False, "example": ('A02000100100009700', 'A02-0001-0010.0-0097.00')},
    "guernsey": {"templates": {'12': '##-#######.###'}, "n": 6, "lower": False, "example": ('010000591000', '01-0000591.000')},
    "hancock": {"templates": {'12': '############'}, "n": 9, "lower": False, "example": ('480000124721', '480000124721')},
    "hardin": {"templates": {'12': '##-######.####'}, "n": 8, "lower": False, "example": ('041200360000', '04-120036.0000')},
    "harrison": {"templates": {'12': '##-#######.###'}, "n": 5, "lower": False, "example": ('05-0000346.000', '05-0000346.000')},
    "henry": {"templates": {'12': '##-######.####'}, "n": 7, "lower": False, "example": ('01-200016.0500', '01-200016.0500')},
    "highland": {"templates": {'12': '##-##-###-###.##'}, "n": 7, "lower": False, "example": ('25-20-001-098.00', '25-20-001-098.00')},
    "hocking": {"templates": {'12': '##-######.####'}, "n": 7, "lower": False, "example": ('020018680000', '02-001868.0000')},
    "holmes": {"templates": {'10': '##-#####-###'}, "n": 3, "lower": False, "example": ('07-00755.000', '07-00755-000')},
    "huron": {"templates": {'15': '##-####-##-###-####'}, "n": 5, "lower": True, "example": ('120370010230000', '12-0370-01-023-0000')},
    "jackson": {"templates": {'13': '#############'}, "n": 8, "lower": False, "example": ('A010010011101', 'A010010011101')},
    "jefferson": {"templates": {'10': '##-#####-###'}, "n": 11, "lower": False, "example": ('03-02604-000', '03-02604-000')},
    "knox": {"templates": {'10': '##-#####.###'}, "n": 9, "lower": False, "example": ('01-00106.000', '01-00106.000')},
    "lake": {"templates": {'13': '##-#-###-#-##-###-#'}, "n": 7, "lower": True, "example": ('04-A-052-B-00-009-0', '04-a-052-b-00-009-0')},
    "lawrence": {"templates": {'12': '##-###-####.###'}, "n": 9, "lower": False, "example": ('13-046-1200.001', '13-046-1200.001')},
    "licking": {"templates": {'14': '###-######-##.###'}, "n": 13, "lower": False, "example": ('006-011244-00.000', '006-011244-00.000')},
    "logan": {"templates": {'15': '##-###-##-##-###-###'}, "n": 8, "lower": False, "example": ('04-069-00-00-005-001', '04-069-00-00-005-001')},
    "lorain": {"templates": {'13': '##-##-###-###-###'}, "n": 8, "lower": False, "example": ('02-01-003-205-003', '02-01-003-205-003')},
    "lucas": {"templates": {'7': '##-#####'}, "n": 8, "lower": False, "example": ('13-18394', '13-18394')},
    "madison": {"templates": {'10': '##-#####.###'}, "n": 8, "lower": False, "example": ('08-00439.000', '08-00439.000')},
    "mahoning": {"templates": {'12': '##-###-#-###.##-#'}, "n": 7, "lower": False, "example": ('29-003-0-414-000', '29-003-0-414.00-0')},
    "marion": {"templates": {'12': '##-#######.###'}, "n": 8, "lower": False, "example": ('05-003000.6100', '05-0030006.100')},
    "medina": {"templates": {'11': '###-###-##-###'}, "n": 10, "lower": True, "example": ('003-18B-10-155', '003-18b-10-155')},
    "meigs": {"templates": {'10': '##########'}, "n": 9, "lower": False, "example": ('0300231000', '0300231000')},
    "miami": {"templates": {'9': '###-######'}, "n": 12, "lower": False, "example": ('B05-005150', 'B05-005150')},
    "monroe": {"templates": {'12': '##-######.####'}, "n": 3, "lower": False, "example": ('05-2801027000', '05-280102.7000')},
    "montgomery": {"templates": {'13': '#########-####', '12': '###-#####-####'}, "n": 5, "lower": False, "example": ('E21 17207 0268', 'E21-17207-0268')},
    "morgan": {"templates": {'10': '##########'}, "n": 3, "lower": False, "example": ('100-003-220-0', '1000032200')},
    "morrow": {"templates": {'13': '###-###-##-###-##'}, "n": 4, "lower": False, "example": ('G17-001-00-247-01', 'G17-001-00-247-01')},
    "muskingum": {"templates": {'11': '##-##-##-##-###'}, "n": 10, "lower": False, "example": ('02-70-24-18-001', '02-70-24-18-001')},
    "noble": {"templates": {'12': '##-##-##-###.###'}, "n": 3, "lower": False, "example": ('10-0021216.003', '10-00-21-216.003')},
    "ottawa": {"templates": {'16': '###-#####-#####-###'}, "n": 3, "lower": False, "example": ('008-06960-09100-000', '008-06960-09100-000')},
    "paulding": {"templates": {'10': '##-###-###-##'}, "n": 6, "lower": True, "example": ('08-17C-011-00', '08-17c-011-00')},
    "perry": {"templates": {'12': '##-######.####'}, "n": 3, "lower": False, "example": ('0110004570000', '11-000457.0000')},
    "pickaway": {"templates": {'14': '###-#-###-##-###-##'}, "n": 8, "lower": False, "example": ('C09-0-001-00-401-03', 'C09-0-001-00-401-03')},
    "pike": {"templates": {'12': '##-######.####'}, "n": 7, "lower": False, "example": ('03-040104.0000', '03-040104.0000')},
    "portage": {"templates": {'15': '##-###-##-##-###-###'}, "n": 5, "lower": False, "example": ('04-032-00-00-054-005', '04-032-00-00-054-005')},
    "preble": {"templates": {'18': '###-####-###-##-###-###'}, "n": 7, "lower": False, "example": ('B45002400803026000', 'B45-0024-008-03-026-000')},
    "putnam": {"templates": {'12': '##-######.####'}, "n": 7, "lower": False, "example": ('32-005100.0000', '32-005100.0000')},
    "richland": {"templates": {'13': '###-##-###-##-###'}, "n": 9, "lower": False, "example": ('011-40-145-07-000', '011-40-145-07-000')},
    "sandusky": {"templates": {'12': '##-##-##-####-##'}, "n": 4, "lower": False, "example": ('325000083300', '32-50-00-0833-00')},
    "scioto": {"templates": {'9': '##-####.###'}, "n": 9, "lower": False, "example": ('030325000', '03-0325.000')},
    "seneca": {"templates": {'15': '###############'}, "n": 10, "lower": False, "example": ('F20-00-031516-00-00', 'F20000315160000')},
    "shelby": {"templates": {'12': '##-#######.###'}, "n": 6, "lower": False, "example": ('011825431017', '01-1825431.017')},
    "summit": {"templates": {'7': '##-#####'}, "n": 7, "lower": False, "example": ('0211206', '02-11206')},
    "trumbull": {"templates": {'8': '##-######'}, "n": 6, "lower": False, "example": ('12-264510', '12-264510')},
    "tuscarawas": {"templates": {'10': '##-#####-###'}, "n": 8, "lower": False, "example": ('15-04486-000', '15-04486-000')},
    "union": {"templates": {'13': '##-#######.####'}, "n": 5, "lower": False, "example": ('05-0009048.0000', '05-0009048.0000')},
    "van_wert": {"templates": {'12': '##-######.####'}, "n": 7, "lower": False, "example": ('020026680000', '02-002668.0000')},
    "vinton": {"templates": {'10': '##-#####.###'}, "n": 1, "lower": False, "example": ('17-00591.001', '17-00591.001')},
    "washington": {"templates": {'12': '############'}, "n": 9, "lower": False, "example": ('05-0055043.013', '050055043013')},
    "wayne": {"templates": {'10': '##-#####-###'}, "n": 8, "lower": False, "example": ('07-01404.000', '07-01404-000')},
    "williams": {"templates": {'14': '###-###-##-###.###'}, "n": 8, "lower": False, "example": ('062-180-00-001.001', '062-180-00-001.001')},
    "wood": {"templates": {'18': '##################'}, "n": 9, "lower": False, "example": ('B07-511-300145007000', 'B07511300145007000')},
    "wyandot": {"templates": {'12': '##-######.####'}, "n": 8, "lower": False, "example": ('06--780150.0000', '06-780150.0000')},
}


def _alnum(apn: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (apn or "").upper())


def _fill(template: str, chars: str) -> str:
    it = iter(chars)
    return "".join(next(it) if c == "#" else c for c in template)


def county_key(county: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (county or "").lower()).strip("_")


# Counties where SiftMap's number is NOT the auction's characters regrouped. Each rule was
# checked against live properties (see apn_pairs.json and the module docstring).
NO_MAPPING = {
    # Warren and Mercer: the auction prints the auditor's own number and SiftMap stores a
    # different parcel id for the same house (Warren 0130451007 -> 1606719; Mercer
    # 41-010700.0000 -> 03-21-404-009). No rule connects them; match by address.
    "warren", "mercer",
}


def _hamilton(chars: str, raw: str):
    # 51-5-42 -> 051-0005-0042-00: the three auction parts zero-padded to 3/4/4, plus "-00".
    parts = [p for p in re.split(r"[^0-9]+", raw.strip()) if p]
    if len(parts) == 3 and len(parts[0]) <= 3 and len(parts[1]) <= 4 and len(parts[2]) <= 4:
        return f"{parts[0].zfill(3)}-{parts[1].zfill(4)}-{parts[2].zfill(4)}-00"
    return None


def _ross(chars: str, raw: str):
    # 171408141 -> 17-14-08-141.000. The closed-sale pages glue the street onto the parcel
    # ("305446026704 E 2ND ST"), so only the leading 9 digits count.
    m = re.match(r"^(\d{9})", chars)
    if m:
        d = m.group(1)
        return f"{d[0:2]}-{d[2:4]}-{d[4:6]}-{d[6:9]}.000"
    return None


def _stark(chars: str, raw: str):
    # 02-15688 -> 00-215688: the digits zero-padded to 8, grouped 2-6.
    if chars.isdigit() and 5 <= len(chars) <= 8:
        d = chars.zfill(8)
        return f"{d[:2]}-{d[2:]}"
    return None


RULES = {"hamilton": _hamilton, "ross": _ross, "stark": _stark}


def to_siftmap(county: str, apn: str):
    """The parcel in the shape SiftMap stores for ``county``, or None when it is not known."""
    key = county_key(county)
    chars = _alnum(apn)
    if key in NO_MAPPING or not chars or not re.search(r"\d", chars):
        return None
    if key in RULES:
        return RULES[key](chars, (apn or "").strip())
    fmt = FORMATS.get(key)
    if not fmt:
        return None
    templates = {int(k): v for k, v in fmt["templates"].items()}
    out = None
    if len(chars) in templates:
        out = _fill(templates[len(chars)], chars)
    else:
        # SiftMap keeps a leading zero the auction drops (or the reverse).
        for length in sorted(templates):
            if length > len(chars) and chars.lstrip("0") == chars.zfill(length).lstrip("0"):
                out = _fill(templates[length], chars.zfill(length))
                break
        stripped = chars.lstrip("0")
        if out is None and stripped and len(stripped) in templates and len(stripped) < len(chars):
            out = _fill(templates[len(stripped)], stripped)
    if out is None:
        return None
    return out.lower() if fmt.get("lower") else out


def variants(county: str, apn: str) -> list:
    """Search strings to try for this parcel, the verified SiftMap shape first."""
    hit = to_siftmap(county, apn)
    return [hit] if hit else []
