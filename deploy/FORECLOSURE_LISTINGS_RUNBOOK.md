# Foreclosure Listings Runbook

Pull foreclosure sale listings for a state from every firm that publishes them,
and produce one skip-trace-ready CSV of properties never seen before.

Alabama and Tennessee are live. The pipeline is state-agnostic; adding a state
is adding a folder under `src/foreclosure_listings/states/`.

## The one thing to understand first

**A run that finishes without producing data has failed.** Every check in this
system exists because the alternative -- a green run that quietly ships nothing,
or ships the same rows shifted one column to the left -- is the expensive
failure. A source that returns zero rows is a failure, not a quiet day. A table
whose columns moved fails the source rather than producing plausible wrong rows.
Every row that is not shipped is written to a file that says why.

So: **read `_SUMMARY.txt` after every run.** It is two screens and it tells you
what happened.

## Running it

```powershell
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --doctor
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --state AL
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --state TN
```

| Flag | What it does |
|---|---|
| `--state AL` | which state pack to run (default AL) |
| `--sources a,b` | only these sources; default is every enabled one |
| `--lead-days 7` | keep sales at least this many days out, no end date |
| `--dry-run` | fetch and parse, print the summary, write no CSVs |
| `--replay 2026-09-22` | re-parse that run's saved bytes, no network |
| `--reemit-rescheduled` | also ship properties whose sale date moved |
| `--proxy` | route fetches through the configured proxy |
| `--refresh-powerbi` | open a visible browser to re-read the LOGS Power BI key (see below) |
| `--doctor` | check wiring, scrape nothing; add `--state TN` to check Tennessee |

A full Alabama run takes about 90 seconds, Tennessee about two minutes.

## Exit codes

| Code | Meaning | What to do |
|---|---|---|
| 0 | every enabled source ran and produced data | nothing |
| 1 | a source failed or came back empty | read the "Not ok" block; other sources still wrote their CSVs |
| 2 | misconfiguration, nothing ran | run `--doctor` |
| 3 | blocked by anti-bot or egress | retrying will not help; try `--proxy` |
| 4 | **integrity failure** | **do not upload the file**; the row accounting or the CSV self-check failed |

Precedence is 2 > 4 > 3 > 1 > 0. Integrity outranks blocked on purpose: a
blocked source is visibly absent, a corrupted CSV gets skip traced.

## What a run writes

```
output/foreclosure_listings/
  _state/                       ledger, Smarty cache, snapshots -- survives runs
  Alabama/                      (Tennessee/ has the same layout)
    runs_index.csv              one line per run, ever
    Alabama New Listings <date>/
      _SUMMARY.txt              read this first
      alabama_skiptrace_<date>.csv    THE DELIVERABLE -- new properties only
      <source>.csv              the full current pull, per source
      _needs_review.csv         read fine, missing a ZIP or county
      _rejects.csv              could not be read, with the reason
      _filtered.csv             read fine, deliberately not shipped (too soon, cancelled)
      _updates.csv              known properties whose sale date moved
      _suppressed.csv           what the ledger held back, and why
      _merge_map.csv            which sources contributed to each merged row
      run_manifest.json         the same, machine-readable
```

An incomplete run gets ` _INCOMPLETE` appended to its folder name, so a partial
pull is obvious without opening anything.

**Everything lands under `output/`, which is the only reliably gitignored
location in this repo, and this repo is public.** Do not move generated data
anywhere else.

## The deliverable

`alabama_skiptrace_<date>.csv`, exactly six columns:

```
Notes, Property Street, Property City, Property State, Property Zip Code, Foreclosure Case Number
```

`Notes` reads:

```
Jefferson County, AL Foreclosure Sale 11-20-2026, Auction URL xome.com/auctions/805-Lance-Blvd-...
```

It holds **only properties never shipped before**. A property already sent, or
one whose sale was merely postponed, is not re-sent: the owner has not changed,
so the contact was already bought. Postponements appear in `_updates.csv` with
their new date.

The file is re-read after writing and checked before the run reports success --
six columns in order, every row with a street, city, `AL` and a five-digit ZIP,
and a Notes line in the agreed form. A failure there is exit 4.

## The sources

### Alabama

| Source | Transport | Rows (2026-09-22) | Notes |
|---|---|---|---|
| Tiffany & Bosco | requests | 322 | ViewState POST + ListView pager |
| LOGS Legal | requests | 151 | embedded Power BI, queried over REST; logs.com page is Cloudflare-challenged since 2026-09-28, so the key comes from `_state/powerbi_embeds.json` |
| Foreclosure Hotline | requests | 130 | column-major cells; also serves GA, IL, MS, TX |
| Aldridge Pite | **playwright** | 111 | Sucuri JS challenge + client-side DataTable |
| Halliday Watkins | requests | 55 | static table; no state, no ZIP |
| Brock & Scott | requests | 34 | WordPress, declares its own total |
| ServiceLink | — | — | **needs a DevTools capture of its listings XHR** |
| AL Public Notices | — | — | not built; needs Playwright and possibly 2Captcha |

Six of eight need nothing but `requests`. Every disabled source is reported in
every run summary, so an outstanding gap cannot be forgotten.

### Tennessee

| Source | Transport | Rows (2026-10-03) | Notes |
|---|---|---|---|
| Better Choice Notices | requests | 403 notices | public JSON API; an aggregator (5 firms are 98% of it); a third have no city or ZIP |
| Internet Postings | requests | 200 | ASP.NET; terms checkbox + State postbacks; AR/TN site |
| LOGS Legal | requests | 138 | same Power BI design as AL, its own report and key |
| Nationwide Posting | requests | 120 | `POST /Public/getAuctions` returns JSON |
| ServiceLink | requests | 110-128 | same API as AL; over the 100-row cap, so the date-window partition runs |
| RAS Crane | requests | 84 | ASP.NET + Telerik grid; disclaimer postback; legacy TLS ciphers (see below) |
| Brock & Scott | requests | 36 | same site as AL |
| Anchor Posting | requests | 26 | wpDataTables, every row in the HTML |
| Altisource | — | — | **off: needs a registered account, captcha on every login** |

No Tennessee source needs a browser for a scheduled run. The first live run
(2026-10-03) read 950 listings that merged to 760 properties and shipped 739
new ones; 20 were held for review, almost all Better Choice rows with a bare
street that Smarty could not place without a city.

**Better Choice overlaps the firm sources on purpose.** It posts notices for
Rubin Lublin, RAS, LOGS, Aldridge Pite and Brock & Scott, so most of its rows
are houses another source also publishes. The cross-source merge collapses
them (184 merges on the first run) and borrows the firm's full address, which
is how most of its city-less rows still ship.

**RAS Crane looks blocked and is not.** Python's `requests` is reset during the
TLS handshake (WinError 10054) because the server only speaks static-RSA TLS
1.2 cipher suites that Python's defaults leave out; curl gets straight in. The
adapter adds those two suites back for that one host. If RAS ever starts
failing with a connection reset, check this before suspecting an IP block.

**Brock & Scott, ServiceLink and LOGS are shared code.** Their logic lives once
in `src/foreclosure_listings/firms/`; each state's `sources/<key>.py` just binds
it to that state. A fix there lands in both states at once.

## Credentials

None are required to run. All are optional and degrade rather than fail.

| Variable | Effect if missing |
|---|---|
| `SMARTY_AUTH_ID` / `SMARTY_AUTH_TOKEN` | rows whose source publishes no ZIP or county are held in `_needs_review.csv` instead of shipping. Today that is Halliday's ~48 rows |
| `SCRAPFLY_KEY` | no escalation lane if an HTTP source starts being gated |
| `SIFTSTACK_PROXY_URL` | `--proxy` does nothing |

## LOGS and the Power BI key

logs.com puts every page behind a Cloudflare challenge, but the Power BI report
holding the data is hosted by Microsoft and stays public. The page was only ever
needed to read the report's key, so the key is cached in
`_state/powerbi_embeds.json` per state and a blocked page falls back to it. The
summary then says `logs.com page blocked ... key cached on <date>`, which is
normal.

If LOGS republishes a report, the old key stops answering and the source fails
with "the Power BI key cached on ... no longer answers". Fix it with:

```powershell
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --state TN --refresh-powerbi
```

This opens a real Chrome window for a few seconds. A headless browser never gets
past the challenge; a visible one clears it by itself. It needs a desktop
session, so it is an operator step, never part of a scheduled run.

## When something breaks

**"the site declared N rows but only M were collected"** — pagination stopped
early. The source's own counter disagrees with what was collected. Do not
upload; the tail of the list is missing.

**"column inserted at index N"** or **"cells failed their value check"** — the
site changed its table. The snapshot for that run is on disk under
`_state/snapshots/`; diff it against the previous run's to see what moved, then
fix the adapter's `EXPECTED_HEADER`. `--replay <date>` re-parses saved bytes
with no network, which is the fast loop for this.

**"row accounting did not balance"** — a row was neither kept, rejected nor
filtered. That is a bug in the adapter, not in the site. Exit 4.

**"N rows is X% of the recent median"** — the source is decaying. Check whether
a county dropped out of the pull.

**Zero new listings** — normal on a quiet day, and the summary always says so
in context (`0 new, 628 already known`). A genuinely dead feed shows zero
*rows*, not zero new.

## Adding a state

1. `src/foreclosure_listings/states/<st>/__init__.py` with a `SOURCES` list.
2. `states/<st>/counties.py`: the county list wrapped in a `CountyIndex`.
3. `states/<st>/sources/<key>.py` per source, each exposing `SPEC`, `fetch` and
   `parse`. For Brock & Scott, ServiceLink or LOGS, copy the Tennessee wrapper
   (about ten lines); the logic is already in `firms/`.
4. Add the state name to `writers.STATE_NAMES`.
5. For LOGS, seed the key once with `--state <ST> --refresh-powerbi`.

Other adapters that are close to reusable: Foreclosure Hotline's dropdown offers
Georgia, Illinois, Mississippi and Texas; Aldridge Pite is state-parameterized
in its URL; Better Choice's API covers 38 states by `stateId`; Internet Postings
and Nationwide Posting also serve Arkansas.

Register every source from the start, disabled with a `blocked_reason`, so the
work still outstanding is visible on every run.

## Calibrating the floors

`expected_min_rows` on each source is currently **provisional** -- set well
under a single observation so it only catches a collapse. After three clean
runs, tighten it and update the `notes` field with the date. The rolling check
against the trailing median of recent runs starts working on its own once the
run log has three entries.
