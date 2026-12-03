"""LOGS Legal Group LLP -- per-state foreclosure sales report.

The page at logs.com carries no rows at all; the data lives inside an embedded
**public Power BI report**, one report per state (``al-sales-report.html``,
``tn-sales-report.html``), each querying an entity named
``web Upcoming Sales Report <ST>``. Once the resource key is read off the embed
link, the report answers an ordinary REST query and returns clean typed JSON.
See ``powerbi.py`` for the discovery chain and the response decoding.

Three findings from building it, each of which changes what ends up in the CSV:

**The report's own table shows a rolling ten-day window.** Its visual carries a
``Where`` between today and today+9, which is why the Alabama report looks like
a 13-row report. Querying the entity directly with no filter returns all of it
(151 AL rows, 138 TN). The publisher's display choice is not our date filter.

**The visual hides columns the dataset has**, including ``CASE_COURT_NUMB``,
``STATUS_NAME`` and ``SALE_RESULTS``. Those are selected here even though no
human sees them on the site, because a cancelled sale must not be marketed.

**SALE_DATE is prose and SALES_DATE is stale.** The typed ``SALES_DATE`` column
holds the ORIGINAL date; when a sale moves, the new date appears only in the
text of ``SALE_DATE`` -- "10/15/26 Postponed Until 12/03". Trusting the typed
column would put a foreclosure's old date in front of a seller and, worse, a
sale genuinely happening in December would read as October. The effective date
is therefore parsed out of the prose, with the year inferred forward from the
original, and the two are cross-checked.

Sales marked cancelled are read cleanly and deliberately not shipped. They land
in ``_filtered.csv`` with their reason so a human can see them, because "the
sale is off" and "we could not read the row" are different facts.

**The logs.com pages have been behind a Cloudflare managed challenge since
2026-09-28**, while the Microsoft-hosted report stays public. The page was only
ever where the key was read, so every live fetch saves the key and a blocked
page falls back to it; ``run.py --refresh-powerbi`` re-reads it with a real
browser when the report is republished.
"""

import json
import logging
import re
from datetime import date

from foreclosure_listings import adapters, normalize, powerbi, shape
from foreclosure_listings.models import (
    Listing, ParseOutcome, SourceBlocked, SourceFetchError,
)

logger = logging.getLogger(__name__)

COLUMNS = [
    "COUNTY_NAME", "SALE_DATE", "SALES_DATE", "FULL_ADDRESS", "BID_AMNT",
    "SALE_TIME", "CASE_COURT_NUMB", "STATUS_NAME", "SALE_RESULTS",
    "CASE_TYPE_NAME",
]

# "10/15/26 Postponed Until 12/03" / "02/05/26 Cancelled Until 08/06" /
# "09/22/26 Cancelled". The first version required "Until" and read the bare
# form as unparseable prose. Harmless in practice, since SALE_RESULTS still
# filtered those rows as cancelled, but each one carried a false "could not read
# the sale date" warning (6 AL rows on 2026-10-02, 4 TN rows on 2026-10-03).
_MOVED_RE = re.compile(
    r"^\s*(\d{1,2}/\d{1,2}/\d{2,4})\s*(?:(Postponed|Cancelled|Continued)"
    r"(?:\s+Until\s+(\d{1,2}/\d{1,2}(?:/\d{2,4})?))?)?\s*$", re.I)

CANCELLED_RESULTS = {"cancelled", "canceled"}


def page_url(state: str) -> str:
    return f"https://www.logs.com/{state.lower()}-sales-report.html"


def embed_cache_path():
    from foreclosure_listings import writers
    return writers.STATE_ROOT / "powerbi_embeds.json"


def effective_date(text: str, typed: date):
    """``(sale_date, moved_kind, warning)`` from the prose + the typed column.

    The prose wins when it names a new date, because the typed column keeps the
    original. The new date carries no year, so it is inferred forward from the
    original -- a sale moved from December lands in January, not eleven months
    backwards.
    """
    raw = normalize.clean_text(text)
    m = _MOVED_RE.match(raw)
    if not m:
        # Unrecognised prose: fall back to the typed column rather than guess,
        # and say so, since an unreadable date is how a wrong one gets shipped.
        return typed, "", (f"could not read the sale date text {raw!r}" if raw else "")

    original = normalize.parse_date(m.group(1))
    kind = (m.group(2) or "").lower()
    moved_raw = m.group(3)

    warning = ""
    if original and typed and original != typed:
        warning = (f"the site's typed sale date ({typed}) disagrees with its own "
                   f"text ({original})")

    base = original or typed
    if not moved_raw:
        return base, kind, warning

    parts = moved_raw.split("/")
    if len(parts) == 2 and base:
        month, day = int(parts[0]), int(parts[1])
        try:
            moved = date(base.year, month, day)
        except ValueError:
            return base, kind, warning or f"unreadable new date {moved_raw!r}"
        if moved < base:
            moved = date(base.year + 1, month, day)
    else:
        moved = normalize.parse_date(moved_raw)

    return (moved or base), kind, warning


class LogsLegal:
    """Bound to one state's spec and county list.

    A report built on a different column set is a subclass overriding
    ``columns``, ``_read`` and, if its addresses need it, ``_clean_address``.
    """

    columns = COLUMNS
    # Statuses meaning the sale is not going ahead even when the date text
    # does not say "Cancelled".
    dead_statuses = frozenset()

    def __init__(self, spec, counties):
        self.spec = spec
        self.state = spec.state.upper()
        self.counties = counties
        self.page_url = page_url(self.state)
        self.validators = {
            "COUNTY_NAME": counties.is_county,
            "FULL_ADDRESS": shape.looks_like_street,
        }

    def refresh_embed(self, run_date: str, *, embed_cache=None) -> str:
        """Re-read the report key with a visible browser and cache it."""
        cache = embed_cache if embed_cache is not None else embed_cache_path()
        key, embed_url = powerbi.read_embed_with_browser(self.page_url)
        powerbi.save_embed(cache, f"{self.state}/{self.spec.key}", key, embed_url, run_date)
        return key

    # ── fetch ──────────────────────────────────────────────────────────

    def fetch(self, ctx, *, embed_cache=None):
        # The logs.com page only ever supplied the embed link; the rows come
        # from Microsoft's public report. A blocked page falls back to the last
        # key read off a live fetch (or a --refresh-powerbi browser visit). The
        # docs returned then carry no page, and parse() says so in the summary.
        key_name = self.spec.key
        cache = embed_cache if embed_cache is not None else embed_cache_path()
        cache_key = f"{ctx.state}/{key_name}"
        docs, fallback = [], None
        try:
            page = ctx.http.get(key_name, self.page_url, seq=0, kind="html")
            key, embed_url = powerbi.embed_key(page.text)
            docs.append(page)
            powerbi.save_embed(cache, cache_key, key, embed_url, ctx.run_date)
        except SourceBlocked as exc:
            cached = powerbi.load_embed(cache, cache_key)
            if cached is None:
                raise SourceBlocked(
                    f"{exc}; no Power BI key is cached for {cache_key} -- run "
                    f"`run.py --state {self.state} --refresh-powerbi` once"
                ) from exc
            key, embed_url = cached["key"], cached["embed_url"]
            fallback = {"seen_on": cached.get("seen_on", "?"), "reason": str(exc)}
            logger.warning("%s: %s; using the Power BI key cached on %s",
                           key_name, exc, fallback["seen_on"])

        embed = ctx.http.get(key_name, embed_url, seq=1, kind="html")
        hosts = powerbi.cluster_candidates(embed.text)

        headers = {"X-PowerBI-ResourceKey": key}
        model = None
        last = ""
        for host in hosts:
            try:
                model = ctx.http.get(
                    key_name,
                    f"{host}/public/reports/{key}/modelsAndExploration"
                    "?preferReadOnlySession=true",
                    seq=2, kind="json", headers=headers,
                )
                cluster = host
                break
            except Exception as exc:
                last = f"{host}: {exc}"
                logger.debug("cluster candidate rejected: %s", last)
        else:
            if fallback:
                raise SourceBlocked(
                    f"{fallback['reason']}, and the Power BI key cached on "
                    f"{fallback['seen_on']} no longer answers (last: {last}) -- the "
                    f"report was probably republished; run "
                    f"`run.py --state {self.state} --refresh-powerbi` to read the new key"
                )
            raise SourceFetchError(f"no Power BI cluster host answered; last was {last}")

        exploration = json.loads(model.text)
        model_ids = [m.get("id") for m in exploration.get("models", []) if m.get("id")]
        entity = powerbi.find_entity(exploration, self.state)
        logger.info("%s: entity %r on model %s via %s",
                    key_name, entity, model_ids[:1], cluster)

        body = powerbi.build_query(entity, self.columns,
                                   model_id=model_ids[0] if model_ids else None)
        data = ctx.http.post(
            key_name, f"{cluster}/public/reports/querydata?synchronous=true",
            json_body=body, seq=3, kind="json",
            headers={**headers, "Content-Type": "application/json;charset=UTF-8"},
        )
        data.request["entity"] = entity
        data.request["cluster"] = cluster
        data.request["result_page"] = 1
        if fallback:
            data.request["embed_from_cache"] = fallback
        return docs + [embed, model, data]

    # ── parse (pure) ───────────────────────────────────────────────────

    def parse(self, docs, ctx) -> ParseOutcome:
        out = ParseOutcome(source=self.spec.key)
        data_doc = next((d for d in docs if d.request.get("result_page")), None)
        if data_doc is None:
            out.shape_errors.append("no query response was fetched")
            return out

        try:
            names, rows, complete = powerbi.decode_dsr(json.loads(data_doc.text))
        except (powerbi.PowerBIError, ValueError) as exc:
            out.shape_errors.append(str(exc))
            return out

        out.header_seen = list(names)
        if list(names) != list(self.columns):
            out.shape_errors.append(
                f"the report returned different columns than were asked for: "
                f"got {list(names)}, wanted {list(self.columns)}"
            )
            return out
        if not complete:
            out.shape_errors.append(
                "Power BI reported the result set as incomplete, so rows are missing"
            )
            return out

        cached = data_doc.request.get("embed_from_cache")
        if cached:
            out.notes.append(
                f"logs.com page blocked ({cached.get('reason')}); read the report "
                f"with the Power BI key cached on {cached.get('seen_on')}"
            )

        out.rows_seen = len(rows)
        out.declared_total = len(rows)

        dicts = [dict(zip(names, r)) for r in rows]
        out.shape_errors.extend(shape.check_values(dicts, self.validators))
        if out.shape_errors:
            return out

        # This dataset carries one row per SCHEDULING EVENT, not one per sale,
        # so a postponed sale arrives as both its superseded record and its
        # current one and the two collapse to a single listing. Which of the
        # pair survives is not cosmetic: the superseded record can carry a
        # stale "Cancelled" that the current record contradicts, and keeping it
        # would drop a live sale. So every listing is built first and the
        # authoritative ones are offered to the deduper first -- a clean record
        # outranks a postponed one, which outranks a cancelled one.
        built = []
        for i, row in enumerate(dicts):
            listing, code, detail = self._to_listing(row, data_doc.sha256, i)
            if listing is None:
                adapters.reject(out, code, detail, sha=data_doc.sha256, index=i, raw=row)
                continue
            built.append(listing)

        built.sort(key=lambda l: (bool(l.filter_reason), len(l.warnings), l.row_index))

        seen = set()
        for listing in built:
            adapters.emit(out, listing, ctx, seen, sha=data_doc.sha256)

        return out

    def _read(self, row: dict) -> dict:
        """The report's columns under the names ``_to_listing`` works in."""
        return {
            "typed": powerbi.epoch_ms_to_date(row.get("SALES_DATE")),
            "sale_text": row.get("SALE_DATE") or "",
            "address": row.get("FULL_ADDRESS") or "",
            "results": row.get("SALE_RESULTS") or "",
            "status": row.get("STATUS_NAME") or "",
            "county": row.get("COUNTY_NAME") or "",
            "case": row.get("CASE_COURT_NUMB") or "",
            "bid": str(row.get("BID_AMNT") or ""),
            "time": row.get("SALE_TIME"),
        }

    def _clean_address(self, address: str) -> str:
        return address

    def _to_listing(self, row: dict, sha: str, index: int):
        r = self._read(row)
        sale_date, kind, warning = effective_date(r["sale_text"], r["typed"])
        if sale_date is None:
            return None, "NO_SALE_DATE", f"no usable date in {r['sale_text']!r}"

        address = self._clean_address(normalize.clean_text(r["address"]))
        street, city, state, zipcode = normalize.split_address_block(address)
        street, unit = normalize.extract_unit(street)
        if not street:
            return None, "NO_STREET", f"no street in {address!r}"
        if state and state != self.state:
            return None, "WRONG_STATE", f"address resolves to {state!r}"

        results = r["results"].strip().lower()
        status = normalize.clean_text(r["status"])

        reason = ""
        if results in CANCELLED_RESULTS or kind == "cancelled":
            reason = "the firm has marked this sale cancelled"
        elif status.upper() in self.dead_statuses:
            reason = f"the firm lists this sale as {status}"

        warnings = [w for w in (warning,) if w]
        if kind == "postponed":
            warnings.append("postponed; the new date was read from the site's own text")
        if status and status.upper() != "ACTIVE":
            warnings.append(f"the firm lists this sale as {status}")

        county = r["county"]
        return Listing(
            source=self.spec.key,
            snapshot_sha=sha,
            row_index=index,
            county=self.counties.canonical(county) or normalize.clean_text(county),
            sale_date=sale_date,
            sale_date_raw=normalize.clean_text(r["sale_text"]),
            street=street,
            unit=unit,
            city=city,
            state=state or self.state,
            zip=zipcode,
            case_number=normalize.clean_text(r["case"]),
            opening_bid=normalize.parse_money(r["bid"]),
            sale_time=powerbi.epoch_ms_to_clock(r["time"]),
            listing_url="",
            raw={k: (str(v) if v is not None else "") for k, v in row.items()},
            warnings=warnings,
            filter_reason=reason,
        ), "", ""


# ── the Massachusetts report ───────────────────────────────────────────

SALES_REPORT_COLUMNS = [
    "COUNTY_NAME", "Sale Date", "SALE_DATE", "ORIGINAL_SALE_DATE",
    "FULL_ADDRESS", "SALE_TIME", "CASE_FILE_NUMB", "STATUS_NAME",
    "AUCTIONEER", "CASE_TYPE_NAME",
]

_AKA_RE = re.compile(r"\s+a/?k/?a\b[^,]*", re.I)
_PAREN_RE = re.compile(r"\s*\([^)]*\)")


class LogsLegalSalesReport(LogsLegal):
    """The Massachusetts report: same Power BI design, a different dataset.

    Measured 2026-10-13 against the live MA report; every difference from the
    AL/TN "Upcoming Sales Report" changes what is read:

    - The entity is named ``web Sales Report ME`` although the page, its
      section and every address are Massachusetts. It is the report's only
      entity, so ``find_entity`` falls back to it; the per-row state check is
      what would catch it ever carrying Maine rows.
    - ``SALE_DATE`` is the typed CURRENT date and ``ORIGINAL_SALE_DATE`` the
      first one -- the reverse of AL/TN, where the typed column is the stale
      one. The prose lives in a column literally named ``Sale Date``.
    - There is no ``SALE_RESULTS``, ``BID_AMNT`` or court number; the case
      identifier is ``CASE_FILE_NUMB``.
    - Statuses are ACTIVE, DELAYED (postponed, still live), ON HOLD and ON
      TERMINAL HOLD. Every hold row seen also says "Cancelled" in its date
      text; a terminal hold is treated as dead even if it ever stops saying so.
    - Addresses chain alternate unit names ("Unit No. 9 aka Unit No. 4-9") and
      qualify the city with its town ("Hyde Park (Boston)"). The first unit
      name and the city outside the parentheses are kept.
    """

    columns = SALES_REPORT_COLUMNS
    dead_statuses = frozenset({"ON TERMINAL HOLD"})

    def _read(self, row: dict) -> dict:
        return {
            "typed": powerbi.epoch_ms_to_date(row.get("SALE_DATE")),
            "sale_text": row.get("Sale Date") or "",
            "address": row.get("FULL_ADDRESS") or "",
            "results": "",
            "status": row.get("STATUS_NAME") or "",
            "county": row.get("COUNTY_NAME") or "",
            "case": row.get("CASE_FILE_NUMB") or "",
            "bid": "",
            "time": row.get("SALE_TIME"),
        }

    def _clean_address(self, address: str) -> str:
        return _PAREN_RE.sub("", _AKA_RE.sub("", address))


# ── the Illinois report ────────────────────────────────────────────────

ILLINOIS_COLUMNS = [
    "COUNTY_NAME", "SALE_DATE", "SALE_TIME", "CASE_COURT_NUMBER", "FULL_ADDRESS",
    "OPT_FIELD_10", "STATUS_NAME", "CASE_TYPE_NAME",
]


class LogsLegalUpcomingIL(LogsLegal):
    """The Illinois report (entity ``web Upcoming Sales Report ILD``), measured 2026-12-03.

    A third column set. It has no ``SALES_DATE``, ``BID_AMNT``, ``SALE_RESULTS`` or
    ``ORIGINAL_SALE_DATE`` (each probed and refused with CouldNotResolveSemanticQueryDefinition),
    so ``SALE_DATE`` is the only date and is the typed epoch value rather than prose: there is no
    postponement text to parse. ``OPT_FIELD_10`` is where the sale is held ("auction.com",
    "The Judicial Sales Corporation, ...", a courthouse). The case identifier is
    ``CASE_COURT_NUMBER``. The address spells the state out ("Belvidere, Illinois 61008").
    All 40 rows on 2026-12-03 were ACTIVE; a status that says cancelled, or a terminal hold, is
    filtered, and any other non-ACTIVE status ships with a warning like the other reports.
    """

    columns = ILLINOIS_COLUMNS
    dead_statuses = frozenset({"CANCELLED", "CANCELED", "ON TERMINAL HOLD"})

    def _read(self, row: dict) -> dict:
        return {
            "typed": powerbi.epoch_ms_to_date(row.get("SALE_DATE")),
            "sale_text": "",
            "address": row.get("FULL_ADDRESS") or "",
            "results": "",
            "status": row.get("STATUS_NAME") or "",
            "county": row.get("COUNTY_NAME") or "",
            "case": row.get("CASE_COURT_NUMBER") or "",
            "bid": "",
            "time": row.get("SALE_TIME"),
        }
