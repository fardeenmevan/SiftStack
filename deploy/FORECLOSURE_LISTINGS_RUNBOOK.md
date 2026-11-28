# Foreclosure Listings Runbook

Pull foreclosure sale listings for a state from every firm that publishes them,
and produce one skip-trace-ready CSV of properties never seen before.

Alabama, Tennessee and Massachusetts are live. The pipeline is state-agnostic; adding a state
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
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --state MA
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --state AL,TN   # both, one after the other
.\.venv\Scripts\python.exe src/foreclosure_listings/run.py --state all     # every state
```

Running both states gives one summary per state and a final `AL: exit 0  TN: exit 0` line;
the overall exit code is the most serious of the two.

**Running twice on the same day is safe.** The second run adds any new properties to
that day's skip-trace file and keeps everything already in it, so there is always one
file per state per day. Upload it once the day's last run has finished.

| Flag | What it does |
|---|---|
| `--state AL` | which state to run (default AL). Both: `--state AL,TN`, `--state AL --state TN` or `--state all` |
| `--sources a,b` | only these sources; default is every enabled one |
| `--lead-days 7` | keep sales at least this many days out, no end date |
| `--dry-run` | fetch and parse, print the summary, write no CSVs |
| `--replay 2026-09-22` | re-parse that run's saved bytes, no network |
| `--skip-rescheduled` | do not ship properties whose sale date changed (by default a new sale date ships as a new listing) |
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
  SkipTrace/                    every state's new rows for the day, one place
    All_States_Foreclosure_Skiptrace_<mm-dd-yyyy>.csv   upload this
    Need_review_<mm-dd-yyyy>.csv                        fix the address, then add to the file above
  Alabama/                      (Tennessee/ has the same layout)
    runs_index.csv              one line per run, ever
    Alabama New Listings <date>/
      _SUMMARY.txt              read this first
      alabama_skiptrace_<date>.csv    THE DELIVERABLE -- new properties only;
                                rows whose address needs a look come FIRST,
                                Notes starting "REVIEW ADDRESS (<reason>)"
      <source>.csv              the full current pull, per source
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
| `SMARTY_AUTH_ID` / `SMARTY_AUTH_TOKEN` | rows whose source publishes no ZIP or county ship flagged `REVIEW ADDRESS` at the top of the file. Today that is Halliday's ~48 rows |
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

## Rows that need an address check ship flagged (2026-10-12)

A row Smarty cannot stand behind (no ZIP, no city, not deliverable, or a county
mismatch) used to be held out of the file in `_needs_review.csv`. It now ships:
it leads the skip-trace file with `REVIEW ADDRESS (<reason>).` at the front of
Notes, and the operator fixes the address in the file before uploading. The
self-check lets a flagged row through with a blank city or ZIP and still fails
an unflagged one.

Flagged rows go through the ledger like any other, so each ships ONCE. A
ZIP-less row has no ZIP to pin it, so its ledger key uses state + county
instead; ZIP-bearing keys are unchanged. If a later run finds the ZIP for a
house first shipped without one, the key differs and it ships once more.

## The all-states SkipTrace folder (2026-10-13)

Every state run also adds its newly shipped properties to
`output/foreclosure_listings/SkipTrace/`, so the day's skip trace is one file
instead of one per state:

- `All_States_Foreclosure_Skiptrace_<mm-dd-yyyy>.csv` -- clean rows, every state.
- `Need_review_<mm-dd-yyyy>.csv` -- rows whose address needs a look. The same
  six columns with a clean Notes, plus a seventh `Review Reason` column after
  `Foreclosure Case Number`. Fix the address, drop the reason cell, and the row
  pastes straight into the skip-trace file.

The per-state folders are unchanged; the state file still carries its review
rows at the top. Each run adds only what it shipped itself, so re-running a
state the same day duplicates nothing and never touches edits you made in the
review file, and a house cannot land in both files. Both files are written
even when empty and are read back and checked (the skip-trace file refuses a
review row, the review file refuses an unflagged one). The write happens
before the ledger commit, so a failure there records nothing as shipped.

## Massachusetts (2026-10-13)

Three sources, all shared firm classes: ServiceLink (21 rows), Brock & Scott
(108) and LOGS Legal (58). First run: 149 listings -> 142 properties, every row
with ZIP, city and county, 0 Smarty calls. Brock's case column pairs the firm
file number with the Land Court Servicemembers docket (`25 SM 000416`).

LOGS's MA report is a different dataset from AL/TN and is read by
`firms.logs_legal.LogsLegalSalesReport`: entity `web Sales Report ME` (sic),
typed `SALE_DATE` is the CURRENT date, case number is `CASE_FILE_NUMB`, no bid.
`ON TERMINAL HOLD` and "Cancelled" are filtered; `DELAYED` (postponed) ships
with a warning. logs.com served this page without a Cloudflare challenge on
2026-10-13; if it starts challenging, `--state MA --refresh-powerbi`.

## Florida, county by county (2026-11-28)

`states/fl/` is built one county at a time. Florida clerks run their online sales on
one platform (RealAuction: `<county>.realforeclose.com` + `<county>.realtaxdeed.com`),
so a county is a ten-line wrapper over `firms/realauction.py`. **Miami-Dade is live;
the next county is a new `SourceSpec` plus a wrapper like `sources/miami_dade.py`.**

```bash
python src/foreclosure_listings/run.py --state FL --dry-run     # fetch + judge, write nothing, ledger untouched
python src/foreclosure_listings/run.py --state FL               # the real run (about 3.5 minutes, paced)
python tests/test_foreclosure_listings_fl.py                    # 27 tests, no network
python tests/test_foreclosure_listings_siftmap.py               # 12 tests, no network
```

**Both Miami-Dade hostnames are ONE backend, so only one is fetched.** Verified
2026-11-28: the two calendars are identical (Foreclosure and Tax Deed mixed on both),
and the same date returns the same item ids from either host. The taxdeed calendar is
still pulled and compared on every run; if the two ever disagree the run fails with
"no longer agree", because that is the day half the sales would go missing. Verify
this per county before registering it, since another county may split them.

**The clerk publishes the address 3-4 weeks before the sale.** On the first run 236 of
310 foreclosures were a case number only (empty parcel, no address), every one on a
sale date more than five weeks out; everything through 18 days out had an address.
Those go to `_filtered.csv` as "no address yet", not to rejects, and the ledger ships
each one the first day its address appears. A run summary line says how many are
waiting. Tax deeds can also be parcel-only (see the SiftMap parcel check below), and
one foreclosure listed MULTIPLE PARCELS (filtered).

**How the data is fetched** (no browser needed): the preview page is an empty shell;
items come from `index.cfm?zaction=AUCTION&Zmethod=UPDATE&FNC=LOAD&AREA=W`, which is
STATEFUL (answers for the date the session last previewed, so preview first, same
cookies). Ten items per page, page N is `bypassPage=N`, the last page repeats when you
run past it, and the reply is JSON holding token-compressed HTML. The calendar declares
each day's active count, which matched the items read on all 15 in-window dates, so a
short read fails loudly and names the date.

**Tax deed rows say "Tax Deed Sale" in Notes** (`Miami-Dade County, FL Tax Deed Sale
12-10-2026, Auction URL ...`); foreclosures keep "Foreclosure Sale". It rides on
`Listing.sale_type`, and the file self-check in `writers.py` accepts either wording and
rejects any other. **Every row's URL is the broader sale-date page on the realtaxdeed
host** (`miami-dade.realtaxdeed.com/index.cfm?zaction=AUCTION&Zmethod=PREVIEW&
AUCTIONDATE=MM/DD/YYYY`), which is the same backend as realforeclose and lists both
sale types for the date. Item detail pages need a login, so there is no per-item URL.

### The SiftMap parcel check (2026-11-28)

`siftmap_resolve.py` runs before Smarty and the merge for any state whose listings carry
a parcel number (Florida today; every other state skips it at no cost). It exists because
of what the county's addresses turned out to look like: of the 77 addressed Miami-Dade
rows only **12 matched SiftMap by plain address, all 77 matched by parcel number**. The
county writes grid streets without the USPS ordinal ("NW 87 AVE" against SiftMap's
"NW 87th Ave", 62 of 77), uses a municipality where SiftMap has the postal city (13 of
77; ZIP agreed on all 77), and writes units its own way ("C301" against "Apt 301c").

- **Land is dropped**, judged by SiftMap's `property_type` (`land_residential`,
  `land_commercial`). Three of the 77 were land despite having house numbers, so a
  missing street number is only a hint; SiftMap is the check. (`structure_type` is a
  different, often empty field. The first version read it and dropped 0 of 3.)
- **A parcel with no usable street** (parcel-only, or a street with no house number) is
  looked up by parcel number. A real property ships with SiftMap's address; a parcel
  SiftMap does not hold is dropped as likely land or right-of-way. The three parcel-only
  tax deeds on 2026-11-28 were not in SiftMap (assessed at $938 and the like).
- **The address that ships is SiftMap's own string**, unit included, applied to COPIES at
  the last step. Measured on the shipped file: 64 of 64 match SiftMap by plain address,
  each character for character. The ledger, merge and auction.com/Xome dedupe all key on
  the COUNTY'S spelling, which never depends on SiftMap being reachable. (The first
  version mutated the ledger's own objects, the ledger recorded SiftMap-spelled keys, and
  29 of 77 properties shipped again as new on the second run. The regression is pinned.)
- **No answer is not a "no".** A transport or auth failure raises, is never cached, leaves
  an addressed listing as the county wrote it, and drops a street-less one with the outage
  as its reason; the summary says SiftMap was unreachable. Results are cached in
  `_state/siftmap_cache.json` (a hit forever, a miss for 7 days), so a daily run only
  looks up new parcels. It uses `SIFT_API_FARDEEN` (via `sift_address_check`).
- 236 of 310 foreclosures had neither a parcel nor an address on day one, so there is
  nothing to look up for them; they ship when the clerk publishes. One parcel maps to a
  different house number in SiftMap (a condo complex with two street addresses); SiftMap's
  ships and the run summary counts it.

Ordinals are added to the county's own grid streets as well (`add_grid_ordinal`), so the
county-form key agrees with auction.com and Xome (10 duplicates caught on the replay
against 3 before), and so a SiftMap outage still ships a USPS-shaped street.

Condo units are a bare trailing number after the street suffix ("5300 NW 87 AVE 1406",
also the hyphenated "3-14"); `split_trailing_unit` only splits behind a suffix or
post-directional because Miami-Dade streets are themselves numbered.
