"""Data model and the adapter contract for the foreclosure listing pipeline.

The load-bearing decision in this file is the split between ``fetch`` and
``parse``.

    fetch(ctx: FetchContext)  -> list[RawDoc]      touches the network
    parse(docs, ParseContext) -> ParseOutcome      touches nothing else

``ParseContext`` deliberately carries no session, no Scrapfly client and no
browser page, so a parser *cannot* reach the network even by accident. That is
what makes every parser replayable offline against saved bytes -- both in tests
and in production via ``run.py --replay <date>``, which re-parses yesterday's
snapshots with today's code. A parser that could fetch would quietly become
untestable the first time someone needed one more page.

Pagination is where this rule usually breaks. ``fetch`` may call pure helpers
in its own module (``_total_pages(html)``, ``_row_count(html)``); the reverse
is never allowed.
"""

from dataclasses import dataclass, field
from datetime import date

# ── Errors the runner understands ──────────────────────────────────────
# fetch() raises exactly these two. Everything else escaping a fetch is a bug
# in the adapter, and the runner reports it as such rather than swallowing it.


class SourceError(Exception):
    """Base for adapter fetch failures."""


class SourceBlocked(SourceError):
    """Anti-bot, captcha or egress refusal.

    Distinct from SourceFetchError because no retry fixes it -- the answer is
    a different IP or a solved gate, not another attempt. Maps to exit code 3.
    """


class SourceFetchError(SourceError):
    """Any other fetch failure: timeout, 5xx, malformed response."""


# ── Source registry ────────────────────────────────────────────────────


@dataclass(frozen=True)
class SourceSpec:
    """Everything the pipeline knows about one source before it runs.

    Mirrors the ``config.SavedSearch`` pattern: a small frozen dataclass in a
    list is how targets are enumerated in this codebase, and the reason for
    every number is written down next to it.
    """

    key: str                       # "halliday_watkins" -- filenames, CLI, ledger
    name: str                      # "Halliday, Watkins & Mann" -- for humans
    state: str                     # "AL"
    common_url: str                # Notes fallback when there is no per-listing URL
    transport: str = "http"        # "http" | "scrapfly" | "playwright"

    # Merge tiebreak. Higher wins when two sources carry equally complete rows.
    # Rank by how much of a real address the source publishes: a site that
    # ships street+city+state+zip outranks one that ships street+city.
    trust: int = 50

    # Row-count floors. A static floor catches a collapse; the runner also
    # compares against the trailing median of recent runs to catch slow decay
    # (a county quietly dropping out of a 299-row pull). 0 = not yet
    # calibrated, which suppresses the check and says so in the summary.
    expected_min_rows: int = 0
    expected_max_rows: int = 0

    # True when the site can filter by sale date server-side. Used only to
    # fetch fewer bytes -- never as the filter of record. The pipeline always
    # applies the lead window itself so exactly one place decides it.
    supports_server_date_filter: bool = False

    # True when "no rows at all" can be the honest answer: a small county that
    # simply has no sale scheduled. The doctrine is that a source returning
    # nothing has failed, so this is opt-in, and the adapter must itself prove
    # the page was read (the realauction calendar checks its day cells exist).
    may_be_empty: bool = False

    enabled: bool = True
    # Why a source is off. Reported in every run summary so an outstanding gap
    # (e.g. "awaiting DevTools capture") cannot be quietly forgotten.
    blocked_reason: str = ""
    notes: str = ""                # floor provenance, verification date, quirks

    @property
    def calibrated(self) -> bool:
        return self.expected_min_rows > 0


# ── Raw bytes ──────────────────────────────────────────────────────────


@dataclass
class RawDoc:
    """One fetched document, exactly as the server sent it.

    ``request`` carries enough to understand the call later without guessing:
    a Power BI semantic query or an ASP.NET ViewState POST is unreadable six
    months on if all you kept was the URL. Headers are stored redacted --
    snapshots live on disk in a repo checkout and must never hold a credential.
    """

    source_key: str
    kind: str                      # "html" | "json" | "text"
    url: str
    body: bytes
    sha256: str = ""
    http_status: int = 0
    transport: str = "http"        # which lane actually served it
    fetched_at: str = ""           # ISO 8601
    seq: int = 0                   # page order within this source's fetch
    request: dict = field(default_factory=dict)   # method, params, body, headers_redacted
    cost: float | None = None      # Scrapfly credits, when applicable

    @property
    def text(self) -> str:
        """Decoded body. Sites here are ASP.NET and WordPress; both lie about
        encoding often enough that strict decoding is not worth the crash."""
        return self.body.decode("utf-8", errors="replace")


# ── Listings and rejects ───────────────────────────────────────────────


@dataclass
class Listing:
    """One foreclosure sale, normalized.

    ``raw`` keeps the source's own column names verbatim. When a site changes
    its table two months from now, the raw dict plus the snapshot is what makes
    the diff readable.
    """

    source: str
    snapshot_sha: str = ""
    row_index: int = -1

    # Canonical fields
    county: str = ""
    sale_date: date | None = None
    sale_date_raw: str = ""
    street: str = ""
    unit: str = ""                 # kept separate: two condos share a street address
    city: str = ""
    state: str = ""
    zip: str = ""
    case_number: str = ""
    opening_bid: str = ""
    sale_time: str = ""
    place_of_sale: str = ""
    listing_url: str = ""          # per-listing page, when the site publishes one
    # What the sale IS, when it is not the default "Foreclosure Sale" (a county
    # clerk also sells tax deeds). Read by notes.build_note.
    sale_type: str = ""

    # Provenance
    raw: dict = field(default_factory=dict)
    smarty: dict = field(default_factory=dict)     # dpv_match_code, county_name, plus4, lat/lon
    # SiftMap's record for this listing's parcel (street, city, zip, structure
    # type), attached by siftmap_resolve when the parcel number matched.
    siftmap: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    # Why this listing was deliberately not shipped. Set when it goes into
    # ParseOutcome.filtered. Usually the date window, but a source can also
    # publish a sale it has already cancelled, which is read perfectly well
    # and still must not be marketed.
    filter_reason: str = ""

    @property
    def has_street(self) -> bool:
        return bool(self.street.strip())


@dataclass
class Reject:
    """A row that could not become a Listing.

    Every one of these is written to ``_rejects.csv``. A row is never dropped
    on the floor -- the accounting identity in the runner asserts that.
    """

    source: str
    reason_code: str               # see REASON_CODES
    detail: str = ""
    snapshot_sha: str = ""
    row_index: int = -1
    raw: dict = field(default_factory=dict)


# Closed set. A test asserts nothing outside it is ever emitted, so a typo in a
# reason string cannot create a category nobody is counting.
REASON_CODES = frozenset({
    "NO_STREET",
    "NO_SALE_DATE",
    "UNPARSEABLE_DATE",
    "WRONG_STATE",
    "SHAPE_MISMATCH",
    "DUP_WITHIN_SOURCE",
    "SMARTY_NO_MATCH",
    "COUNTY_MISMATCH",
})


@dataclass
class ParseOutcome:
    """What one source's parse produced.

    ``rows_seen`` counts every candidate row the parser looked at, before any
    judgement. The runner asserts

        rows_seen == len(listings) + len(rejects) + len(filtered)

    which is the mechanical form of "nothing is silently dropped".

    ``filtered`` is deliberately a separate bucket from ``rejects``. A row we
    read perfectly well and chose not to ship -- the sale is too soon, or the
    firm has already cancelled it -- is a *decision*, carrying its own reason.
    A ``reject`` is a row we could not read. Folding the two together would
    destroy the meaning of the reject rate, which is a shape-change alarm.
    """

    source: str
    rows_seen: int = 0
    header_seen: list = field(default_factory=list)
    listings: list = field(default_factory=list)   # list[Listing]
    rejects: list = field(default_factory=list)    # list[Reject]
    filtered: list = field(default_factory=list)   # list[Listing], out of date window
    shape_errors: list = field(default_factory=list)  # non-empty => the source fails
    declared_total: int | None = None              # when the site states its own count
    notes: list = field(default_factory=list)      # source-level warnings for the summary

    @property
    def balanced(self) -> bool:
        return self.rows_seen == len(self.listings) + len(self.rejects) + len(self.filtered)


# ── Contexts handed to adapters ────────────────────────────────────────


@dataclass
class FetchContext:
    """Everything an adapter may use to reach the network."""

    state: str
    run_date: str                  # YYYY-MM-DD, business timezone
    window_start: date             # today + lead days; the earliest sale we want
    snapshot_dir: object = None    # pathlib.Path
    http: object = None            # transports.HttpTransport
    scrapfly: object = None        # transports.ScrapflyTransport | None
    playwright: object = None      # transports.PlaywrightFactory | None
    max_pages: int = 50            # runaway guard on every pagination loop
    logger: object = None


@dataclass(frozen=True)
class ParseContext:
    """Everything a parser may use. Note what is absent: no transports.

    Frozen and deliberately tiny. If a parser ever needs something else, that
    is the moment to ask whether the work belongs in fetch instead.
    """

    state: str
    run_date: str
    window_start: date


# ── Run results ────────────────────────────────────────────────────────


@dataclass
class SourceResult:
    """Per-source outcome. Shaped after ``ftm_runner.StageResult`` so the two
    read the same way in a summary."""

    key: str
    name: str = ""
    status: str = "skipped"        # ok | failed | empty | blocked | skipped
    detail: str = ""
    rows_seen: int = 0
    listings: int = 0
    rejects: int = 0
    filtered: int = 0
    new_listings: int = 0
    seconds: float = 0.0
    csv_path: str = ""
    warnings: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        # A deliberately disabled source is not a failure -- but it is still
        # reported on every run, so a known gap stays visible.
        return self.status in ("ok", "skipped")


@dataclass
class RunResult:
    """Whole-run outcome and the exit code that follows from it."""

    state: str = ""
    run_date: str = ""
    started: str = ""
    finished: str = ""
    out_dir: str = ""
    sources: list = field(default_factory=list)    # list[SourceResult]
    integrity_errors: list = field(default_factory=list)
    config_error: str = ""
    # Counts for the combined skip-trace file: how many properties were new,
    # already known, rescheduled, merged across sources, or held for review.
    # Reported on every run so "0 new" always arrives with the context that
    # distinguishes a quiet fortnight from a dead pipeline.
    deliverable: dict = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return any(not s.ok for s in self.sources)

    @property
    def blocked(self) -> bool:
        return any(s.status == "blocked" for s in self.sources)

    @property
    def complete(self) -> bool:
        return not self.failed and not self.integrity_errors and not self.config_error

    def exit_code(self) -> int:
        """0 ok / 1 a source failed / 2 misconfigured / 3 blocked / 4 integrity.

        Precedence is 2 > 4 > 3 > 1 > 0. Misconfiguration outranks everything
        because nothing ran. Integrity outranks blocked because a wrong output
        file is more dangerous than a missing one: a blocked source is visibly
        absent, a corrupted CSV gets skip-traced.
        """
        if self.config_error:
            return 2
        if self.integrity_errors:
            return 4
        if self.blocked:
            return 3
        if self.failed:
            return 1
        return 0
