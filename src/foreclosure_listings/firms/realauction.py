"""RealAuction (RealForeclose / RealTaxDeed) -- one Florida county clerk's sales.

Most Florida clerks run their online sales on the same RealAuction platform, at
``<county>.realforeclose.com`` and ``<county>.realtaxdeed.com``. The layout is
identical from county to county, so one implementation serves every county pack:
adding a county is a table row and a ten-line wrapper, not a new scraper.

How the site actually delivers data (verified live 2026-11-28, Miami-Dade, then
confirmed on 18 more counties):

* **There is no list page.** ``index.cfm?zaction=AUCTION&Zmethod=PREVIEW&
  AUCTIONDATE=MM/DD/YYYY`` is an empty shell; its items are filled in by a
  script from ``index.cfm?zaction=AUCTION&Zmethod=UPDATE&FNC=LOAD&AREA=W``.
  That call is **stateful**: it answers for whichever date the *session* last
  previewed, so the preview GET has to come first, on the same cookie jar, for
  every date. Hence this source uses ``ctx.http`` directly and never the
  Scrapfly escalation, which would drop the session.
* The answer is JSON whose one field, ``retHTML``, is HTML compressed with a
  twelve-token substitution table that lives in the site's own ``auction.js``
  (``@A`` -> ``<div class="`` ... ``@L``). The table is copied below.
* **Ten items to a page, and page N is ``bypassPage=N``.** Running past the last
  page returns the last page again, so the loop stops on the calendar's declared
  count, a short page, or "no new item ids", never on an empty page.
* The calendar (``zaction=USER&zmethod=CALENDAR``) is the index of sale dates and
  **declares each day's active count** (``<span class="CALACT">83</span> /
  <span class="CALSCH">84</span> FC``). Active equals the items the Waiting area
  returns, which turns pagination from a loop that hopes it finished into one
  that can prove it did.

**The two hostnames are usually TWO BACKENDS, and Miami-Dade is the exception.**
Probed 2026-11-28 across 20 counties: where a county lists a different host for
each product, ``realforeclose`` carries only foreclosures and ``realtaxdeed``
only tax deeds, on different dates with different counts (Broward: 258 vs 73
active). Only Baker, Brevard, Calhoun and Charlotte serve both types from one
host. Miami-Dade alone mirrors: identical calendars and identical item ids on
both hosts. So a county either fetches every distinct host in full, or (Miami-
Dade, ``mirror``) fetches one and COMPARES the other's calendar, because the day
a mirror stops mirroring is the day half its sales silently go missing.

**The clerk publishes the address late, and the schedule varies by county.** In
Miami-Dade roughly three to four weeks before the sale an item is only a case
number: no parcel, no address. Those are NOT parse failures. They are leads that
do not exist yet, so they go to ``filtered`` with their own reason, never
``rejects`` (whose rate is the shape alarm), and the ledger ships each one the
first day its address appears.

**A parcel with no usable street is looked up, not dropped.** A listing the
county publishes as a parcel with no street, or with a street that has no house
number (usually land), is kept with ``raw["needs_apn_lookup"]`` and resolved
through SiftMap by parcel number in ``siftmap_resolve``. ``parse`` stays pure
because the lookup is a pipeline stage, not an adapter step.

County-to-county quirks (all seen in the 2026-11-28 probe), each handled here:

* Parcel label is "Parcel ID", "Alternate Key" (Citrus) or "Parcel Key"
  (Hernando); parcel numbers are plain text in most counties and a link only in
  Miami-Dade and Hillsborough tax deeds.
* The city line is "CITY, FL- 33194", or "CITY, 33305" with NO state (Broward,
  Citrus), or empty (Hillsborough tax deeds: street only).
* Escambia tax deeds append the ZIP to the street ("3559 NOBLES ST 32514"), which
  would otherwise read as a unit.
* Flagler and Indian River drop the space after the house number ("20ROXANNE LN",
  "78021ST CT" for 7802 1st Ct). The address is kept but flagged for review
  unless the parcel resolves it.
* House number 0 ("0 COUNTY ROAD 214") and legal descriptions ("22 1N 12W") are
  land, and are set aside for the parcel check like a street with no number.
* A condo unit is a bare trailing number after the street suffix ("5300 NW 87 AVE
  1406"), which ``normalize.extract_unit`` cannot see because grid streets are
  themselves numbered ("NW 87 AVE").
"""

import json
import logging
import re
import time
from datetime import date, datetime

from foreclosure_listings import adapters, normalize, shape
from foreclosure_listings.models import (
    Listing, ParseOutcome, SourceFetchError,
)

logger = logging.getLogger(__name__)

# The site's own substitution table, from /CORE/System/JS/auction.js
# (LoadNewArea). Applied in this order by the page; order matters only in that
# no replacement text contains an "@", so it is a straight roundtrip.
TOKENS = (
    ("@A", '<div class="'),
    ("@B", "</div>"),
    ("@C", 'class="'),
    ("@D", "<div>"),
    ("@E", "AUCTION"),
    ("@F", "</td><td"),
    ("@G", "</td></tr>"),
    ("@H", "<tr><td "),
    ("@I", "table"),
    ("@J", 'p_back="NextCheck='),
    ("@K", 'style="Display:none"'),
    ("@L", "/index.cfm?zaction=auction&zmethod=details&AID="),
)

# What the Auction Type field says. Anything else is a new product the clerk
# started selling and a person should look at it before it is marketed.
KNOWN_TYPES = {"FORECLOSURE", "TAXDEED"}

# The parcel row's label differs by county.
PARCEL_LABELS = ("parcel id:", "alternate key:", "parcel key:")
REQUIRED_LABELS = ("auction type:", "case #:")

# "CITY, FL- 33194", "CITY, 33305" (Broward and Citrus omit the state), or
# "CITY, FL- 33142-0000". The state is optional.
_CITY_LINE_RE = re.compile(
    # Logan County writes "Quincy , NO ZIP" when the sheriff has no ZIP for the parcel; that is
    # a city with no ZIP (SiftMap supplies it later), not a malformed line.
    r"^(?P<city>.*?)\s*(?:,\s*(?P<state>[A-Za-z]{2})\s*-?\s*|,?\s+)"
    r"(?:(?P<zip>\d{5})(?:-?\d{4})?|NO\s+ZIP)\s*$")
# The state counts only after a comma. Without that, the last two letters of a road
# name ("BEULAH RD 32514") read as a state "RD" and the row was rejected as WRONG_STATE.

# Berks PA writes the unit on the SECOND address line, ahead of the city: "UNIT 4E, ADING" (the
# clerk's field also truncates the city, here "READING"). Such a line never matches the city-line
# pattern, so the whole line was dropped and the unit with it.
_UNIT_LEAD_RE = re.compile(r"^\s*(?:UNIT|APT\.?|APARTMENT|STE\.?|SUITE|#)\s*#?\s*([A-Za-z0-9-]+)\s*,\s*(.*)$", re.I)


def peel_unit_from_city_line(city_line: str):
    """``(unit, rest of the line)``; unit is "" when the line does not lead with one."""
    m = _UNIT_LEAD_RE.match(city_line or "")
    return (m.group(1).upper(), m.group(2).strip()) if m else ("", city_line)


# Township-range-section legal descriptions sold as "addresses" ("22 1N 12W").
_LEGAL_DESC_RE = re.compile(r"^\d+\s+\d+[NS]\s+\d+[EW]\b", re.I)
# A house number run into the street name: "20ROXANNE", "508HIGH", "471634TH".
# One trailing letter ("123A") is a legitimate house-number suffix.
_GLUED_RE = re.compile(r"^\d+[A-Za-z]{2,}")

MAX_MONTHS = 12            # Escambia tax deeds still had sales at the old 6-month cap
MIN_CALENDAR_CELLS = 28      # every month page has a cell per day, sale or not


# ── pure helpers, callable from fetch ──────────────────────────────────


def decode(ret_html: str) -> str:
    """Undo the site's token compression. Pure."""
    for tok, text in TOKENS:
        ret_html = ret_html.replace(tok, text)
    return ret_html


def load_payload(text: str) -> dict:
    """The JSON object from a LOAD response, which has leading blank lines."""
    try:
        data = json.loads((text or "").strip())
    except ValueError as exc:
        raise SourceFetchError(f"LOAD response was not JSON: {exc}") from exc
    if not isinstance(data, dict) or "retHTML" not in data:
        raise SourceFetchError("LOAD response carried no retHTML field")
    return data


def item_ids(decoded_html: str) -> list:
    return re.findall(r'id="AITEM_(\d+)"', decoded_html)


_DAY_SPLIT_RE = re.compile(r"(?=<div[^>]*class=['\"]CALBOX)")
_DAYID_RE = re.compile(r"dayid=['\"](\d{2}/\d{2}/\d{4})['\"]")
_ENTRY_RE = re.compile(
    # Ohio's label is wrapped in <b> ("<b>Foreclosure</b>"); Florida's is bare text.
    r"CALTEXT['\"]>\s*(?:<b>)?\s*([^<]*?)\s*(?:</b>)?\s*<br>\s*<span\s+class=['\"]CALMSG['\"]>\s*"
    r"<span\s+class=['\"]CALACT['\"]>(\d+)</span>\s*/\s*"
    r"<span\s+class=['\"]CALSCH['\"]>(\d+)</span>\s*(\w+)")
_TIME_RE = re.compile(r"CALTIME['\"]>\s*([^<]+?)\s*<")


def parse_calendar(html: str) -> dict:
    """One month's calendar -> ``{date: {"entries": [...], "time": "09:00 AM ET"}}``.

    An entry is ``(label, active, scheduled, code)``. A day with no sale has no
    ``dayid`` attribute and is absent. Pure.
    """
    out = {}
    for block in _DAY_SPLIT_RE.split(html or ""):
        m = _DAYID_RE.search(block)
        if not m:
            continue
        d = datetime.strptime(m.group(1), "%m/%d/%Y").date()
        entries = [(lbl.strip(), int(a), int(s), code.upper())
                   for lbl, a, s, code in _ENTRY_RE.findall(block)]
        t = _TIME_RE.search(block)
        out[d] = {"entries": entries, "time": t.group(1).strip() if t else ""}
    return out


def calendar_ok(html: str) -> bool:
    """True when the page is a calendar that was actually laid out.

    A month with no sales is legitimate and has no ``dayid`` cells, so "no sale
    days" cannot be the test. A calendar always draws one cell per day, sale or
    not, so the structure check is the cell count: it separates a quiet county
    from a login page, an error page or a redesign that moved the markup.
    """
    html = html or ""
    return "CALDAYBOX" in html and html.count("CALNUM") >= MIN_CALENDAR_CELLS


def active_count(day: dict) -> int:
    return sum(e[1] for e in day["entries"])


def split_trailing_unit(street: str):
    """``"5300 NW 87 AVE 1406"`` -> ``("5300 NW 87 AVE", "1406")``.

    Grid streets are numbered ("NW 87 AVE", "SW 12 TER"), so a bare number on the
    end is ambiguous in general and only a unit when a street suffix or
    post-directional sits immediately in front of it. "5300 NW 87" stays whole
    (its last token follows a name, not a suffix) and so does "NW 87 AVE" (no
    house number). Conservative on purpose: a missed split ships the unit inside
    the street line, which a vendor still matches; a wrong split would rename a
    street.
    """
    s = re.sub(r"\s+", " ", (street or "").strip())
    tokens = s.split(" ")
    if len(tokens) < 4 or not re.fullmatch(r"\d+[A-Za-z]?", tokens[0]):
        return s, ""
    last, prev = tokens[-1], tokens[-2].lower().strip(".")
    # "1406", "C301", "14G", and the hyphenated building-unit form "3-14".
    if not re.fullmatch(r"[A-Za-z]?\d{1,5}[A-Za-z]?(?:-\d{1,5}[A-Za-z]?)?", last):
        return s, ""
    if prev in normalize._SUFFIX or prev in normalize._DIRECTIONAL:
        return " ".join(tokens[:-1]), last.upper()
    return s, ""


def add_grid_ordinal(street: str) -> str:
    """``"5300 NW 87 AVE"`` -> ``"5300 NW 87th AVE"``.

    Counties write numbered grid streets bare; USPS and SiftMap write the
    ordinal. Measured on Miami-Dade, 62 of 77 rows differed only by that suffix,
    and it is why only 12 matched SiftMap by plain address. A digit token is an
    ordinal only when a street suffix follows it directly and it is not the
    house number, so "5300 NW 87" and "NW 87" are left alone.
    """
    tokens = re.sub(r"\s+", " ", (street or "").strip()).split(" ")
    for i in range(1, len(tokens) - 1):
        if (re.fullmatch(r"\d+", tokens[i])
                and tokens[i + 1].lower().strip(".") in normalize._SUFFIX):
            n = int(tokens[i])
            suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
            tokens[i] = f"{tokens[i]}{suffix}"
    return " ".join(tokens)


def peel_trailing_zip(street: str, zip5: str):
    """``(street, zip5)`` with a ZIP the county appended to the street taken off.

    Escambia writes "3559 NOBLES ST 32514", sometimes with a city line that repeats
    the ZIP and sometimes with NO city line at all. Left alone it reads as a unit
    number ("# 32514") and the row ships without a ZIP. When the city line gave no
    ZIP, a trailing 5-digit token that starts 32-34 (Florida's range) and follows a
    street suffix or direction is the ZIP; a real unit is almost never five digits.
    """
    parts = (street or "").split()
    if len(parts) <= 2:
        return street, zip5
    last = parts[-1]
    if zip5 and last == zip5:
        return " ".join(parts[:-1]), zip5
    if (not zip5 and re.fullmatch(r"3[2-4]\d{3}", last)
            and (parts[-2].lower().strip(".") in normalize._SUFFIX
                 or parts[-2].lower().strip(".") in normalize._DIRECTIONAL)):
        return " ".join(parts[:-1]), last
    return street, zip5


def _add_months(first: date, n: int) -> date:
    idx = first.year * 12 + (first.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def _title_city(city: str) -> str:
    c = normalize.clean_text(city)
    return c.title() if c and c == c.upper() else c


# ── the firm ───────────────────────────────────────────────────────────


class RealAuction:
    """One county's RealAuction site(s), bound to a state spec and county list.

    ``hosts`` are the hostnames whose items are fetched in full. ``cross_check_host``
    (Miami-Dade only) is a host whose CALENDAR must equal the first host's.
    ``url_host`` pins the Notes URL to one host; by default each listing links to
    the sale-date page of the host it came from.
    """

    def __init__(self, spec, counties, *, county: str, hosts, cross_check_host: str = "",
                 url_host: str = "", default_type: str = ""):
        self.spec = spec
        self.state = spec.state.upper()
        self.counties = counties
        self.county = counties.canonical(county) or county
        self.hosts = tuple(hosts)
        if not self.hosts:
            raise ValueError(f"{spec.key}: a RealAuction county needs at least one host")
        self.cross_host = cross_check_host
        self.url_host = url_host
        # Ohio's sheriff-sale sites sell foreclosures only and carry no "Auction Type" row,
        # so the county says what it sells. Empty (Florida) keeps the row required.
        self.default_type = default_type.upper().replace(" ", "")

    @classmethod
    def for_county(cls, spec, counties, cfg: dict):
        """Bind from a row of ``states.fl.REALAUCTION``."""
        fc, td = cfg.get("fc_host", ""), cfg.get("td_host", "")
        if cfg.get("default_type"):
            return cls(spec, counties, county=cfg["county"], hosts=(cfg["host"],),
                       default_type=cfg["default_type"])
        if cfg.get("mirror"):
            return cls(spec, counties, county=cfg["county"], hosts=(fc,),
                       cross_check_host=td, url_host=td)
        hosts = tuple(dict.fromkeys(h for h in (fc, td) if h))
        return cls(spec, counties, county=cfg["county"], hosts=hosts)

    # ── urls ───────────────────────────────────────────────────────────

    @staticmethod
    def _base(host: str) -> str:
        return f"https://{host}/index.cfm"

    def preview_url(self, host: str, d: date) -> str:
        return (f"{self._base(host)}?zaction=AUCTION&Zmethod=PREVIEW"
                f"&AUCTIONDATE={d.strftime('%m/%d/%Y')}")

    # ── fetch ──────────────────────────────────────────────────────────

    def _get_calendar(self, ctx, host, first: date, seq: int, role: str):
        doc = ctx.http.get(
            self.spec.key, self._base(host), seq=seq,
            params={"zaction": "user", "zmethod": "calendar",
                    "selCalDate": "{ts '%s 00:00:00'}" % first.isoformat()},
        )
        if not calendar_ok(doc.text):
            raise SourceFetchError(
                f"{host} calendar for {first:%Y-%m} is not a calendar page "
                f"(no day cells); the site layout or access has changed")
        doc.request.update({"role": role, "host": host,
                            "calendar_month": first.isoformat()})
        return doc

    def _load_date(self, ctx, host: str, d: date, seq: int, declared: int):
        """Every Waiting page for one sale date. Returns ``(docs, item_id_set)``.

        Stops as soon as the calendar's declared count is met, which costs no
        confirmation request on a date that ends mid-page or exactly on a page
        boundary. If the site holds fewer than it declared, the repeated last
        page (no new ids) or a short page ends the loop instead, and the caller
        sees the shortfall.
        """
        key = self.spec.key
        # The LOAD call answers for the date this session last previewed.
        ctx.http.get(key, self._base(host), seq=0,
                     params={"zaction": "AUCTION", "Zmethod": "PREVIEW",
                             "AUCTIONDATE": d.strftime("%m/%d/%Y")})
        docs, seen, first_len = [], set(), None
        for page in range(1, ctx.max_pages + 1):
            doc = ctx.http.get(
                key, self._base(host), seq=seq + len(docs), kind="json",
                params={"zaction": "AUCTION", "Zmethod": "UPDATE", "FNC": "LOAD",
                        "AREA": "W", "PageDir": 0, "doR": 1,
                        "tx": int(time.time() * 1000), "bypassPage": page},
            )
            ids = item_ids(decode(load_payload(doc.text)["retHTML"]))
            new = [i for i in ids if i not in seen]
            if not new:
                break              # the site repeats its last page; that is the end
            seen.update(new)
            doc.request.update({"role": "items", "host": host,
                                "auction_date": d.isoformat(), "page": page})
            docs.append(doc)
            if len(seen) >= declared:
                break              # the calendar's own count is accounted for
            if first_len is None:
                first_len = len(ids)
            elif len(ids) < first_len:
                break              # a short page is the last page
        return docs, seen

    def fetch(self, ctx):
        key = self.spec.key
        docs, seq = [], 0

        for host_n, host in enumerate(self.hosts):
            calendar = {}
            start = ctx.window_start.replace(day=1)
            for i in range(MAX_MONTHS):
                first = _add_months(start, i)
                doc = self._get_calendar(ctx, host, first, seq, "calendar")
                docs.append(doc)
                seq += 1
                month = parse_calendar(doc.text)
                calendar.update(month)
                if host_n == 0 and self.cross_host:
                    docs.append(self._get_calendar(ctx, self.cross_host, first, seq, "cross_check"))
                    seq += 1
                # A month with no sale at all after the first means the clerk has
                # not scheduled that far out yet; stop rather than request more.
                if i >= 1 and not month:
                    break

            wanted = sorted(d for d, day in calendar.items()
                            if d >= ctx.window_start and active_count(day) > 0)
            logger.info("%s: %s has %d sale date(s) on/after %s",
                        key, host, len(wanted), ctx.window_start)

            for d in wanted:
                declared = active_count(calendar[d])
                day_docs, ids = self._load_date(ctx, host, d, seq, declared)
                if len(ids) != declared:
                    # A cancellation can land between the calendar and the day.
                    # One re-read distinguishes that from pagination that stopped
                    # early.
                    logger.warning("%s: %s %s read %d item(s), calendar says %d -- re-reading",
                                   key, host, d, len(ids), declared)
                    day_docs, ids = self._load_date(ctx, host, d, seq, declared)
                docs.extend(day_docs)
                seq += len(day_docs)
        return docs

    # ── parse (pure) ───────────────────────────────────────────────────

    def parse(self, docs, ctx) -> ParseOutcome:
        out = ParseOutcome(source=self.spec.key)
        if not docs:
            out.shape_errors.append("no documents fetched")
            return out

        primary, cross = {}, {}            # host -> {date: day}
        cal_docs = sorted((d for d in docs if d.request.get("role") in ("calendar", "cross_check")),
                          key=lambda d: d.seq)
        for doc in cal_docs:
            if not calendar_ok(doc.text):
                out.shape_errors.append(
                    f"{doc.request.get('host')} calendar {doc.request.get('calendar_month')} "
                    f"is not a laid-out calendar page")
                return out
            bucket = primary if doc.request["role"] == "calendar" else cross
            bucket.setdefault(doc.request.get("host", ""), {}).update(parse_calendar(doc.text))
        if not any(d.request.get("role") == "calendar" for d in cal_docs):
            out.shape_errors.append("no calendar document was fetched")
            return out

        if self.cross_host and cross.get(self.cross_host):
            diff = self._host_divergence(primary.get(self.hosts[0], {}),
                                         cross[self.cross_host], ctx)
            if diff:
                out.shape_errors.append(
                    f"{self.hosts[0]} and {self.cross_host} no longer agree ({diff}); "
                    f"they used to be one backend, so fetch both hosts' items")
                return out

        # Group item pages by (host, sale date); the same item can sit on two pages.
        items = {}                 # (host, item id) -> (date, doc, html fragment)
        for doc in sorted((d for d in docs if d.request.get("role") == "items"),
                          key=lambda d: (d.request.get("host", ""), d.request.get("auction_date", ""),
                                         d.request.get("page", 0))):
            try:
                html = decode(load_payload(doc.text)["retHTML"])
            except SourceFetchError as exc:
                out.shape_errors.append(f"{doc.request.get('auction_date')}: {exc}")
                return out
            host, sale = doc.request.get("host", ""), doc.request.get("auction_date", "")
            for item_id, frag in self._split_items(html):
                items.setdefault((host, item_id), (sale, doc, frag))

        # Completeness: each calendar's own count against what was read.
        per_date = {}
        for (host, _id), (sale, _doc, _frag) in items.items():
            per_date[(host, sale)] = per_date.get((host, sale), 0) + 1
        declared_total = 0
        for host, cal in primary.items():
            for d, day in sorted(cal.items()):
                active = active_count(day)
                if d < ctx.window_start or active == 0:
                    continue
                got = per_date.get((host, d.isoformat()), 0)
                declared_total += active
                if got < active:
                    out.shape_errors.append(
                        f"{host} {d}: calendar says {active} active, only {got} read -- "
                        f"pagination stopped early")
                elif got > active:
                    out.notes.append(f"{host} {d}: read {got} item(s) against {active} active "
                                     f"on the calendar (a cancellation likely landed mid-run)")
        if out.shape_errors:
            return out
        out.declared_total = declared_total or None

        parsed, labels = [], set()
        for (host, item_id), (sale, doc, frag) in items.items():
            fields, rows = self._fields(frag)
            if "auction type:" not in fields and self.default_type:
                fields["auction type:"] = self.default_type
            elif "auction type:" not in fields and fields.get("_layout") == "div":
                # That layout carries no type row; the host says what it sells.
                fields["auction type:"] = ("FORECLOSURE" if host.endswith("realforeclose.com")
                                           else "TAXDEED")
            labels.update(k for k, _v in rows if k)
            parsed.append((host, item_id, sale, doc, fields, rows))
        out.header_seen = sorted(labels)
        out.rows_seen = len(parsed)

        out.shape_errors.extend(self._check_shape(parsed))
        if out.shape_errors:
            return out

        times = {(h, d): day["time"] for h, cal in primary.items() for d, day in cal.items()}
        seen = set()
        for index, (host, item_id, sale, doc, fields, rows) in enumerate(parsed):
            listing, code, detail, route = self._to_listing(
                host, item_id, sale, doc, fields, rows, index, times)
            if listing is None:
                adapters.reject(out, code, detail, sha=doc.sha256, index=index,
                                raw={k: v for k, v in fields.items()})
                continue
            if route == "filtered":
                # Not through adapters.emit: every address-less item on a date
                # shares a blank street and would collapse into one duplicate.
                out.filtered.append(listing)
            elif route == "lookup":
                # Street-less but it has a parcel: SiftMap resolves it downstream.
                # Item ids are already unique, so the blank-street duplicate key
                # is not used here either.
                if listing.sale_date < ctx.window_start:
                    out.filtered.append(listing)
                else:
                    out.listings.append(listing)
            else:
                adapters.emit(out, listing, ctx, seen, sha=doc.sha256)

        pending = sum(1 for l in out.filtered if l.filter_reason.startswith("no address yet"))
        if pending:
            out.notes.append(
                f"{pending} item(s) are still case-number only: the clerk has not yet published "
                f"an address, and each ships the first day it appears")
        for host, cal in primary.items():
            host_docs = [d for d in cal_docs if d.request.get("role") == "calendar"
                         and d.request.get("host") == host]
            if len(host_docs) >= MAX_MONTHS and parse_calendar(host_docs[-1].text):
                out.notes.append(f"{host}: calendar fetch stopped at its {MAX_MONTHS}-month cap "
                                 f"while sales were still scheduled; raise MAX_MONTHS")
        return out

    # ── parse internals ────────────────────────────────────────────────

    @staticmethod
    def _split_items(html: str):
        # Ohio puts attributes before the id (<div tabindex="0"id="AITEM_57449" ...).
        parts = re.split(r'(?=<div[^>]*?id="AITEM_\d+")', html)
        for part in parts:
            m = re.match(r'<div[^>]*?id="AITEM_(\d+)"', part)
            if m:
                yield m.group(1), part

    @staticmethod
    def _fields(frag: str):
        """``({label: value}, [(label, value), ...])`` for one item.

        The row list keeps order because the address is TWO rows and the second
        has an empty label: position, not name, is what finds the city line.
        """
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(frag, "html.parser")
        rows = []
        for tr in soup.select("table.ad_tab tr"):
            # Florida's label cell is a <td>; Ohio's is a <th scope="row">.
            tds = tr.find_all(["td", "th"], recursive=False)
            if len(tds) != 2:
                continue
            rows.append((normalize.clean_text(tds[0].get_text(" ", strip=True)).lower(),
                         normalize.clean_text(tds[1].get_text(" ", strip=True))))
        layout = "table"
        if not rows:
            # Orange's foreclosure site (myorangeclerk.realforeclose.com) draws the same
            # fields as pairs of <div class="AD_LBL"> / <div class="AD_DTA"> inside a
            # <div class="ad_tab"> instead of table rows, and has no Auction Type row.
            tab = soup.select_one("div.ad_tab")
            if tab is not None:
                label = None
                for kid in tab.find_all("div", recursive=False):
                    classes = kid.get("class") or []
                    text = normalize.clean_text(kid.get_text(" ", strip=True))
                    if "AD_LBL" in classes:
                        label = text.lower()
                    elif "AD_DTA" in classes and label is not None:
                        rows.append((label, text))
                        label = None
                layout = "div"
        fields = {}
        for k, v in rows:
            if k and k not in fields:
                fields[k] = v
        link = soup.select_one(".ad_tab a[href*='folio=']")
        fields["_layout"] = layout
        fields["_folio"] = ""
        if link is not None:
            m = re.search(r"folio=([^&\"']*)", link.get("href", ""))
            fields["_folio"] = (m.group(1) if m else "").strip()
        return fields, rows

    @staticmethod
    def _address_values(rows):
        """The one or two values under "Property Address:" in row order."""
        for n, (k, v) in enumerate(rows):
            if k == "property address:":
                vals = [v] if v else []
                if n + 1 < len(rows) and rows[n + 1][0] == "" and rows[n + 1][1]:
                    vals.append(rows[n + 1][1])
                return vals
        return []

    @classmethod
    def _split_address(cls, rows):
        """``(street, city_line)``, either possibly empty.

        Two rows are street then "CITY, FL- 33194". One row is ambiguous: a tax
        deed on vacant land publishes only the city line ("MIAMI, FL- 33035"), a
        Hillsborough tax deed publishes only the street ("7710 GRAY MOSS LN"),
        and a bare road name ("PAPERCRAFT AVE") is a street with no number. So a
        lone value that ends in a ZIP is the city line; anything else is the
        street.
        """
        vals = cls._address_values(rows)
        if len(vals) >= 2:
            return vals[0], vals[-1]
        if len(vals) == 1:
            v = vals[0]
            if re.search(r",\s*(?:[A-Za-z]{2}\s*-?\s*)?\d{5}(?:-?\d{4})?\s*$", v) \
                    or re.fullmatch(r"[A-Za-z .'-]+,?\s*(?:[A-Za-z]{2}\s*-?\s*)?\d{5}(?:-?\d{4})?", v):
                return "", v
            return v, ""
        return "", ""

    @staticmethod
    def _parcel(fields: dict) -> str:
        for label in PARCEL_LABELS:
            if fields.get(label):
                return fields[label]
        return ""

    def _check_shape(self, parsed) -> list:
        errors = []
        n = len(parsed)
        if not n:
            return errors
        for label in REQUIRED_LABELS:
            missing = sum(1 for _h, _i, _s, _d, f, _r in parsed if label not in f)
            if missing > n * shape.VALUE_FAIL_THRESHOLD:
                errors.append(f"{missing} of {n} items have no {label!r} row")
        no_parcel_row = sum(1 for _h, _i, _s, _d, f, _r in parsed
                            if not any(l in f for l in PARCEL_LABELS))
        if no_parcel_row > n * shape.VALUE_FAIL_THRESHOLD:
            errors.append(f"{no_parcel_row} of {n} items have none of {PARCEL_LABELS}")
        flat = []
        for _h, _i, _s, _d, f, rows in parsed:
            _street, city_line = self._split_address(rows)
            flat.append({
                "auction type:": f.get("auction type:", "").upper().replace(" ", ""),
                "city line": city_line,
            })
        errors.extend(shape.check_values(flat, {
            "auction type:": shape.one_of(KNOWN_TYPES),
            "city line": lambda v: bool(_CITY_LINE_RE.match(v)),
        }))
        return errors

    def _host_divergence(self, primary, cross, ctx) -> str:
        def view(cal):
            return {d: (tuple(sorted((e[3], e[2]) for e in day["entries"])))
                    for d, day in cal.items() if d >= ctx.window_start}
        a, b = view(primary), view(cross)
        if a == b:
            return ""
        only_a = sorted(set(a) - set(b))[:3]
        only_b = sorted(set(b) - set(a))[:3]
        changed = sorted(d for d in set(a) & set(b) if a[d] != b[d])[:3]
        return (f"dates only on {self.hosts[0]}: {[str(d) for d in only_a]}, "
                f"only on {self.cross_host}: {[str(d) for d in only_b]}, "
                f"differing counts: {[str(d) for d in changed]}")

    def _to_listing(self, host, item_id, sale, doc, fields, rows, index, times):
        sale_date = normalize.parse_date(sale)
        if sale_date is None:
            return None, ("NO_SALE_DATE" if not sale else "UNPARSEABLE_DATE"), \
                f"item {item_id}: sale date {sale!r}", ""

        atype = fields.get("auction type:", "").upper().replace(" ", "")
        if atype not in KNOWN_TYPES:
            return None, "SHAPE_MISMATCH", f"item {item_id}: unknown auction type {atype!r}", ""

        vals = self._address_values(rows)
        street_raw, city_line = self._split_address(rows)
        line_unit, city_line = peel_unit_from_city_line(city_line)
        m = _CITY_LINE_RE.match(city_line) if city_line else None
        state = ((m.group("state") or "").upper()) if m else ""
        if state and state != self.state:
            return None, "WRONG_STATE", f"item {item_id}: address says {state!r}", ""
        zip5 = normalize.zip5(m.group("zip") or "") if m else ""

        folio = fields.get("_folio", "")
        parcel = self._parcel(fields)
        parcels_all = parcel
        if self.default_type:
            # Ohio lists parcels sold together as "43-005-14-16-011-000 & 012-000". The first is
            # the one SiftMap can be asked about; the full text stays in raw.
            parcel = re.split(r"\s*(?:&|;|,)\s*", parcel.strip(), maxsplit=1)[0].strip()
        if self.default_type:
            # Ohio: the minimum opening bid is the figure the site leads with.
            money = fields.get("opening bid:") or fields.get("final judgment amount:") or ""
        else:
            money = (fields.get("final judgment amount:") if atype == "FORECLOSURE"
                     else fields.get("opening bid:")) or ""

        street_raw, zip5 = peel_trailing_zip(street_raw, zip5)

        # Ohio appends the sheriff's sale id to the case number: "CV2025062593 (11313)".
        # The court's number is the part before it, and that is what a docket search takes.
        case_number = fields.get("case #:", "").strip()
        sale_id = ""
        if self.default_type:
            m_case = re.match(r"^(.*?)\s*\((\w+)\)\s*$", case_number)
            if m_case:
                case_number, sale_id = m_case.group(1).strip(), m_case.group(2)

        # No house number usually means land: a bare road name, "N/A", "UNASSIGNED",
        # house number 0, or a township-range legal description. It is not decided
        # here; the parcel is checked against SiftMap, so the county's street is
        # set aside.
        set_aside = street_raw
        no_number = bool(street_raw) and (
            not re.match(r"^\d", street_raw)
            or re.match(r"^0+\s", street_raw)
            or _LEGAL_DESC_RE.match(street_raw))
        if no_number:
            street_raw = ""

        street, unit = split_trailing_unit(street_raw)
        street, extra = normalize.extract_unit(street)
        unit = unit or extra or (line_unit if street else "")
        street = add_grid_ordinal(street)

        url_host = self.url_host or host
        listing = Listing(
            source=self.spec.key,
            snapshot_sha=doc.sha256,
            row_index=index,
            county=self.county,
            sale_date=sale_date,
            sale_date_raw=sale,
            street=street,
            unit=unit,
            city=_title_city(m.group("city")) if m else "",
            state=state or self.state,
            zip=zip5,
            case_number=case_number,
            opening_bid=normalize.parse_money(money),
            sale_time=times.get((host, sale_date), ""),
            place_of_sale=f"Online auction at {url_host}",
            sale_type="Tax Deed Sale" if atype == "TAXDEED" else "",
            listing_url=self.preview_url(url_host, sale_date),
            raw={"item_id": item_id, "auction_type": atype, "host": host, "parcel_id": parcel,
                 "folio": folio, "assessed_value": fields.get("assessed value:", ""),
                 "certificate": fields.get("certificate #:", ""),
                 "sale_id": sale_id, "parcels_all": parcels_all,
                 "appraised_value": fields.get("appraised value:", ""),
                 "case_status": fields.get("case status:", ""),
                 "judgment_or_opening_bid": money, "address_rows": vals,
                 "street_without_number": set_aside if no_number else ""},
        )
        apn_ok = bool(re.search(r"\d", parcel)) and "multiple" not in (folio + parcel).lower()

        if street and _GLUED_RE.match(street.split()[0]):
            listing.raw["review_reason"] = (
                f"the county's address looks malformed (house number run into the street "
                f"name): {street_raw!r}; check it against the parcel")

        if not street:
            if "multiple" in folio.lower() or "multiple" in parcel.lower():
                listing.filter_reason = "multiple parcels, no single street address to market"
                return listing, "", "", "filtered"
            if apn_ok:
                listing.raw["needs_apn_lookup"] = True
                return listing, "", "", "lookup"
            if city_line or no_number:
                listing.filter_reason = ("no street address and no parcel number to look up; "
                                         "likely vacant land")
            else:
                listing.filter_reason = ("no address yet: the clerk has not published a "
                                         "parcel or property address for this case")
            return listing, "", "", "filtered"
        return listing, "", "", "emit"
