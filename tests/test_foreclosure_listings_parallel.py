"""Safe parallel fetching: the shared per-domain rate cap, Retry-After, the circuit breaker.
No network. Run: python tests/test_foreclosure_listings_parallel.py
"""

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "foreclosure_listings"))

from foreclosure_listings import registry, run, transports  # noqa: E402
from foreclosure_listings.models import SourceResult  # noqa: E402

OH = "https://summit.sheriffsaleauction.ohio.gov/index.cfm"
OH2 = "https://cuyahoga.sheriffsaleauction.ohio.gov/index.cfm"


class FakeClock:
    def __init__(self):
        self.t = 100.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def _limiter(gap, clock):
    return transports.DomainLimiter({"sheriffsaleauction.ohio.gov": gap}, jitter=0,
                                    clock=clock.now, sleep=clock.sleep)


def test_requests_to_one_domain_are_spaced_even_across_different_subdomains():
    c = FakeClock()
    lim = _limiter(1.0, c)
    starts = []
    for url in (OH, OH2, OH, OH2):               # four "workers" asking at the same instant
        lim.acquire(url)
        starts.append(c.t)
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(abs(g - 1.0) < 1e-9 for g in gaps), gaps


def test_other_domains_and_blank_urls_are_not_limited():
    c = FakeClock()
    lim = _limiter(1.0, c)
    for url in ("https://example.com/", "https://sheriffsales.starkcountyohio.gov/x", ""):
        assert lim.acquire(url) == 0.0
    assert c.slept == []


def test_a_suffix_is_not_a_substring_match():
    c = FakeClock()
    lim = _limiter(1.0, c)
    assert lim.acquire("https://notsheriffsaleauction.ohio.gov.evil.example/") == 0.0


def test_the_cap_holds_with_real_threads():
    lim = transports.DomainLimiter({"sheriffsaleauction.ohio.gov": 0.05}, jitter=0)
    stamps, lock = [], threading.Lock()

    def worker(n):
        for _ in range(4):
            lim.acquire(OH if n % 2 else OH2)
            with lock:
                stamps.append(time.monotonic())

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    stamps.sort()
    assert len(stamps) == 16
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert min(gaps) >= 0.04, min(gaps)            # 4 workers never run faster than one every 0.05s


def test_retry_after_wins_over_the_exponential_guess():
    class R:
        def __init__(self, h): self.headers = h
    assert transports._retry_delay(R({"Retry-After": "7"}), 1) == 7.0
    assert transports._retry_delay(R({"Retry-After": "9999"}), 1) == 60.0     # capped
    assert transports._retry_delay(R({"Retry-After": "0"}), 1) == 1.0         # never a busy loop
    assert transports._retry_delay(R({}), 3) == 8                              # 2 ** 3
    assert transports._retry_delay(R({"Retry-After": "Wed, 21 Oct"}), 2) == 4  # a date is ignored


class Spec:
    def __init__(self, key):
        self.key, self.name = key, key


def test_breaker_stops_sources_that_have_not_started():
    b = run.RefusalBreaker()
    assert b.skipped(Spec("a")) is None
    b.record("a", SourceResult(key="a", name="a", status="ok"))
    assert b.skipped(Spec("b")) is None                       # an ok source trips nothing
    b.record("c", SourceResult(key="c", name="c", status="blocked"))
    res, outcome, integrity = b.skipped(Spec("d"))
    assert res.status == "blocked" and "circuit breaker" in res.detail
    assert outcome is None and integrity == []                # nothing reaches the ledger


def test_a_plain_failure_does_not_trip_the_breaker():
    b = run.RefusalBreaker()
    b.record("x", SourceResult(key="x", name="x", status="failed"))
    assert not b.tripped                                       # a parse failure is not a refusal


def test_ohio_runs_in_parallel_by_default_and_is_capped():
    assert run.DEFAULT_WORKERS["OH"] == 4
    assert registry.rate_limits("OH") == {"sheriffsaleauction.ohio.gov": 1.0}
    assert registry.rate_limits("AL") == {}                    # states that did not ask are unchanged


def test_florida_is_left_uncapped_on_purpose():
    # Fardeen, 2026-12-02: Florida runs fine as it is. Add RATE_LIMITS in states/fl only if a real
    # rate-limit problem shows up (measured baseline: CLAUDE.md, Florida section).
    assert registry.rate_limits("FL") == {}


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n{len(fns)} tests passed")
