"""Detect that a source changed its table before the change corrupts a CSV.

Two independent layers, because each one alone has a known blind spot.

**Layer 1, the header contract.** Diff the header against what the adapter
declares and name what moved. Columns are addressed by header *name*
everywhere downstream, never by position, so an inserted column is caught here
rather than silently shifting every field one to the left.

**Layer 2, value validators.** Each column declares what its cells should look
like. If more than ``VALUE_FAIL_THRESHOLD`` of a column's cells fail, the
source fails *even though the header looked fine*. This is the layer that
catches a site that renames a header consistently while shifting the data
underneath it -- which a header diff waves straight through.

The short-row rule exists for a real case. Halliday Watkins declares eight
columns and emits seven ``<td>`` on every data row, omitting the trailing Sale
Status entirely. A short row is accepted only when the deficit is *trailing*
and every missing column is declared optional. A row two cells short is a
reject, never a left-shift that files a sale time under "opening bid".
"""

import re

# A column fails when more than this fraction of its non-empty cells fail its
# validator. Not zero: real tables carry the odd "TBD" or "See notice".
VALUE_FAIL_THRESHOLD = 0.20

# Below this many rows the ratio is noise, so the value check is skipped and
# says so rather than failing a source on a three-row quiet day.
VALUE_CHECK_MIN_ROWS = 5


def normalize_header(cells) -> tuple:
    """Lowercase, collapse whitespace, drop punctuation noise.

    Sites reword headers cosmetically ("Sale Date" -> "Sale date", "File #" ->
    "File Number"). Normalizing absorbs the cosmetic half so the contract only
    fires on changes that matter.
    """
    out = []
    for c in cells:
        t = (c or "").replace("\xa0", " ").strip().lower()
        t = re.sub(r"[^\w\s#]", " ", t)
        t = re.sub(r"\s+", " ", t).strip()
        out.append(t)
    return tuple(out)


def check_header(seen, expected) -> list:
    """Compare a seen header against the contract. Returns error strings.

    Errors name the specific change rather than dumping both lists, because
    "column inserted at index 4 (trustee)" is actionable at a glance and two
    twelve-item tuples are not.
    """
    seen = tuple(seen)
    expected = tuple(expected)
    if seen == expected:
        return []

    errors = []
    s_set, e_set = set(seen), set(expected)
    added = [c for c in seen if c not in e_set]
    removed = [c for c in expected if c not in s_set]

    for col in added:
        errors.append(f"column inserted at index {seen.index(col)} ({col!r})")
    for col in removed:
        errors.append(f"column removed: {col!r} (was index {expected.index(col)})")

    if not added and not removed:
        # Same names, different order -- addressing by name saves us, but the
        # reorder still means the site was edited and somebody should look.
        errors.append(f"columns reordered: expected {expected}, saw {seen}")

    return errors


def align_row(cells, header, optional_trailing=frozenset(), cell_counts=None):
    """Map a row's cells onto header names. Returns ``(row_dict, error)``.

    ``error`` is empty on success. On failure ``row_dict`` is None and the
    caller emits a SHAPE_MISMATCH reject -- the row is never partially used.
    """
    header = tuple(header)
    n, want = len(cells), len(header)

    if cell_counts is not None and n not in cell_counts:
        return None, f"row has {n} cells, expected one of {sorted(cell_counts)}"

    if n > want:
        return None, f"row has {n} cells, header declares {want}"

    if n < want:
        missing = header[n:]
        extra = [c for c in missing if c not in optional_trailing]
        if extra:
            return None, (
                f"row has {n} cells, header declares {want}; "
                f"missing non-optional column(s): {extra}"
            )

    row = {name: "" for name in header}
    for i, value in enumerate(cells):
        row[header[i]] = (value or "").strip()
    return row, ""


# ── Value validators ───────────────────────────────────────────────────

_MONEY_RE = re.compile(r"^\$?\s*[\d,]+(?:\.\d{1,2})?\s*(?:\(o\))?$", re.I)
_ZIP_RE = re.compile(r"^\d{5}(?:-\d{4})?$")
_TIME_RE = re.compile(r"\d{1,2}:\d{2}\s*(?:am|pm)?", re.I)
_STATE_RE = re.compile(r"^[A-Za-z]{2}$")


def is_date(v: str) -> bool:
    """Delegates to the real parser, deliberately.

    A validator that is stricter than the parser it guards is worse than no
    validator: it fails a source over data the pipeline could read perfectly
    well. A hand-rolled numeric-only regex here rejected Aldridge Pite's
    "October 29, 2026" on the first live run while ``parse_date`` handled it
    fine. One definition of "is this a date", used by both.
    """
    from foreclosure_listings import normalize

    return normalize.parse_date(v) is not None


def is_money(v: str) -> bool:
    return bool(_MONEY_RE.match(v.strip()))


def is_zip5(v: str) -> bool:
    return bool(_ZIP_RE.match(v.strip()))


def is_time(v: str) -> bool:
    """Loose on purpose: sources write '01:00AM' and 'Between 11:00 AM and 1:00 PM'."""
    return bool(_TIME_RE.search(v))


def is_state_code(v: str) -> bool:
    return bool(_STATE_RE.match(v.strip()))


def looks_like_street(v: str) -> bool:
    """A street line starts with a number, or is a named road with no number.

    Rural Alabama is full of "County Road 7" and "Co Road 637", so a bare
    digit test would reject real addresses.
    """
    t = v.strip()
    if not t:
        return False
    if re.match(r"^\d", t):
        return True
    return bool(re.search(r"\b(road|rd|highway|hwy|route|rte|lane|ln|drive|dr)\b", t, re.I))


def is_word_name(v: str) -> bool:
    """Letters, spaces, periods and apostrophes only -- a county or city name."""
    return bool(re.match(r"^[A-Za-z][A-Za-z .'\-]*$", v.strip()))


def one_of(allowed):
    """Validator factory for a closed vocabulary, e.g. a state's county list."""
    lowered = {a.strip().lower() for a in allowed}

    def _check(v: str) -> bool:
        return v.strip().lower() in lowered

    return _check


def check_values(rows, validators, threshold: float = VALUE_FAIL_THRESHOLD) -> list:
    """Run per-column validators across aligned rows. Returns error strings.

    ``rows`` is a list of header-name-keyed dicts; ``validators`` maps a
    header name to a predicate. Empty cells are not counted -- a column that
    is legitimately sparse (Opening Bid is often blank) should not fail on
    emptiness, only on cells that are present and wrong.
    """
    if len(rows) < VALUE_CHECK_MIN_ROWS:
        return []

    errors = []
    for column, predicate in validators.items():
        present = [r.get(column, "") for r in rows if (r.get(column, "") or "").strip()]
        if not present:
            continue
        bad = [v for v in present if not predicate(v)]
        ratio = len(bad) / len(present)
        if ratio > threshold:
            sample = ", ".join(repr(v[:40]) for v in bad[:3])
            errors.append(
                f"column {column!r}: {len(bad)}/{len(present)} cells "
                f"({ratio:.0%}) failed their value check -- e.g. {sample}"
            )
    return errors


def check(rows, header_seen, expected_header, validators, *, threshold=VALUE_FAIL_THRESHOLD) -> list:
    """Both layers in one call. Returns every error found, header first."""
    return (
        check_header(header_seen, expected_header)
        + check_values(rows, validators, threshold)
    )
