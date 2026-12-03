"""Archive the raw bytes of every fetch, keyed by content hash.

Two things this buys, and both matter more than they look:

1. **Offline parser tests.** A saved snapshot is the fixture. When a site
   changes its table, the diff between yesterday's bytes and today's is the
   whole investigation.
2. **``run.py --replay <date>``.** Re-parse a previous run's bytes with today's
   code and compare the counts. That is a production regression harness for
   free, running the exact same code path the tests run.

Naming is by content hash, not by timestamp -- the same reason
``knox_condemnations.fetch`` does it: these sources overwrite their own files,
so a re-run that gets identical bytes should write nothing new rather than
accumulate a dozen copies of one page.

Snapshots live under the state directory, not in the dated run folder, so a
run folder stays small enough to hand to somebody.
"""

import hashlib
import json
import logging
import os
import shutil
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from foreclosure_listings.models import RawDoc

logger = logging.getLogger(__name__)

_EXT = {"html": "html", "json": "json", "text": "txt", "pdf": "pdf"}

# Headers that may never reach disk. Snapshots sit in a working copy of a
# PUBLIC repo; a leaked API key is unrecoverable once pushed.
_REDACT = {
    "authorization", "cookie", "set-cookie", "x-powerbi-resourcekey",
    "x-api-key", "apikey", "api-key", "x-auth-smrtphone", "proxy-authorization",
}

KEEP_RUNS = 30


def redact(headers: dict | None) -> dict:
    """Strip credential-bearing headers, keeping their names for debugging."""
    if not headers:
        return {}
    return {
        k: ("<redacted>" if k.lower() in _REDACT else v)
        for k, v in headers.items()
    }


def make_doc(
    source_key: str,
    kind: str,
    url: str,
    body: bytes,
    *,
    http_status: int = 200,
    transport: str = "http",
    seq: int = 0,
    method: str = "GET",
    params: dict | None = None,
    request_body: object = None,
    headers: dict | None = None,
    cost: float | None = None,
) -> RawDoc:
    """Build a RawDoc with its hash and redacted request record filled in."""
    return RawDoc(
        source_key=source_key,
        kind=kind,
        url=url,
        body=body,
        sha256=hashlib.sha256(body).hexdigest(),
        http_status=http_status,
        transport=transport,
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        seq=seq,
        request={
            "method": method,
            "params": params or {},
            "body": request_body,
            "headers_redacted": redact(headers),
        },
        cost=cost,
    )


def run_dir(root: Path, state: str, source_key: str, run_date: str) -> Path:
    return Path(root) / state / source_key / run_date


def write(doc: RawDoc, root: Path, state: str, run_date: str) -> Path:
    """Write one document. Identical bytes on a re-run write nothing."""
    d = run_dir(root, state, doc.source_key, run_date)
    d.mkdir(parents=True, exist_ok=True)
    ext = _EXT.get(doc.kind, "bin")
    path = d / f"{doc.seq:02d}_{doc.sha256[:12]}.{ext}"
    if not path.exists():
        path.write_bytes(doc.body)
    return path


def write_manifest(docs: list, root: Path, state: str, source_key: str, run_date: str) -> Path:
    """Record what was fetched, so ``load_run`` can rebuild RawDocs later.

    The manifest holds everything except the bytes: a Power BI semantic query
    or an ASP.NET ViewState POST is unintelligible later if all that survived
    was the URL.
    """
    d = run_dir(root, state, source_key, run_date)
    d.mkdir(parents=True, exist_ok=True)
    entries = []
    for doc in docs:
        rec = asdict(doc)
        rec.pop("body", None)
        rec["file"] = f"{doc.seq:02d}_{doc.sha256[:12]}.{_EXT.get(doc.kind, 'bin')}"
        entries.append(rec)
    path = d / "_manifest.json"
    path.write_text(
        json.dumps({"source": source_key, "state": state, "run_date": run_date,
                    "docs": entries}, indent=2),
        encoding="utf-8",
    )
    return path


def load_run(root: Path, state: str, source_key: str, run_date: str) -> list:
    """Rebuild a previous run's RawDocs from disk. Empty list if absent."""
    d = run_dir(root, state, source_key, run_date)
    manifest = d / "_manifest.json"
    if not manifest.exists():
        return []
    data = json.loads(manifest.read_text(encoding="utf-8"))
    docs = []
    for rec in data.get("docs", []):
        fname = rec.pop("file", "")
        body_path = d / fname
        if not body_path.exists():
            logger.warning("snapshot body missing: %s", body_path)
            continue
        rec["body"] = body_path.read_bytes()
        docs.append(RawDoc(**rec))
    return sorted(docs, key=lambda x: x.seq)


def prune(root: Path, state: str, source_key: str, keep: int = KEEP_RUNS) -> int:
    """Keep the newest ``keep`` run folders for a source. Returns how many went."""
    base = Path(root) / state / source_key
    if not base.is_dir():
        return 0
    runs = sorted((p for p in base.iterdir() if p.is_dir()), reverse=True)
    removed = 0
    for old in runs[keep:]:
        shutil.rmtree(old, ignore_errors=True)
        removed += 1
    return removed


def available_runs(root: Path, state: str, source_key: str) -> list:
    """Run dates with snapshots on disk for this source, newest first."""
    base = Path(root) / state / source_key
    if not base.is_dir():
        return []
    return sorted(
        (p.name for p in base.iterdir() if p.is_dir() and (p / "_manifest.json").exists()),
        reverse=True,
    )


def size_on_disk(root: Path) -> int:
    """Total bytes under the snapshot root, for the run summary."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for f in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total
