"""New York foreclosure sales, read from the notices on newyork.column.us.

See the pack docstring (``states/ny/__init__.py``) for why this reads notice
TEXT. The mechanics:

fetch  POSTs the site's own search endpoint for three keyword queries over a
       publication-date window, pages through every result, asserts the count
       against the API's declared total, and returns THREE documents: the
       merged notices, the persisted publication history, and the Claude
       review verdicts. Everything ``parse`` needs rides in those documents,
       so a replay of a saved run needs neither the network nor the disk.

parse  (pure) keeps notices that are foreclosure SALES, extracts address and
       sale date, folds each case's weekly republications into one property,
       and records first-published, every publication date, and every change
       of sale date. One Listing per case.

A notice with no property address (a case number or tax-map parcel only), a
cancelled sale, or a co-op share sale is FILTERED with its reason, never
shipped and never silently dropped.
"""

import json
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from foreclosure_listings import adapters, normalize, snapshots, writers
from foreclosure_listings.models import (Listing, ParseOutcome, SourceFetchError)
from foreclosure_listings.states.ny import SOURCES, extract, history, review
from foreclosure_listings.states.ny.counties import canonical, first_county_in

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "column_ny")

API = "https://api.column.us/v1/column/default/search/public-notices"
SITE = "https://newyork.column.us/"
QUERIES = ("foreclosure", "notice of sale", "referee")
PAGE_SIZE = 20
# The API will not page past 2,000 results for one search (measured 2026-12-02: 2,567
# declared, 2,000 readable). Anything declared above this is split by day up front
# instead of being read to the cap and then re-read.
RESULT_CAP = 1900

# The first run's scope, per the operator: notices dated Nov 13 2026 onward.
FIRST_RUN_SCOPE_START = os.environ.get("NY_FIRST_RUN_START", "2026-11-13")
# A notice runs about four weeks, so on the first run we look back that far to
# learn when each case was FIRST published, even though only cases with a
# publication inside the scope are shipped.
LOOKBACK_DAYS = 28
OVERLAP_DAYS = 7          # later runs re-read a week, so a late-indexed notice is not missed

STATE_DIR = writers.STATE_ROOT / "ny"
CURSOR = STATE_DIR / "cursor.json"

URL_NOTICES = "ny://notices"
URL_HISTORY = "ny://history"
URL_REVIEW = "ny://review_results"


# ── fetch ──────────────────────────────────────────────────────────────


def _day_ms(d: date, end: bool = False) -> int:
    dt = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000) + (86_399_000 if end else 0)


def _read_cursor() -> dict:
    try:
        return json.loads(CURSOR.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def windows(run_date: str) -> tuple:
    """``(scope_start, fetch_start, end)``. Pure apart from the cursor file."""
    end = datetime.strptime(run_date, "%Y-%m-%d").date()
    cur = _read_cursor().get("last_through")
    if cur:
        scope = datetime.strptime(cur, "%Y-%m-%d").date() - timedelta(days=OVERLAP_DAYS)
        return scope, scope, end
    scope = datetime.strptime(FIRST_RUN_SCOPE_START, "%Y-%m-%d").date()
    return scope, scope - timedelta(days=LOOKBACK_DAYS), end


def _search(ctx, query: str, a: date, b: date, seq: int) -> tuple:
    """Every result for one query over [a, b], and the API's declared total."""
    out, page, total, total_pages = [], 1, None, 1
    while page <= total_pages:
        body = {
            "search": query,
            "allFilters": [
                {"publishedtimestamp": {"from": _day_ms(a), "to": _day_ms(b, end=True)}},
                {"state": ["New York"]},
            ],
            "noneFilters": [],
            "sort": [{"publishedtimestamp": "desc"}],
            "pageSize": PAGE_SIZE, "current": page, "isDemo": False,
        }
        doc = ctx.http.post(SPEC.key, API, json_body=body, kind="json", seq=seq + page,
                            headers={"Content-Type": "application/json"})
        try:
            j = json.loads(doc.text)
        except ValueError as exc:
            raise SourceFetchError(f"column API returned non-JSON: {exc}") from exc
        if not j.get("success", True) or "results" not in j:
            raise SourceFetchError(f"column API refused the search: {str(j)[:200]}")
        out.extend(j["results"])
        total = j["page"]["total_results"]
        total_pages = j["page"]["total_pages"]
        if page == 1 and total > RESULT_CAP and a != b:
            return [], total          # too big to read in one go; the caller splits it

        if page >= ctx.max_pages * 4:
            raise SourceFetchError(f"runaway pagination on {query!r}")
        page += 1
        time.sleep(0.2)
    return out, total


def _search_complete(ctx, query: str, a: date, b: date, seq: int) -> list:
    """A search whose result count equals the declared total, or it raises.

    Sorting is by publication day only, so rows that share a day can swap
    between pages and one is read twice while another is never read. When the
    unique count does not match the declared total the window is split by day,
    where a day's rows fit in a handful of pages and the order cannot drift.
    """
    rows, total = _search(ctx, query, a, b, seq)
    uniq = {r["id"]: r for r in rows}
    if len(uniq) == total and (total > 0 or a == b):
        return list(uniq.values())
    if a == b:
        raise SourceFetchError(
            f"{query!r} on {a}: read {len(uniq)} unique of {total} declared")
    logger.warning("ny: %r %s..%s read %d unique of %d declared; splitting by day",
                   query, a, b, len(uniq), total)
    merged, day = {}, a
    while day <= b:
        for r in _search_complete(ctx, query, day, day, seq):
            merged[r["id"]] = r
        day += timedelta(days=1)
    return list(merged.values())


def fetch(ctx):
    scope_start, fetch_start, end = windows(ctx.run_date)
    paused = getattr(ctx.http, "pace", True)
    ctx.http.pace = False          # one polite 0.2s per page is enough; see _search
    try:
        merged, per_query = {}, {}
        for i, q in enumerate(QUERIES):
            rows = _search_complete(ctx, q, fetch_start, end, i * 1000)
            per_query[q] = len(rows)
            for r in rows:
                merged[r["id"]] = r
    finally:
        ctx.http.pace = paused

    body = json.dumps({
        "scope_start": scope_start.isoformat(), "fetch_start": fetch_start.isoformat(),
        "end": end.isoformat(), "per_query": per_query,
        "results": sorted(merged.values(), key=lambda r: (r.get("publishedtimestamp", 0), r["id"])),
    }, ensure_ascii=False).encode("utf-8")
    docs = [snapshots.make_doc(SPEC.key, "json", URL_NOTICES, body, method="POST",
                               request_body={"queries": list(QUERIES), "from": fetch_start.isoformat(),
                                             "to": end.isoformat()}, seq=0)]
    docs.append(snapshots.make_doc(
        SPEC.key, "json", URL_HISTORY,
        json.dumps({"properties": history.load()}, ensure_ascii=False).encode("utf-8"), seq=1))
    docs.append(snapshots.make_doc(
        SPEC.key, "json", URL_REVIEW,
        json.dumps(review.load_results(), ensure_ascii=False).encode("utf-8"), seq=2))
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────


def e0i(r) -> str:
    return r["e0"].get("index_no", "")


def _doc(docs, url):
    return next((d for d in docs if d.url == url), None)


def _pub_date(n: dict) -> date | None:
    ts = n.get("publishedtimestamp")
    if not isinstance(ts, (int, float)):
        return None
    return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).date()


def _county(e: dict, n: dict) -> str:
    return (canonical(e.get("court_county", "")) or first_county_in(n.get("county", ""))
            or normalize.clean_text(n.get("county", "")))


def _apply_verdict(e: dict, v: dict) -> dict:
    e = dict(e)
    e["verdict"] = v.get("status", "")
    if v.get("status") == "ok":
        e["street"], e["city"], e["zip"] = v.get("street", ""), v.get("city", ""), v.get("zip", "")
        e["sale_date"] = normalize.parse_date(v.get("sale_date", ""))
        e["sale_time"] = v.get("sale_time", "") or e.get("sale_time", "")
        e["missing"] = []
        e["flags"] = [f for f in e.get("flags", []) if f != "cooperative"] + ["reviewed"]
    return e


def _needs_review(e: dict) -> str:
    if e.get("verdict"):
        return ""
    if "cooperative" in e.get("flags", []):
        return "cooperative share sale: the address found may be the law firm's"
    if e["missing"]:
        return "regex found no " + " or ".join(e["missing"])
    if "moved" in e.get("flags", []):
        return "notice says the sale was moved/adjourned: confirm the new date"
    return ""


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    out.ny_history, out.ny_review_queue = {}, []
    nd = _doc(docs, URL_NOTICES)
    if nd is None:
        out.shape_errors.append("no notices document was fetched")
        return out
    try:
        payload = json.loads(nd.text)
        notices = payload["results"]
    except (ValueError, KeyError, TypeError) as exc:
        out.shape_errors.append(f"notices document unreadable: {exc}")
        return out
    prior = {}
    hd = _doc(docs, URL_HISTORY)
    if hd is not None:
        try:
            prior = json.loads(hd.text).get("properties", {})
        except ValueError:
            prior = {}
    verdicts = {}
    rd = _doc(docs, URL_REVIEW)
    if rd is not None:
        try:
            verdicts = json.loads(rd.text)
        except ValueError:
            verdicts = {}

    scope_start = datetime.strptime(payload["scope_start"], "%Y-%m-%d").date()
    out.header_seen = ["text", "publishedtimestamp", "county", "id", "pdfurl"]
    if not notices:
        out.shape_errors.append(
            f"the API returned no notices for {payload['fetch_start']}..{payload['end']}; "
            "a window that long always holds foreclosures, so this is a failure")
        return out
    missing_text = sum(1 for n in notices if not (n.get("text") or "").strip())
    if missing_text > len(notices) * 0.2:
        out.shape_errors.append(f"{missing_text} of {len(notices)} notices have no text; the API shape changed")
        return out

    # ── 1. read every notice
    reads, not_sale = [], 0
    for n in notices:
        text = n.get("text") or ""
        if not extract.is_sale_notice(text) and n["id"] not in verdicts:
            not_sale += 1
            continue
        e0 = extract.extract(text)          # what the text says, before any verdict
        e = _apply_verdict(e0, verdicts[n["id"]]) if n["id"] in verdicts else e0
        reads.append({"n": n, "e": e, "e0": e0, "pub": _pub_date(n)})
    out.notes.append(f"{len(notices)} notices in the window, {len(reads)} are foreclosure sales, "
                     f"{not_sale} are other notice types (liens, liquor licences, summonses...)")

    # ── 2. fold weekly republications into one case
    # A paper may print "E2025" where another prints "E2025-1360CV"; one is a
    # prefix of the other, so within a county the shorter folds into the longer.
    by_county = {}
    for r in reads:
        r["county"] = _county(r["e"], r["n"])
        by_county.setdefault(r["county"], set()).add(r["e0"].get("index_no", ""))
    fold = {}
    for county, idxs in by_county.items():
        for a in idxs:
            longer = [b for b in idxs if a and b != a and b.startswith(a) and len(a) >= 5]
            if longer:
                fold[(county, a)] = max(longer, key=len)
    for r in reads:
        for e in (r["e"], r["e0"]):
            e["index_no"] = fold.get((r["county"], e0i(r)), e.get("index_no", ""))

    groups = {}
    for r in reads:
        e, e0, n = r["e"], r["e0"], r["n"]
        county = r["county"]
        # The key comes from the notice TEXT, never from a verdict: a verdict can
        # change the street, and the case's other republications must still land
        # in the same group as the one that was reviewed.
        k_street, k_unit = normalize.extract_unit(e0.get("street", "")) if e0.get("street") else ("", "")
        r["street"], r["unit"] = (normalize.extract_unit(extract.polish_street(e["street"]))
                                  if e.get("street") else ("", ""))
        key = (history.group_key(county, e0.get("index_no", ""), k_street, k_unit, normalize.zip5(e0.get("zip", "")))
               if (e0.get("index_no") or k_street) else f"id|{n['id']}")
        # Two different co-ops can read the same street (they both read the courthouse's), and with no
        # case number nothing else tells them apart: the co-op's own name, the notice's first words, does.
        if not e0.get("index_no") and "cooperative" in e0.get("flags", []):
            key += "|" + "".join(c for c in extract.clean(n["text"])[:90].lower() if c.isalnum())
        r["head"] = "".join(c for c in extract.clean(n["text"])[:90].lower() if c.isalnum())
        groups.setdefault(key, []).append(r)

    # A verdict on one republication settles the whole case: the other copies
    # carry the same text, so they get the same answer.
    for members in groups.values():
        v = next((m for m in members if m["e"].get("verdict")), None)
        if v:
            for m in members:
                # Only a republication of the SAME notice inherits the answer: same case number, or the
                # same opening words. A different notice that merely shares a street key does not.
                same = (m["e0"].get("index_no") and m["e0"].get("index_no") == v["e0"].get("index_no"))                     or m["head"] == v["head"]
                if not m["e"].get("verdict") and same:
                    m["e"] = {**v["e"], "index_no": m["e"].get("index_no") or v["e"].get("index_no", "")}
                    m["street"], m["unit"] = v["street"], v["unit"]

    queue, idx, seen = [], 0, set()
    for key, members in groups.items():
        members.sort(key=lambda r: (r["pub"] or date.min, r["n"]["id"]), reverse=True)
        pubs = [m["pub"] for m in members if m["pub"]]
        # Only cases that were published inside the scope are this run's work.
        # The older ones were read for their publication history alone.
        in_scope = any(p >= scope_start for p in pubs)

        # A verdict on ANY member settles the case; otherwise the newest member
        # that read completely is the current notice.
        decided = next((m for m in members if m["e"].get("verdict")), None)
        complete = next((m for m in members if not m["e"]["missing"]
                         and "cooperative" not in m["e"].get("flags", [])), None)
        best = decided if (decided and decided["e"].get("verdict") != "ok") else (complete or decided)
        if decided and decided["e"].get("verdict") == "ok":
            best = decided if not complete or decided["pub"] >= complete["pub"] else complete
        cur = best or members[0]
        e = cur["e"]

        notices_for_hist = [{"published": m["pub"], "sale_date": m["e"].get("sale_date"),
                             "id": m["n"]["id"]} for m in members
                            if m["pub"] and m["e"].get("sale_date")]
        entry = history.build_entry(prior.get(key), notices_for_hist)

        street, unit = cur["street"], cur["unit"]
        cancelled = e.get("cancelled") or e.get("verdict") == "cancelled"
        reason = ""
        if e.get("verdict") == "not_foreclosure_sale":
            reason = "reviewed: not a foreclosure sale of a property"
        elif e.get("verdict") == "no_property_address":
            reason = "reviewed: the notice gives no property address (case number / parcel only)"
        elif cancelled:
            reason = "the notice says the sale is cancelled or discontinued"
        elif "cooperative" in e.get("flags", []) and e.get("verdict") != "ok":
            reason = "cooperative share sale awaiting review (not a real-property foreclosure address)"
        elif not street:
            reason = "no property address in the notice (case number / parcel only)"

        why = _needs_review(e)
        if why and in_scope:
            queue.append({"id": cur["n"]["id"], "reason": why, "county": cur["county"],
                          "published": _iso(cur["pub"]), "text": cur["n"]["text"][:review.MAX_TEXT]})

        # keep the property's identity in the history even when it is not shipped
        if street and e.get("sale_date"):
            entry.update({
                "street": street + (f" {('# ' + unit) if unit else ''}").rstrip(), "city": e.get("city", ""),
                "zip": normalize.zip5(e.get("zip", "")), "county": cur["county"],
                "index_no": e.get("index_no", ""), "plaintiff": "",
                "url": f"{SITE}?activeNotice={cur['n']['id']}",
                "status": "filtered: " + reason if reason else "listed",
            })
            out.ny_history[key] = entry
        if not in_scope:
            continue

        out.rows_seen += 1
        idx += 1
        sale_date = e.get("sale_date")
        if not sale_date and not reason:
            adapters.reject(out, "NO_SALE_DATE", "no sale date could be read from the notice",
                            sha=nd.sha256, index=idx, raw={"id": cur["n"]["id"]})
            continue

        n = cur["n"]
        warnings = history.describe_changes(entry)
        if e.get("moved_from"):
            warnings.append(f"notice itself says the sale moved from {e['moved_from']}")
        listing = Listing(
            source=SPEC.key, snapshot_sha=nd.sha256, row_index=idx,
            county=cur["county"], sale_date=sale_date,
            sale_date_raw=_iso(sale_date), street=street, unit=unit,
            city=e.get("city", ""), state="NY", zip=normalize.zip5(e.get("zip", "")),
            case_number=e.get("index_no", ""), sale_time=e.get("sale_time", ""),
            listing_url=f"{SITE}?activeNotice={n['id']}",
            raw={
                "notice_id": n["id"], "newspaper": n.get("newspapername", ""),
                "notice_type": n.get("noticetype", ""), "pdf_url": n.get("pdfurl", ""),
                "first_published": entry["first_published"], "last_published": entry["last_published"],
                "publication_dates": entry["publication_dates"],
                "publication_count": len(entry["publication_dates"]),
                "sale_date_history": entry["sale_dates"], "sale_date_changed": bool(entry["changes"]),
                "tax_parcel": e.get("tax_parcel", ""), "aliases": e.get("aliases", []),
                "alias_city": e.get("alias_city", ""),
                "flags": e.get("flags", []),
            },
            warnings=warnings,
            filter_reason=reason,
        )
        adapters.emit(out, listing, ctx, seen, sha=nd.sha256)

    out.ny_review_queue = queue
    if queue:
        out.notes.append(f"{len(queue)} notice(s) need Claude review "
                         f"(python -m foreclosure_listings.states.ny.review --export)")
    out.declared_total = out.rows_seen
    return out


def _iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else ""


# ── after the run ──────────────────────────────────────────────────────


def commit_run(outcome, *, run_date: str, out_dir: Path) -> list:
    """Persist what this run learned. Called by run.py only after the
    deliverable was written and checked, so a failed run leaves the history,
    the cursor and the review queue exactly as they were."""
    written = []
    props = history.load()
    props.update(getattr(outcome, "ny_history", {}) or {})
    history.save(props)
    review.write_queue(getattr(outcome, "ny_review_queue", []) or [])

    this_run = getattr(outcome, "ny_history", {}) or {}
    written.append(history.write_csv(this_run, Path(out_dir) / f"new_york_notice_history_{run_date}.csv"))
    written.append(history.write_csv(props, Path(out_dir).parent / "New_York_Notice_History.csv"))

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CURSOR.write_text(json.dumps({"last_through": run_date}), encoding="utf-8")
    return written
