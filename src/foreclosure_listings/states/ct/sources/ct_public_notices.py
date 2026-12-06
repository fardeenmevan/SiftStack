"""Connecticut foreclosure and sheriff sales, read from connecticutpublicnotices.com.

See the pack docstring (``states/ct/__init__.py``) for why this reads notice
TEXT and why a listing's "county" is its town.

fetch  drives the site's own search form in a real browser (it is a Blazor
       Server app), once per keyword, over a LOOKBACK_DAYS window. Each keyword
       is read page by page and the number of unique notice cards is asserted
       against the page's own "N results found"; a mismatch raises, so a pager
       that stopped early can never look like a quiet fortnight. One RawDoc per
       keyword, holding the rendered cards.

parse  (pure) reads each card, keeps the notices that are SALES, extracts the
       property address, town and sale date from the text, folds the weekly
       republications of one notice into one property (newest sale date wins)
       and emits one Listing per docket. A notice with no address or no sale
       date is FILTERED with that reason, never guessed.

Keywords (measured 2026-12-06 over 21 days; a multi-word search is an OR of its words)
    foreclosure  37 notices, every one a court foreclosure sale. Nothing else added any.
    sheriff      0 notices. Connecticut sheriffs do not advertise here under that word; kept
                 because it is free (one page) and would show a change at once.
    auction      66 notices: 33 of the 37 foreclosure sales again plus the municipal TAX SALE
                 notices ("PROPERTY AUCTION ... tax collector ... C.G.S. 12-157"), which
                 nothing else finds. "sheriff sale", "sheriff's sale" and "tax sale" returned
                 73 and 87 but added no sale notice that 'auction' had not already found:
                 their extra hits were storage-lien notices and hearings.

Notice types and what is done with each
    foreclosure sale   shipped as "Foreclosure Sale"
    municipal tax sale shipped as "Tax Deed Sale", one listing per street address named in the
                       notice (a notice lists many); lots described only by acreage, condo unit
                       or route name no street and are filtered; completed-sale results are not sales
    self-storage / vehicle / housing-court mobile-home / equipment auctions
                       not real estate: counted in the summary note, never rows
"""

import logging
import re
import time
from datetime import date, datetime, timedelta

from foreclosure_listings import adapters, normalize
from foreclosure_listings.models import (Listing, ParseOutcome, SourceBlocked,
                                         SourceFetchError)
from foreclosure_listings.states.ct import SOURCES, extract

logger = logging.getLogger(__name__)

SPEC = next(s for s in SOURCES if s.key == "ct_public_notices")

SITE = "https://connecticutpublicnotices.com/"
LOOKBACK_DAYS = 21          # operator: "the past three weeks"
KEYWORDS = ("foreclosure", "sheriff", "auction")
ATTEMPTS = 6                # fresh browsers to try before giving up on the SignalR circuit
CIRCUIT_SETTLE_MS = 1500   # after the circuit reports connected
CIRCUIT_WAIT_MS = 5000     # how long one page load gets to report it
RELOADS = 6                # page loads per browser before a fresh one is tried
MAX_PAGES = 400


class _NoCircuit(Exception):
    """The Blazor circuit did not connect on this browser; try a fresh one."""


# ── fetch ──────────────────────────────────────────────────────────────

_CARD_IDS_JS = "e => e.map(x => x.id)"


def _count(page) -> int:
    txt = page.inner_text("#resultsCount")
    m = re.search(r"([\d,]+)\s+results?\s+found", txt)
    if not m:
        raise SourceFetchError(f"unreadable results header: {txt!r}")
    return int(m.group(1).replace(",", ""))


def _set_start(page, start: date) -> None:
    inputs = page.locator("fluent-text-field.fluent-datepicker input")
    if inputs.count() < 2:
        raise SourceFetchError("the Start Date / End Date fields are no longer where they were")
    first = inputs.first
    first.click()
    first.press("Control+A")
    first.press_sequentially(f"{start.month}/{start.day}/{start.year}", delay=25)
    first.press("Tab")
    got = first.input_value()
    if got != f"{start.month}/{start.day}/{start.year}":
        raise SourceFetchError(f"start date did not take: wanted {start}, field shows {got!r}")


def _make_steps(keyword: str, start: date):
    def steps(page):
        # The console says "WebSocket connected" when the SignalR circuit is up. A reload asks the
        # load balancer again, which is far cheaper than a fresh browser, so reload until it says so.
        state = {"ws": False}
        page.on("console", lambda m: state.__setitem__("ws", True) if "WebSocket connected" in m.text else None)
        for _try in range(RELOADS):
            if _try:
                state["ws"] = False
                page.goto(SITE, wait_until="domcontentloaded")
            page.wait_for_load_state("networkidle")
            for _ in range(int(CIRCUIT_WAIT_MS / 250)):
                if state["ws"]:
                    break
                page.wait_for_timeout(250)
            if state["ws"]:
                break
        else:
            raise _NoCircuit(f"no 'WebSocket connected' after {RELOADS} page loads")
        page.wait_for_timeout(CIRCUIT_SETTLE_MS)
        try:
            page.fill("input[placeholder*='zoning']", keyword, timeout=8000)
            _set_start(page, start)
            page.get_by_role("button", name="Search", exact=True).last.click(timeout=8000)
            page.wait_for_selector("#resultsCount", timeout=15000)
        except SourceFetchError:
            raise
        except Exception as exc:       # noqa: BLE001 -- any Playwright timeout here means no circuit
            raise _NoCircuit(str(exc)[:120]) from exc

        # The search paints ALL notices first and swaps in the keyword-filtered set about a
        # second later. Reading in between would read the whole site, so wait for the count
        # to hold still.
        last, since = None, time.time()
        deadline = time.time() + 45
        while time.time() < deadline:
            c = _count(page)
            if c != last:
                last, since = c, time.time()
            elif time.time() - since >= 4:
                break
            page.wait_for_timeout(400)
        else:
            raise SourceFetchError(f"{keyword!r}: result count never settled (last {last})")
        declared = last

        cards, order = {}, []
        pages = 0
        while True:
            pages += 1
            if pages > MAX_PAGES:
                raise SourceFetchError(f"{keyword!r}: runaway pagination")
            found = page.eval_on_selector_all(
                "[role=article]",
                "els => els.map(e => [(e.querySelector('p[id^=content-notice_]')||{}).id||'', e.outerHTML])")
            for nid, html in found:
                if nid and nid not in cards:
                    cards[nid] = html
                    order.append(nid)
            nxt = page.locator("fluent-button", has_text="Next")
            if nxt.count() == 0 or "disabled" in (nxt.first.get_attribute("class") or ""):
                break
            first_id = found[0][0] if found else ""
            nxt.first.click()
            try:
                page.wait_for_function(
                    "old => { const e = document.querySelector('[role=article] p[id^=content-notice_]');"
                    " return e && e.id !== old; }", arg=first_id, timeout=20000)
            except Exception as exc:   # noqa: BLE001
                raise SourceFetchError(f"{keyword!r}: page {pages + 1} never loaded: {exc}") from exc
            page.wait_for_timeout(250)

        if len(cards) != declared:
            raise SourceFetchError(
                f"{keyword!r}: read {len(cards)} unique notice cards but the site declares "
                f"{declared} results ({pages} pages) -- pagination did not cover the list")
        body = "".join(cards[i] for i in order)
        return (f'<html><body data-source="ct_public_notices" data-keyword="{keyword}" '
                f'data-declared="{declared}" data-start="{start.isoformat()}" data-pages="{pages}">'
                f"{body}</body></html>")
    return steps


def fetch(ctx):
    if ctx.playwright is None:
        raise SourceFetchError(
            "connecticutpublicnotices.com is a Blazor app and needs a browser; "
            "no Playwright transport is configured")
    end = datetime.strptime(ctx.run_date, "%Y-%m-%d").date()
    start = end - timedelta(days=LOOKBACK_DAYS)
    docs = []
    for i, kw in enumerate(KEYWORDS):
        last_err = ""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                docs.append(ctx.playwright.render(
                    SPEC.key, SITE, _make_steps(kw, start), seq=i))
                break
            except _NoCircuit as exc:
                last_err = str(exc)
                logger.info("ct_public_notices: %r attempt %d: no SignalR circuit", kw, attempt)
        else:
            raise SourceBlocked(
                f"the Blazor circuit never connected in {ATTEMPTS} fresh browsers "
                f"for {kw!r} (last: {last_err})")
    return docs


# ── parse (pure) ───────────────────────────────────────────────────────

_RUN_RE = re.compile(r"Run Dates?:\s*(.*?)\s*(?:$|\n)", re.I)


def _cards(doc):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(doc.text, "html.parser")
    body = soup.find("body") or soup
    declared = body.get("data-declared")
    for art in soup.find_all(attrs={"role": "article"}):
        p = art.find("p", id=re.compile(r"^content-notice_"))
        if p is None:
            continue
        for m in p.find_all("mark"):
            m.unwrap()
        text = p.get_text("\n")
        paper = ""
        name = art.select_one(".fluent-persona .name")
        if name:
            paper = name.get_text(" ", strip=True)
        run = ""
        for tag in art.find_all("p"):
            t = tag.get_text(" ", strip=True)
            if t.lower().startswith("run date"):
                run = t.split(":", 1)[-1].strip()
                break
        yield {"id": p["id"].replace("content-notice_", ""), "text": text, "paper": paper,
               "run_raw": run, "run_dates": extract.parse_run_dates(run)}, declared


def parse(docs, ctx) -> ParseOutcome:
    out = ParseOutcome(source=SPEC.key)
    out.header_seen = ["notice text", "run dates", "newspaper"]
    if not docs:
        out.shape_errors.append("no documents fetched")
        return out

    notices, per_kw = {}, {}
    for doc in docs:
        n_here = 0
        for card, declared in _cards(doc):
            n_here += 1
            notices.setdefault(card["id"], card)
        from bs4 import BeautifulSoup
        body = BeautifulSoup(doc.text, "html.parser").find("body")
        kw = body.get("data-keyword", "?") if body else "?"
        per_kw[kw] = n_here
        decl = int(body.get("data-declared", "-1")) if body else -1
        if decl >= 0 and decl != n_here:
            out.shape_errors.append(
                f"{kw!r}: {n_here} cards in the snapshot but the site declared {decl}")
    if out.shape_errors:
        return out
    if not notices:
        out.shape_errors.append(
            "no notice cards were found; a three week window always holds some, so this is a failure")
        return out
    blank = sum(1 for n in notices.values() if not n["text"].strip())
    if blank > len(notices) * 0.2:
        out.shape_errors.append(f"{blank} of {len(notices)} cards have no text; the page shape changed")
        return out

    # 1. keep sale notices, extract. Lien sales (self storage, vehicles) and everything else
    # are counted but are not real-estate sales, so they never become rows.
    reads, not_sale, lien = [], 0, 0
    for n in notices.values():
        kind = extract.notice_kind(n["text"])
        if kind == "lien_sale":
            lien += 1
            continue
        if kind not in ("foreclosure_sale", "sheriff_sale", "tax_sale"):
            not_sale += 1
            continue
        if kind == "tax_sale":
            reads.extend(_tax_reads(n))
            continue
        e = extract.extract(n["text"])
        e["kind"] = kind
        reads.append({"n": n, "e": e})
    out.notes.append(
        f"{len(notices)} notices in the window ({', '.join(f'{k}: {v}' for k, v in sorted(per_kw.items()))} "
        f"per keyword), {len(reads)} sale readings, {lien} lien sales (self storage etc., not shipped), "
        f"{not_sale} other notice types (summonses, probate, hearings, vehicle auctions...)")

    # 2. fold republications of one notice into one property
    groups = {}
    for r in reads:
        groups.setdefault(extract.group_key(r["e"], r["n"]), []).append(r)

    seen = set()
    for key, members in groups.items():
        out.rows_seen += 1
        listing, reason = _group_to_listing(members, ctx)
        if listing is None:
            continue
        listing.row_index = out.rows_seen
        listing.snapshot_sha = docs[0].sha256
        if reason:
            listing.filter_reason = reason
        adapters.emit(out, listing, ctx, seen, sha=docs[0].sha256)
    return out


def _tax_reads(n: dict) -> list:
    """One reading per property named in a municipal tax-sale notice (a notice lists many)."""
    tp = extract.tax_properties(n["text"])
    base = {"kind": "tax_sale", "town": tp["town"], "zip": "", "docket": "", "docket_core": "",
            "sale_date": tp["sale_date"], "sale_date_raw": tp["sale_date_raw"], "sale_time": tp["sale_time"],
            "cancelled": False, "multi": False, "land": False, "property_type": "tax sale"}
    if not tp["streets"]:
        e = dict(base, street="", tax_key=f"{tp['town']}|{tp['sale_date']}|{extract.clean(n['text'])[:60]}")
        return [{"n": n, "e": e}]
    out = []
    for st in tp["streets"]:
        e = dict(base, street=st, land=st.split(" ", 1)[0] == "0")
        out.append({"n": n, "e": e})
    return out


def _group_to_listing(members, ctx):
    # Newest publication wins for the sale date and, among equals, the most complete read.
    def pub(m):
        d = m["n"]["run_dates"]
        return max(d) if d else date.min
    members = sorted(members, key=pub)
    newest = members[-1]
    e = newest["e"]
    # A street/date seen only on an older run is still better than none.
    for m in reversed(members):
        for f in ("street", "town", "sale_date", "sale_time"):
            if not e.get(f) and m["e"].get(f):
                e[f] = m["e"][f]
    runs = sorted({d for m in members for d in m["n"]["run_dates"]})
    dates_seen = sorted({m["e"]["sale_date"] for m in members if m["e"].get("sale_date")})

    street, unit = normalize.extract_unit(e.get("street", "")) if e.get("street") else ("", "")
    from foreclosure_listings.states.ct import towns
    town, how = towns.resolve(e.get("town", ""))
    sale_type = "Tax Deed Sale" if e["kind"] == "tax_sale" else ""
    L = Listing(
        source=SPEC.key,
        county=town,
        sale_date=e.get("sale_date"),
        sale_date_raw=e.get("sale_date_raw", ""),
        street=street, unit=unit, city=town, state="CT", zip=e.get("zip", ""),
        case_number=e.get("docket", ""),
        sale_time=e.get("sale_time", ""),
        place_of_sale="",
        listing_url=f"{SITE}",
        sale_type=sale_type,
        raw={"kind": e["kind"], "town_as_published": e.get("town", ""), "town_how": how,
             "county_is_town": True, "notes_docket": True,
             "alias_city": (e.get("town", "") if e.get("town", "").strip().lower() != (town or "").lower() else ""),
             "paper": newest["n"]["paper"], "run_dates": [d.isoformat() for d in runs],
             "sale_dates_seen": [d.isoformat() for d in dates_seen],
             "notice_ids": [m["n"]["id"] for m in members],
             "property_type": e.get("property_type", "")},
    )
    if how == "unknown" and town:
        L.warnings.append(f"town {town!r} is not one of Connecticut's 169 towns or a known village")
    if len(dates_seen) > 1:
        L.warnings.append("sale date changed between publications: "
                          + ", ".join(d.isoformat() for d in dates_seen))
    reason = ""
    if e["kind"] == "lien_sale":
        reason = "lien sale (not a mortgage foreclosure or a tax deed): not shipped"
    elif e.get("cancelled"):
        reason = "the notice says the sale was cancelled or postponed without a new date"
    elif not street and e["kind"] == "tax_sale":
        reason = "tax sale notice names no street address (acreage, condominium unit or route only)"
    elif not street:
        reason = "no property address in the notice (docket and case name only)"
    elif not e.get("sale_date"):
        reason = "no sale date in the notice"
    elif e.get("land"):
        reason = "vacant land (no house number)"
    return L, reason


# ── towns report support ───────────────────────────────────────────────


def town_rows(docs) -> dict:
    """Every sale notice grouped by case, with its town. Pure; used by ``towns_report``.

    Returns ``{"rows": [...], "cards": int, "sale_cards": int, "per_keyword": {...},
    "kinds": {...}}`` where each row is one distinct case (docket or address) with the town as
    published, the resolved town, how it resolved ("town", "village", "unknown", "none") and the
    number of newspaper cards (publications) that carried it.
    """
    from bs4 import BeautifulSoup
    from foreclosure_listings.states.ct import towns

    notices, per_kw, kinds = {}, {}, {}
    for doc in docs:
        body = BeautifulSoup(doc.text, "html.parser").find("body")
        kw = body.get("data-keyword", "?") if body else "?"
        n_here = 0
        for card, _decl in _cards(doc):
            n_here += 1
            notices.setdefault(card["id"], card)
        per_kw[kw] = n_here
    groups = {}
    sale_cards = 0
    for n in notices.values():
        kind = extract.notice_kind(n["text"])
        kinds[kind] = kinds.get(kind, 0) + 1
        if kind in ("other", "lien_sale"):
            continue
        sale_cards += 1
        if kind == "tax_sale":
            tp = extract.tax_properties(n["text"])
            e = {"kind": kind, "town": tp["town"], "street": f"{len(tp['streets'])} listed",
                 "sale_date": tp["sale_date"], "docket_core": ""}
            groups.setdefault(f"tax|{tp['town']}|{tp['sale_date']}", []).append((e, n))
            continue
        e = extract.extract(n["text"])
        e["kind"] = kind
        groups.setdefault(extract.group_key(e, n), []).append((e, n))
    rows = []
    for key, members in groups.items():
        e = members[-1][0]
        for m, _n in members:
            if m.get("town"):
                e = m
        town, how = towns.resolve(e.get("town", ""))
        rows.append({"key": key, "kind": e["kind"], "town_as_published": e.get("town", ""),
                     "town": town, "how": how if e.get("town") else "none",
                     "cards": len(members), "street": e.get("street", ""),
                     "sale_date": e.get("sale_date")})
    return {"rows": rows, "cards": len(notices), "sale_cards": sale_cards,
            "per_keyword": per_kw, "kinds": kinds}
