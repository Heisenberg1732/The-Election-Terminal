"""The Early Voting Map's daily collector (improvements.txt, U.S. early voting expansion, stages B and E).

Plain local Python: no Claude CLI/SDK, no agent, no browser agent, no AI OCR -- ordinary HTTP, CSV/JSON/XLSX parsing and arithmetic. One registry entry per source (`SOURCES`); for each it keeps
persistent per-source clocks (app/services/polling_state.py, data/early_vote_state.json): last attempt, last success, last CHANGE, failure streak, the revision of what is published, and when the
next check is due. Rewriting a stale file therefore cannot reset a source's clock, and a restart after downtime catches up (a source whose `next_due_at` has passed runs at once; a fresh one does not).

Schedule: every source is checked once per 24 hours. A run that fails outright, or finishes with some states/categories failed, is retried -- only what failed -- 30 and then 120 minutes later
(two retries at most), then left until the next daily check. A successful run is not repeated. Sources run one at a time, each in a tracked worker thread (JobRegistry), so shutdown can wait for it.

Every real change (a different published digest, ignoring check times and statuses) advances that source's dataset revision, and is kept as one dated, gzip-compressed aggregate under
data/early_vote_history/<source>/<date>.json.gz (45 days) so daily additions can be read back. Open map views compare `/api/early-vote/revision` and refresh themselves; nothing here is
triggered by opening a map.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import gzip
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from app.services.job_registry import jobs
from app.services.polling_state import PollingState, now_iso, parse_iso

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
STATIC = ROOT / "app" / "static" / "data"
STATE_PATH = ROOT / "data" / "early_vote_state.json"
HISTORY_DIR = ROOT / "data" / "early_vote_history"
LOCK_PATH = ROOT / "data" / "early_vote_collector.lock"
LOCK_STALE_SECONDS = 45 * 60
DAILY = timedelta(hours=24)
RETRIES = (timedelta(minutes=30), timedelta(minutes=120))     # at most two retries after a failure, then wait for the next daily check
HISTORY_DAYS = 45
VOLATILE = {"builtAt", "checkedAt", "status", "error", "report", "fetchedAt", "etag"}      # etag: the whole state-results document (race data included) changing is not an early-vote change
MAX_SLEEP_SECONDS = 900


@dataclass(frozen=True)
class EarlyVoteSource:
    key: str
    label: str
    run: str                         # 'module:function' -- called with only=<keys to retry> (or None for a full check) and returning the build dict (with a `report`)
    outputs: tuple[str, ...]         # files under app/static/data this source publishes
    authority: str                   # "official" (a state election authority), "aggregator" or "media"
    notes: str = ""


def _resolve(path: str) -> Callable:
    import importlib

    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


# Reviewed entries only. Official state adapters are added here once each has a verified free source, a saved fixture and documented definitions (see ingestion/official_early_vote.py).
SOURCES: tuple[EarlyVoteSource, ...] = (
    EarlyVoteSource("civicapi", "civicAPI Early Vote Tracker", "ingestion.build_early_vote:main", ("early_vote.json",), "aggregator",
                    "County and party counts by category; an aggregator of state files, not an election authority."),
    EarlyVoteSource("official_nc", "North Carolina State Board of Elections", "ingestion.official_nc_early_vote:main", ("early_vote_official_nc.json",), "official",
                    "Daily absentee/early-voting counts by party, gender, race and ethnicity (statewide and by county); conditional downloads, no voter-level file."),
    EarlyVoteSource("official_fl", "Florida Division of Elections", "ingestion.official_fl_early_vote:main", ("early_vote_official_fl.json",), "official",
                    "County vote-by-mail and early-voting reports by registered party, with outstanding (not-yet-returned) mail ballots; compiled once daily by the state."),
    EarlyVoteSource("county_parties", "Texas/Louisiana county party aggregates", "ingestion.build_county_early_vote_parties:main", ("early_vote_county_parties.json",), "aggregator",
                    "Texas observed 2026 early/mail primary history and Louisiana official party registration; dated supplements, never candidate votes or additions to turnout."),
    EarlyVoteSource("texas_full_history", "Texas complete primary-history county aggregates", "ingestion.build_texas_full_primary_history:main", ("early_vote_texas_history.json",), "aggregator",
                    "Reviewed Harris, Dallas, Travis, Tarrant and Hidalgo aggregates include March primary Election Day history. Recorded counts only, no precinct lean or party models."),
    EarlyVoteSource("pdi_ca", "PDI California county mail returns", "ingestion.build_pdi_early_vote:main", ("early_vote_pdi.json",), "aggregator",
                    "One free public statewide browser visit per day; county mail-return registration counts only. Requires optional Playwright/Chromium; retains last good data on failure."),
    EarlyVoteSource("nbc", "NBC News early vote tracker", "ingestion.build_early_vote_nbc:main", ("early_vote_nbc.json",), "media",
                    "Statewide only. Party is the state's registration or TargetSmart's model (party_source). Optional: public state-results documents; no access restriction is circumvented."),
)
BY_KEY = {source.key: source for source in SOURCES}


def _strip(value):
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def outputs_digest(outputs: tuple[str, ...], base: Path = STATIC) -> str:
    """A digest of what a source publishes, ignoring check times, statuses and reports, so a re-check that finds nothing new is not a new revision."""
    h = hashlib.sha256()
    for name in outputs:
        try:
            payload = json.dumps(_strip(json.loads((base / name).read_text(encoding="utf-8"))), sort_keys=True, ensure_ascii=False).encode("utf-8")
        except (OSError, ValueError):
            payload = b"missing"
        h.update(name.encode())
        h.update(hashlib.sha256(payload).digest())
    return h.hexdigest()


@contextlib.contextmanager
def single_writer(path: Path = LOCK_PATH, stale_seconds: float = LOCK_STALE_SECONDS):
    """One collector writes at a time, whether it is the app's loop or a Windows Task Scheduler run of `--once`: yields True when this process holds the lock, False when another run does (a lock
    older than `stale_seconds` is a crashed run and is taken over)."""
    import time

    path.parent.mkdir(parents=True, exist_ok=True)
    held = False
    try:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > stale_seconds:
                    path.unlink(missing_ok=True)
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                else:
                    yield False
                    return
            except OSError:
                yield False
                return
        os.write(fd, f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}".encode())
        os.close(fd)
        held = True
        yield True
    finally:
        if held:
            path.unlink(missing_ok=True)


class EarlyVoteCollector:
    def __init__(self, *, state: PollingState | None = None, sources: tuple[EarlyVoteSource, ...] | None = None, static: Path = STATIC, history_dir: Path = HISTORY_DIR,
                 runner: Callable[[str, list[str] | None], dict] | None = None, coverage_path: Path | None = None, lock_path: Path = LOCK_PATH, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.state = state or PollingState(STATE_PATH)
        self.sources = sources if sources is not None else SOURCES
        self.static = static
        self.history_dir = history_dir
        self.runner = runner or (lambda path, only: _resolve(path)(only=only))
        self.clock = clock
        self.coverage_path = coverage_path
        self.lock_path = lock_path
        self.started = False

    # ---- clocks -----------------------------------------------------------------------------------------------------------------------------------------
    def seed(self) -> None:
        """First start with files already on disk: the file's age is that source's last success, so a deploy does not re-fetch numbers that are hours old."""
        for source in self.sources:
            if self.state.get(source.key)["next_due_at"] is not None:
                continue
            newest = None
            for name in source.outputs:
                try:
                    mtime = datetime.fromtimestamp((self.static / name).stat().st_mtime, timezone.utc)
                except OSError:
                    continue
                newest = mtime if newest is None else min(newest, mtime)
            if newest is None:
                continue
            self.state.update(source.key, last_success_at=newest.isoformat(), last_check_at=newest.isoformat(), next_due_at=(newest + DAILY).isoformat(),
                              output_digest=outputs_digest(source.outputs, self.static), dataset_revision=1)
            if not (self.history_dir / source.key).exists():
                self._keep_history(source, newest)                 # the first dated aggregate: today's published files, so tomorrow's change has something to be measured against

    def due_sources(self, now: datetime) -> list[EarlyVoteSource]:
        return [source for source in self.sources if self.state.is_due(source.key, now)]

    def seconds_until_next(self, now: datetime) -> float:
        waits = []
        for source in self.sources:
            due = parse_iso(self.state.get(source.key)["next_due_at"])
            waits.append(0.0 if due is None else max(0.0, (due - now).total_seconds()))
        return min(waits) if waits else MAX_SLEEP_SECONDS

    # ---- one source's check (runs in a worker thread) ---------------------------------------------------------------------------------------------------
    def work(self, key: str) -> dict:
        with single_writer(self.lock_path) as acquired:
            if not acquired:
                return {"source": key, "ok": False, "busy": True}          # another run (the app loop or the scheduled task) is collecting: not a failure, not a retry
            return self._work(key)

    def _work(self, key: str) -> dict:
        source = BY_KEY.get(key) or next(s for s in self.sources if s.key == key)
        now = self.clock()
        record = self.state.get(key)
        attempt = int(record.get("retry_attempt") or 0)
        pending = record.get("pending_retry") or []
        only = pending if attempt and pending else None
        self.state.update(key, last_attempt_at=now.isoformat())
        try:
            data = self.runner(source.run, only)
        except Exception as exc:
            return self._failed(source, now, f"{type(exc).__name__}: {exc}"[:300], pending=pending if only else None, attempt=attempt)
        report = (data or {}).get("report") or {"failed": []}
        failed = list(report.get("failed", []))
        digest = outputs_digest(source.outputs, self.static)
        changed = digest != record["output_digest"]
        fields: dict = dict(last_check_at=now.isoformat(), checks=record["checks"] + 1, output_digest=digest)
        if changed:
            fields.update(dataset_revision=record["dataset_revision"] + 1, last_changed_at=now.isoformat())
            self._keep_history(source, now)
        if failed:
            return self._partial(source, now, failed, attempt, fields)
        self.state.update(key, **fields, last_success_at=now.isoformat(), failure_streak=0, last_error=None, parse_status="ok", retry_attempt=0, pending_retry=[],
                          builds=record["builds"] + 1, next_due_at=(now + DAILY).isoformat(), report_counts=_counts(report))
        self._write_coverage()
        return {"source": key, "ok": True, "changed": changed}

    def _write_coverage(self) -> None:
        """Rewrites the one human-readable coverage/error log from the published files (local only); a failure here never affects collection."""
        try:
            from app.services import early_vote_coverage

            early_vote_coverage.write(self.coverage_path or early_vote_coverage.OUT, self.static)
        except Exception:
            logger.exception("early vote coverage log was not written")

    def _next_retry(self, now: datetime, attempt: int) -> tuple[str, int]:
        """(next due, retry number) after a failed attempt: 30 min, 120 min, then the next daily check."""
        if attempt < len(RETRIES):
            return (now + RETRIES[attempt]).isoformat(), attempt + 1
        return (now + DAILY).isoformat(), 0

    def _failed(self, source: EarlyVoteSource, now: datetime, message: str, *, pending: list[str] | None, attempt: int) -> dict:
        record = self.state.get(source.key)
        due, next_attempt = self._next_retry(now, attempt)
        self.state.update(source.key, failure_streak=record["failure_streak"] + 1, last_error=message, parse_status="failed", next_due_at=due, retry_attempt=next_attempt,
                          pending_retry=(pending or []) if next_attempt else [])
        logger.warning("early vote source %s failed: %s", source.key, message)
        return {"source": source.key, "ok": False, "error": message}

    def _partial(self, source: EarlyVoteSource, now: datetime, failed: list[str], attempt: int, fields: dict) -> dict:
        record = self.state.get(source.key)
        due, next_attempt = self._next_retry(now, attempt)
        # a national-document failure has no single key to retry, so it re-runs the whole check
        pending = [] if any(k.startswith("national/") for k in failed) else failed
        self.state.update(source.key, **fields, failure_streak=record["failure_streak"] + 1, last_error=f"{len(failed)} failed: {', '.join(failed[:6])}", parse_status="partial",
                          builds=record["builds"] + 1, next_due_at=due, retry_attempt=next_attempt, pending_retry=pending if next_attempt else [])
        self._write_coverage()
        return {"source": source.key, "ok": False, "partial": True, "failed": failed}

    # ---- history ---------------------------------------------------------------------------------------------------------------------------------------
    def _keep_history(self, source: EarlyVoteSource, now: datetime) -> None:
        folder = self.history_dir / source.key
        try:
            folder.mkdir(parents=True, exist_ok=True)
            payload = {name: json.loads((self.static / name).read_text(encoding="utf-8")) for name in source.outputs}
            target = folder / f"{now.date().isoformat()}.json.gz"
            tmp = target.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8") as handle:
                json.dump({"source": source.key, "savedAt": now.isoformat(), "files": payload}, handle, ensure_ascii=False, separators=(",", ":"))
            tmp.replace(target)
            for old in sorted(folder.glob("*.json.gz"))[:-HISTORY_DAYS]:
                old.unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.exception("early vote history for %s was not kept", source.key)

    # ---- the loop and what pages/operators see ------------------------------------------------------------------------------------------------------------
    async def run_forever(self) -> None:
        await asyncio.to_thread(self.seed)
        self.started = True
        while True:
            now = self.clock()
            for source in self.due_sources(now):
                try:
                    await jobs.to_thread(f"early_vote:{source.key}", self.work, source.key)
                except Exception as exc:                          # one source must never stop the others
                    logger.exception("early vote source %s crashed", source.key)
                    self._failed(source, self.clock(), f"{type(exc).__name__}: {exc}"[:300], pending=None, attempt=0)
            wait = min(MAX_SLEEP_SECONDS, max(60.0, self.seconds_until_next(self.clock())))
            jobs.beat("early_vote", next_in_seconds=wait)
            await asyncio.sleep(wait)

    def revisions_public(self) -> dict:
        sources = {source.key: {"revision": self.state.get(source.key)["dataset_revision"], "changed_at": self.state.get(source.key)["last_changed_at"]} for source in self.sources}
        return {"revision": sum(entry["revision"] for entry in sources.values()), "sources": sources}

    def snapshot(self) -> dict:
        now = self.clock()
        lanes = {}
        for source in self.sources:
            record = self.state.get(source.key)
            due = parse_iso(record["next_due_at"])
            lanes[source.key] = {
                "label": source.label, "authority": source.authority, "next_check_at": record["next_due_at"], "overdue_seconds": round(max(0.0, (now - due).total_seconds())) if due and due < now else 0,
                "last_attempt_at": record["last_attempt_at"], "last_success_at": record["last_success_at"], "last_changed_at": record["last_changed_at"], "failure_streak": record["failure_streak"],
                "last_error": record["last_error"], "parse_status": record["parse_status"], "dataset_revision": record["dataset_revision"], "checks": record["checks"],
                "retry_attempt": record.get("retry_attempt") or 0, "pending_retry": record.get("pending_retry") or [], "counts": record.get("report_counts"),
            }
        return {"started": self.started, "now": now_iso(), "lanes": lanes, "unhealthy": [k for k, v in lanes.items() if v["failure_streak"] >= 3], "note": "Local Python only; no model calls."}


def _counts(report: dict) -> dict:
    return {key: len(value) for key, value in report.items()}


collector = EarlyVoteCollector()


def run_once(sources: tuple[str, ...] = ()) -> list[dict]:
    """One pass for a scheduler: seeds the clocks, runs every DUE source (or the named ones) once and returns the outcomes. Idempotent, nonoverlapping (single_writer) and safe to run when nothing is due."""
    collector.seed()
    now = collector.clock()
    keys = list(sources) or [source.key for source in collector.due_sources(now)]
    return [collector.work(key) for key in keys]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Early Voting Map collector (plain local Python; no model calls).")
    parser.add_argument("--once", action="store_true", help="run every due source once and exit (for Windows Task Scheduler)")
    parser.add_argument("--source", action="append", default=[], help="force this source key even if not due")
    args = parser.parse_args()
    outcomes = run_once(tuple(args.source))
    for outcome in outcomes:
        print(json.dumps(outcome))
    print(json.dumps(collector.snapshot()["lanes"], default=str)[:2000] if not outcomes else "")
