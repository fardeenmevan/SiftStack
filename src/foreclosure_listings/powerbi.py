"""Query a public Power BI report over REST, and decode what comes back.

Power BI "publish to web" reports look like a dead end -- the page is a
JavaScript shell with no data in it -- but the embed is driven by an ordinary
REST endpoint that accepts the report's own resource key and nothing else. No
browser, no login. Everything needed is discoverable from the host page:

    host page -> app.powerbi.com/view?r=<base64>   the embed link
    base64    -> {"k": resourceKey, ...}            the key
    embed html-> wabi-<region>-redirect.analysis... the advertised cluster
    cluster   -> modelsAndExploration               modelId + the entity name
    cluster   -> querydata                          the rows

Two things are deliberately discovered live rather than hardcoded: the cluster
host and the model id. A republished report changes both, and a hardcoded
value would fail in a way that looks like an empty report.

**The advertised host is not the host that answers.** The embed HTML carries
``wabi-...-primary-redirect.analysis.windows.net``, which returns 403 for every
route; the browser actually talks to ``...-primary-api...``. Verified live
2026-09-22. The substitution is applied and both are tried, so a change in that
convention surfaces as an error rather than as silence.

**The response is compressed, and naive decoding produces plausible wrong
rows.** Values are dictionary-encoded per column, repeated values are omitted
and flagged in a bitmask (``R``), and nulls are flagged in another (``Ø``). A
decoder that ignores ``R`` reads every repeated cell as the next row's value
and shifts an entire column downward -- output that looks completely normal and
is wrong from the first duplicate onward. ``decode_dsr`` handles all three.
"""

import base64
import json
import logging
import re
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

EMBED_RE = re.compile(r"app\.powerbi\.com/view\?r=([A-Za-z0-9+/=_-]+)")
CLUSTER_RE = re.compile(r"https://wabi-[a-z0-9\-]+\.analysis\.windows\.net")
# The exploration embeds visual configs as JSON *strings*, so the quotes around
# Entity may or may not be backslash-escaped depending on nesting depth.
ENTITY_RE = re.compile(r'Entity\\*"\s*:\s*\\*"([^"\\]+)')

NULL_KEY = "Ø"


class PowerBIError(RuntimeError):
    """Discovery or query failed in a way the caller should report."""


def embed_key(html: str) -> tuple:
    """``(resource_key, embed_url)`` from a page that embeds a public report."""
    m = EMBED_RE.search(html)
    if not m:
        raise PowerBIError("no app.powerbi.com/view?r= embed found on the page")
    raw = m.group(1)
    try:
        cfg = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))
    except Exception as exc:
        raise PowerBIError(f"the embed r= parameter did not decode: {exc}") from exc
    key = cfg.get("k")
    if not key:
        raise PowerBIError(f"the embed config carries no resource key: {cfg}")
    return key, f"https://app.powerbi.com/view?r={raw}"


def load_embed(cache_path, source_key: str):
    """The last embed link seen for ``source_key``, or ``None``.

    Exists because the host page and the report are two different servers. A
    firm can put its own site behind a bot challenge (LOGS did, 2026-09-28)
    while the Microsoft-hosted report it embeds stays public, so the page is
    only ever needed to *discover* the key, never to read the data.
    """
    try:
        data = json.loads(open(cache_path, encoding="utf-8").read())
    except (OSError, ValueError):
        return None
    entry = data.get(source_key)
    if not entry or not entry.get("key") or not entry.get("embed_url"):
        return None
    return entry


def save_embed(cache_path, source_key: str, key: str, embed_url: str, seen_on: str) -> None:
    """Record the embed link read off a live page fetch."""
    from pathlib import Path

    path = Path(cache_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[source_key] = {"key": key, "embed_url": embed_url, "seen_on": seen_on}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def read_embed_with_browser(page_url: str, *, timeout_s: int = 90) -> tuple:
    """``(resource_key, embed_url)`` read off ``page_url`` in a visible browser.

    For a host page behind a Cloudflare managed challenge. Measured on
    logs.com 2026-10-03: headless Chromium sits on "Just a moment..." forever,
    while a headed one clears the challenge by itself within seconds, with no
    clicks. So this opens a real window, waits for the embed link to appear in
    the DOM, and closes. It is an operator action (``run.py --refresh-powerbi``),
    never part of a scheduled run, because it needs a desktop session.
    """
    import time

    from playwright.sync_api import sync_playwright

    deadline = time.monotonic() + timeout_s
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False, args=["--disable-blink-features=AutomationControlled"])
        try:
            page = browser.new_page()
            page.goto(page_url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
            while time.monotonic() < deadline:
                try:
                    html = page.content()
                except Exception:
                    # The challenge navigates the page when it clears.
                    time.sleep(1)
                    continue
                if EMBED_RE.search(html):
                    return embed_key(html)
                time.sleep(1.5)
        finally:
            browser.close()
    raise PowerBIError(f"no Power BI embed appeared on {page_url} within {timeout_s}s")


def cluster_candidates(embed_html: str) -> list:
    """Cluster hosts to try, best first.

    The advertised ``-redirect`` host 403s every route; ``-api`` is what serves
    them. Both are returned so a change in that convention is visible.
    """
    found = sorted(set(CLUSTER_RE.findall(embed_html)))
    if not found:
        raise PowerBIError("no analysis.windows.net cluster host in the embed page")
    out = []
    for host in found:
        api = host.replace("-redirect.", "-api.")
        if api != host:
            out.append(api)
    out.extend(found)
    return list(dict.fromkeys(out))


def find_entity(exploration: dict, hint: str = "") -> str:
    """The dataset entity the report queries, e.g. 'web Upcoming Sales Report AL'."""
    names = sorted(set(ENTITY_RE.findall(json.dumps(exploration))))
    if not names:
        raise PowerBIError("no Entity name found in the report exploration")
    if hint:
        for n in names:
            if n.strip().upper().endswith(hint.strip().upper()):
                return n
    if len(names) > 1:
        raise PowerBIError(
            f"the report queries more than one entity and none matches {hint!r}: {names}"
        )
    return names[0]


def build_query(entity: str, columns: list, *, model_id=None, window: int = 30000) -> dict:
    """A SemanticQueryDataShapeCommand selecting whole columns, unfiltered.

    Deliberately carries no ``Where``. The report's own table visual filters to
    a rolling ten-day window, which is the publisher's display choice and not
    ours -- applying it here would silently cap the pull at whatever the firm
    happens to show on screen. The pipeline's lead window is applied downstream,
    once, where it can be seen.
    """
    select = [
        {"Column": {"Expression": {"SourceRef": {"Source": "s"}}, "Property": c},
         "Name": f"q.{c}"}
        for c in columns
    ]
    command = {
        "SemanticQueryDataShapeCommand": {
            "Query": {
                "Version": 2,
                "From": [{"Name": "s", "Entity": entity, "Type": 0}],
                "Select": select,
            },
            "Binding": {
                "Primary": {"Groupings": [{"Projections": list(range(len(columns)))}]},
                "DataReduction": {"DataVolume": 3,
                                  "Primary": {"Window": {"Count": window}}},
                "Version": 1,
            },
        }
    }
    body = {"version": "1.0.0",
            "queries": [{"Query": {"Commands": [command]}, "QueryId": ""}],
            "cancelQueries": []}
    if model_id is not None:
        body["modelId"] = model_id
    return body


def decode_dsr(payload: dict) -> tuple:
    """``(column_names, rows, is_complete)`` from a querydata response.

    Three compressions to undo, in this order per row:
      ``R``  a bitmask of columns that repeat the previous row's value
      ``Ø``  a bitmask of columns that are null
      ``C``  the remaining values, positionally, dictionary-encoded

    Ignoring ``R`` is the dangerous mistake: the row still decodes, it just
    carries the wrong values from the first repeat onward.
    """
    try:
        result = payload["results"][0]["result"]["data"]
        ds = result["dsr"]["DS"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise PowerBIError(f"unexpected querydata response shape: {exc}") from exc

    names = [d.get("Name", "").split(".")[-1]
             for d in result.get("descriptor", {}).get("Select", [])]

    phs = ds.get("PH") or []
    rows_raw = []
    for ph in phs:
        for value in ph.values():
            if isinstance(value, list):
                rows_raw.extend(value)
    if not rows_raw:
        return names, [], bool(ds.get("IC", True))

    schema = rows_raw[0].get("S")
    if not schema:
        raise PowerBIError("the first data row carries no column schema")
    dicts = ds.get("ValueDicts", {})
    width = len(schema)

    rows, previous = [], [None] * width
    for entry in rows_raw:
        repeat = entry.get("R", 0)
        nulls = entry.get(NULL_KEY, 0)
        supplied = entry.get("C", [])
        values, cursor = [], 0
        for i in range(width):
            if repeat & (1 << i):
                values.append(previous[i])
                continue
            if nulls & (1 << i):
                values.append(None)
                continue
            value = supplied[cursor] if cursor < len(supplied) else None
            cursor += 1
            name = schema[i].get("DN")
            if name and isinstance(value, int):
                table = dicts.get(name) or []
                value = table[value] if 0 <= value < len(table) else value
            values.append(value)
        previous = values
        rows.append(values)

    return names, rows, bool(ds.get("IC", True))


def epoch_ms_to_date(value):
    """Power BI dates are UTC-midnight epoch milliseconds.

    Converting in local time shifts the date by a day west of Greenwich, which
    on a sale date is the difference between an auction that has happened and
    one that has not.
    """
    if value is None or isinstance(value, str):
        return None
    try:
        return datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc).date()
    except (TypeError, ValueError, OSError):
        return None


def epoch_ms_to_clock(value) -> str:
    """A time-of-day column arrives as milliseconds since midnight."""
    try:
        total = int(float(value) // 1000)
    except (TypeError, ValueError):
        return ""
    if not 0 <= total < 86400:
        return ""
    hour, minute = divmod(total // 60, 60)
    suffix = "AM" if hour < 12 else "PM"
    display = hour % 12 or 12
    return f"{display}:{minute:02d} {suffix}"
