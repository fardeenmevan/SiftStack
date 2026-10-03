"""Collapse the same sale seen through several sources into one row.

Six firms publish overlapping inventory, so one house routinely arrives three
times with three different case numbers and three different levels of detail.
Skip tracing it three times costs three times as much and calls the same owner
three times.

The merge key is the **sale event** (street + unit + ZIP + date), not the
property, because a house with two scheduled sales is two things to act on.

Richest record wins, then highest trust. "Richest" is counted, not guessed: a
source that publishes street, city, state, ZIP and county beats one that
publishes street and city, regardless of which is nominally more authoritative.
Trust only breaks a tie -- which is what it is for, since on equal information
the foreclosing firm's own file is the one to believe.

Every contributing source and case number is kept, and the whole contributor
map is written out, so no merge is invisible.
"""

import logging
from dataclasses import replace

from foreclosure_listings import normalize

logger = logging.getLogger(__name__)

# The fields whose presence decides which record is "richest". Sale date and
# street are excluded: every candidate has them by construction, so they carry
# no information about which copy is better.
RICHNESS_FIELDS = (
    "zip", "county", "city", "state", "unit", "case_number",
    "listing_url", "opening_bid", "sale_time", "place_of_sale",
)

# Fields filled in from a lesser contributor when the winner lacks them.
FILLABLE = RICHNESS_FIELDS


def richness(listing) -> int:
    return sum(1 for f in RICHNESS_FIELDS if (getattr(listing, f, "") or "").strip())


def merge_key(listing) -> str:
    return normalize.merge_key(listing.street, listing.unit, listing.zip,
                               listing.sale_date)


def merge_group(group: list, trust: dict) -> tuple:
    """Merge one key's listings. Returns ``(winner, contributors)``."""
    ranked = sorted(
        group,
        key=lambda l: (-richness(l), -trust.get(l.source, 0), l.source, l.row_index),
    )
    winner = replace(ranked[0])
    winner.raw = dict(ranked[0].raw)
    winner.warnings = list(ranked[0].warnings)

    for other in ranked[1:]:
        for field in FILLABLE:
            if not (getattr(winner, field, "") or "").strip():
                value = (getattr(other, field, "") or "").strip()
                if value:
                    setattr(winner, field, value)

    # Case numbers are the one field where every contributor's value is worth
    # keeping: a title search may need the court's number as well as the firm's.
    numbers, seen = [], set()
    for l in ranked:
        for part in (l.case_number or "").split("/"):
            part = part.strip()
            if part and part.lower() not in seen:
                seen.add(part.lower())
                numbers.append(part)
    winner.case_number = " / ".join(numbers)

    contributors = [
        {"source": l.source, "case_number": l.case_number,
         "listing_url": l.listing_url, "richness": richness(l),
         "chosen": l is ranked[0]}
        for l in ranked
    ]
    return winner, contributors


def _loose_key(listing, *, with_city: bool) -> str:
    """Street + unit + date, optionally + city. No ZIP."""
    import hashlib

    parts = [normalize.normalize_street(listing.street), (listing.unit or "").upper()]
    if with_city:
        parts.append((listing.city or "").strip().upper())
    parts.append(listing.sale_date.isoformat() if listing.sale_date else "")
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def merge(listings: list, trust: dict) -> tuple:
    """Deduplicate across sources. Returns ``(merged, merge_map)``.

    Matching is two-pass because the ZIP is the strongest part of the key and
    three of the six sources do not publish one. A first pass groups everything
    that has a ZIP. A second pass then tries to attach each ZIP-less record to
    an existing group with the same street, unit and sale date -- which is how
    a Halliday row with no ZIP joins the same house published in full by
    another firm, and inherits the ZIP that lets it ship at all.

    That attachment is refused when more than one group matches. The same
    street name genuinely exists in two ZIP codes in the same state, and
    guessing there would merge two different houses into one record and drop a
    real lead. An ambiguous ZIP-less record keeps its own group, keyed on the
    city instead.
    """
    with_zip, without = {}, []
    for listing in listings:
        if normalize.zip5(listing.zip):
            with_zip.setdefault(merge_key(listing), []).append(listing)
        else:
            without.append(listing)

    by_loose = {}
    for key, group in with_zip.items():
        by_loose.setdefault(_loose_key(group[0], with_city=False), []).append(key)

    orphans, ambiguous = {}, 0
    for listing in without:
        candidates = by_loose.get(_loose_key(listing, with_city=False), [])
        if len(candidates) == 1:
            with_zip[candidates[0]].append(listing)
        else:
            if len(candidates) > 1:
                ambiguous += 1
            orphans.setdefault(_loose_key(listing, with_city=True), []).append(listing)

    if ambiguous:
        logger.info("%d ZIP-less listing(s) matched more than one ZIP and were "
                    "kept separate rather than guessed", ambiguous)

    merged, merge_map = [], []
    for group in list(with_zip.values()) + list(orphans.values()):
        winner, contributors = merge_group(group, trust)
        merged.append(winner)
        if len(group) > 1:
            merge_map.append({
                "key": merge_key(winner)[:12],
                "street": winner.street,
                "city": winner.city,
                "zip": winner.zip,
                "sale_date": winner.sale_date,
                "sources": ", ".join(c["source"] for c in contributors),
                "kept": winner.source,
                "case_numbers": winner.case_number,
            })

    merged.sort(key=lambda l: (l.sale_date or normalize.date.max, l.county, l.street))
    return merged, merge_map
