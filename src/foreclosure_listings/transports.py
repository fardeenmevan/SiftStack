"""Fetch transports, and the one place vendor error shapes become our errors.

Three lanes, and six of the eight Alabama sources need only the first:

- ``HttpTransport``      plain requests. Static tables, WordPress, ASP.NET
                         postbacks and the Power BI REST call are all just HTTP.
- ``ScrapflyTransport``  escalation for a JS/cookie gate, wrapping the repo's
                         existing ``scrapfly_browser`` client.
- Playwright             added when the public notice portal lands; it is the
                         only source that genuinely needs a browser, because it
                         stacks a cookieless session path, a login and a
                         probable Turnstile.

``scrapfly_browser.fetch`` never raises by contract -- it returns a
``FetchResult`` carrying the failure. That is the right shape for a library and
the wrong shape for a pipeline that has to distinguish "try again" from "no
retry will fix this", so the conversion happens here, at exactly one boundary,
and nowhere else.
"""

import logging
import random
import re
import time
from urllib.parse import urlparse

import config
from foreclosure_listings import snapshots
from foreclosure_listings.models import SourceBlocked, SourceFetchError

logger = logging.getLogger(__name__)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# Markers meaning the body is an anti-bot interstitial, not the page. Same list
# scrapfly_browser scans for; a marker scan beats trusting any single field
# because these interstitials come back with HTTP 200 as often as not.
_CHALLENGE_MARKERS = (
    "just a moment",
    "checking your browser",
    "cf-challenge",
    "enable javascript and cookies",
    "attention required",
    "please verify you are a human",
    # Halliday Watkins' host splash (2026-10-12): HTTP 200, sets wssplashchk.
    "please wait while your request is being verified",
)

_RETRY_STATUS = {429, 500, 502, 503, 504}


def _looks_challenged(body: bytes) -> bool:
    head = body[:8000].decode("utf-8", errors="replace").lower()
    return any(m in head for m in _CHALLENGE_MARKERS)


def _retry_delay(resp, attempt: int) -> float:
    """Seconds to wait before retrying. The server's own ``Retry-After`` (seconds, capped at 60)
    wins over our exponential guess, because it is the only party that knows its own limit."""
    raw = (getattr(resp, "headers", None) or {}).get("Retry-After", "")
    try:
        return min(max(float(raw), 1.0), 60.0)
    except (TypeError, ValueError):
        return min(2 ** attempt, 20)


class DomainLimiter:
    """A process-wide floor on the gap between ANY two requests to one site.

    Per-transport pacing (``HttpTransport._wait``) spaces one worker's own requests, so N workers
    multiply the request rate by N. That is harmless across N unrelated sites and risky when the
    workers all hit one platform: Ohio's 87 county sheriff sites are subdomains of one domain on
    one load balancer, so they share one rate bucket however many workers ask. This limiter is
    shared by every worker, so the AGGREGATE rate to a domain is bounded by ``min_gap`` and does not
    depend on the worker count.

    ``gaps`` maps a host suffix to the minimum seconds between requests, e.g.
    ``{"sheriffsaleauction.ohio.gov": 1.0}``. A host matching no suffix is not limited.
    """

    def __init__(self, gaps=None, *, jitter: float = 0.25, clock=time.monotonic, sleep=time.sleep):
        import threading

        self.gaps = {k.lower(): float(v) for k, v in (gaps or {}).items() if v}
        self.jitter = jitter
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next = {}            # suffix -> earliest time the next request may go

    def _suffix(self, url: str):
        host = (urlparse(url).hostname or "").lower()
        for suffix in self.gaps:
            if host == suffix or host.endswith("." + suffix):
                return suffix
        return None

    def acquire(self, url: str) -> float:
        """Block until a request to ``url`` may go. Returns the seconds waited."""
        suffix = self._suffix(url)
        if suffix is None:
            return 0.0
        gap = self.gaps[suffix] * (1 + random.uniform(0, self.jitter))
        with self._lock:                       # reserve a slot, then sleep OUTSIDE the lock
            now = self._clock()
            slot = max(now, self._next.get(suffix, 0.0))
            self._next[suffix] = slot + gap
        wait = slot - now
        if wait > 0:
            self._sleep(wait)
        return max(wait, 0.0)


class HttpTransport:
    """A requests session with a browser UA, polite pacing and bounded retries.

    Pacing is not politeness theatre. These are small law firm sites on shared
    hosting; a burst of 15 pagination requests is the kind of thing that gets
    an IP blocked, and a blocked IP is the one failure mode no retry fixes.
    """

    name = "http"

    def __init__(self, *, proxy_url: str = "", timeout: int = 45,
                 max_retries: int | None = None, pace: bool = True, limiter=None):
        import requests

        self.limiter = limiter       # shared DomainLimiter, or None for per-transport pacing only

        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        if proxy_url:
            self.session.proxies.update({"http": proxy_url, "https": proxy_url})
        self.timeout = timeout
        self.max_retries = config.MAX_RETRIES if max_retries is None else max_retries
        self.pace = pace
        self._last_call = 0.0

    def _wait(self) -> None:
        if not self.pace:
            return
        gap = random.uniform(config.REQUEST_DELAY_MIN, config.REQUEST_DELAY_MAX)
        elapsed = time.monotonic() - self._last_call
        if elapsed < gap:
            time.sleep(gap - elapsed)

    def request(self, source_key, url, *, method="GET", params=None, data=None,
                json_body=None, headers=None, kind="html", seq=0, allow_status=()):
        """One request, retried on transient failure. Returns a RawDoc.

        Raises ``SourceBlocked`` on a challenge page, 403 or a persistent 429,
        and ``SourceFetchError`` on anything else that never succeeded.
        """
        import requests

        last = ""
        for attempt in range(1, self.max_retries + 1):
            self._wait()
            if self.limiter is not None:
                self.limiter.acquire(url)      # every attempt counts, retries included
            try:
                resp = self.session.request(
                    method, url, params=params, data=data, json=json_body,
                    headers=headers, timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last = f"{type(exc).__name__}: {exc}"
                logger.warning("%s attempt %d/%d failed: %s",
                               source_key, attempt, self.max_retries, last)
                self._last_call = time.monotonic()
                time.sleep(min(2 ** attempt, 20))
                continue
            finally:
                self._last_call = time.monotonic()

            if resp.status_code == 403:
                raise SourceBlocked(f"{url} returned 403")
            if resp.status_code in _RETRY_STATUS and resp.status_code not in allow_status:
                last = f"HTTP {resp.status_code}"
                if attempt < self.max_retries:
                    time.sleep(_retry_delay(resp, attempt))
                    continue
                if resp.status_code == 429:
                    raise SourceBlocked(f"{url} kept returning 429")
                raise SourceFetchError(f"{url}: {last} after {attempt} attempts")
            if resp.status_code >= 400 and resp.status_code not in allow_status:
                raise SourceFetchError(f"{url} returned HTTP {resp.status_code}")

            if _looks_challenged(resp.content):
                raise SourceBlocked(f"{url} served an anti-bot challenge page")

            return snapshots.make_doc(
                source_key, kind, resp.url, resp.content,
                http_status=resp.status_code, transport=self.name, seq=seq,
                method=method, params=params,
                request_body=(json_body if json_body is not None else data),
                headers=dict(resp.request.headers),
            )

        raise SourceFetchError(f"{url}: {last or 'exhausted retries'}")

    def get(self, source_key, url, **kw):
        return self.request(source_key, url, method="GET", **kw)

    def post(self, source_key, url, **kw):
        return self.request(source_key, url, method="POST", **kw)


class ScrapflyTransport:
    """Escalation lane: residential proxy, anti-bot bypass and a real browser.

    Thin by design. All the retry and block-detection logic already lives in
    ``scrapfly_browser``; what is added here is the conversion of its
    never-raises result into the pipeline's two exceptions.
    """

    name = "scrapfly"

    def __init__(self):
        from scrapfly_browser import ScrapflyBrowserClient, is_configured

        if not is_configured():
            raise SourceFetchError("SCRAPFLY_KEY is not set")
        self.client = ScrapflyBrowserClient()

    def get(self, source_key, url, *, kind="html", seq=0, js_scenario=None,
            rendering_wait=None, render_js=True):
        res = self.client.fetch(
            url, render_js=render_js, js_scenario=js_scenario,
            rendering_wait=rendering_wait, want_text=False,
        )
        if res.blocked:
            raise SourceBlocked(f"{url}: scrapfly reported {res.blocked_reason}")
        if not res.ok:
            raise SourceFetchError(f"{url}: {res.error or 'scrapfly fetch failed'}")
        return snapshots.make_doc(
            source_key, kind, res.url or url, (res.content or "").encode("utf-8"),
            http_status=res.upstream_status or 200, transport=self.name, seq=seq,
            cost=res.cost,
        )


class PlaywrightTransport:
    """A real browser, for the sources that genuinely cannot be reached without one.

    Used sparingly and only with a reason recorded on the source: a JavaScript
    anti-bot challenge, or a table that is built client-side and simply is not
    in the HTML. It is an order of magnitude slower than an HTTP fetch and it
    needs a browser installed, so anything that can be done with ``requests``
    is done with ``requests``.

    The adapter supplies ``steps``, a callable that drives the page and returns
    the HTML to keep. What gets snapshotted is therefore the fully rendered
    DOM, which means ``parse`` stays an ordinary pure function over bytes and
    the run is still replayable offline. A step that needs to carry a
    JavaScript-only fact into the snapshot should write it onto an element as a
    data attribute rather than returning it separately.
    """

    name = "playwright"

    def __init__(self, *, proxy_url: str = "", headless: bool = True,
                 timeout_ms: int = 60000):
        self.proxy_url = proxy_url
        self.headless = headless
        self.timeout_ms = timeout_ms

    def render(self, source_key, url, steps, *, kind="html", seq=0):
        from playwright.sync_api import TimeoutError as PWTimeout
        from playwright.sync_api import sync_playwright

        launch = {"headless": self.headless}
        if self.proxy_url:
            parsed = urlparse(self.proxy_url)
            proxy = {"server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"}
            if parsed.username:
                proxy["username"] = parsed.username
            if parsed.password:
                proxy["password"] = parsed.password
            launch["proxy"] = proxy

        with sync_playwright() as p:
            browser = p.chromium.launch(**launch)
            try:
                context = browser.new_context(user_agent=UA)
                context.set_default_timeout(self.timeout_ms)
                page = context.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded",
                              timeout=self.timeout_ms)
                    html = steps(page)
                except PWTimeout as exc:
                    raise SourceFetchError(f"{url}: browser timed out: {exc}") from exc
                body = (html or "").encode("utf-8")
            finally:
                browser.close()

        if _looks_challenged(body):
            raise SourceBlocked(f"{url} served an anti-bot challenge the browser did not clear")

        return snapshots.make_doc(
            source_key, kind, url, body, transport=self.name, seq=seq,
            method="GET(browser)",
        )


def get_html(ctx, source_key, url, *, seq=0, escalate=True, **kw):
    """Fetch a page over HTTP, falling back to Scrapfly when it is gated.

    A silent lane change is itself worth knowing about -- a source that has
    quietly started needing a browser is a source about to start costing money
    -- so the lane that served the request is recorded on the RawDoc and the
    escalation is logged at warning level, not debug.
    """
    try:
        return ctx.http.get(source_key, url, seq=seq, **kw)
    except SourceBlocked as exc:
        if not escalate or ctx.scrapfly is None:
            raise
        logger.warning("%s: %s -- escalating to scrapfly", source_key, exc)
        return ctx.scrapfly.get(source_key, url, seq=seq)


def hidden_inputs(html: str) -> dict:
    """Harvest every hidden form field from an ASP.NET WebForms page.

    A postback is only a form POST that echoes ``__VIEWSTATE`` and
    ``__EVENTVALIDATION`` back verbatim. Two of the Alabama sources are plain
    WebForms, so they need no browser at all -- just this, plus whatever field
    the button sets.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for inp in soup.find_all("input", attrs={"type": "hidden"}):
        name = inp.get("name")
        if name:
            out[name] = inp.get("value", "")
    return out


def strip_scheme(url: str) -> str:
    """``https://xome.com/auctions/x`` -> ``xome.com/auctions/x``.

    The Notes column is written without a scheme, matching the example the
    deliverable was specified against.
    """
    return re.sub(r"^[a-z][a-z0-9+.-]*://", "", (url or "").strip(), flags=re.I)
