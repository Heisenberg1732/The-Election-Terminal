"""One source-aware work queue for every polling collector (improvements.txt, worldwide poll collection reform, stages 3-4 and 7).

It replaces fifteen independent "sleep for hours, rebuild everything" loops. For each source (a country's polling, plus the U.S. Wikipedia sweep) it keeps persistent checkpoints
(app/services/polling_state.py) and does the cheapest thing that can notice a new poll:

  1. ask Wikipedia for the latest revision ids of the pages the source reads (one batched request, app/services/wikipedia_revisions.py) and compare them with the revisions last ACCEPTED;
  2. only when one moved -- or when the daily reconciliation is due, or the source has never been built -- rebuild it, once, in a tracked worker thread;
  3. publish nothing new when the rebuilt files are identical (the dataset revision advances only when the content really changed), so an open page is only told about real news.

"Checked and nothing new" is a success; a failed check, a failed build and a failed parse are not, and none of them is read as "the poll was withdrawn": the last good files stay. Revisions fetched are
stored before the build and accepted only after it succeeds, so a parser failure stays retryable. A failing source backs off with jitter without delaying another country. Rosters (parties, candidates)
run on their own slower lane and never sit in front of a poll check. At most `WORKERS` sources run at once, each through JobRegistry.to_thread so shutdown can wait for them and no work blocks the event loop.

Wikipedia's own revision time is when a page was EDITED, not when a poll was published; the dataset revision here is when this app accepted a change. Neither is shown as a poll's date: fieldwork dates
stay as the poll tables give them.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from app.services import wikipedia_revisions as wiki
from app.services.job_registry import jobs
from app.services.polling_state import PollingState, parse_iso
from ingestion import polling_sources as registry

logger = logging.getLogger(__name__)

STATIC_DATA = Path(__file__).resolve().parent.parent / "static" / "data"
WORKERS = 4
TICK_SECONDS = 20
STAGGER_SECONDS = 30                      # a fresh state does not rebuild the whole world at once
BACKOFF_CAP = timedelta(hours=6)
US_KEY = "us"
US_DAILY_KEY = "us_daily"
US_ACTIVE_INTERVAL = timedelta(minutes=30)
US_DAILY_INTERVAL = timedelta(hours=6)    # the broad U.S. collector (state key stays "us_daily" so its persisted history carries over); elapsed UTC time, so a daylight-saving change never makes a gap
UNHEALTHY_AFTER_FAILURES = 3
VOLATILE_KEYS = {"builtAt", "fetched", "fetchedAt", "fetched_at", "generated", "generatedAt", "updatedAt", "asOf", "checkedAt", "lastUpdated"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---- what a rebuild published ----------------------------------------------------------------------------------------------------------------------------------------
def _strip(value):
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def outputs_digest(outputs: tuple[str, ...], base: Path = STATIC_DATA) -> str:
    """A digest of the published files with build timestamps left out, so a rebuild that changes nothing but the clock is not a new dataset revision."""
    h = hashlib.sha256()
    for name in outputs:
        path = base / name
        try:
            raw = path.read_bytes()
        except OSError:
            h.update(f"{name}:missing".encode())
            continue
        try:
            payload = json.dumps(_strip(json.loads(raw.decode("utf-8"))), sort_keys=True, ensure_ascii=False).encode("utf-8")
        except ValueError:
            payload = raw
        h.update(name.encode())
        h.update(hashlib.sha256(payload).digest())
    return h.hexdigest()


def latest_field_date(outputs: tuple[str, ...], base: Path = STATIC_DATA) -> str | None:
    """The newest fieldwork date among the published polls (what the polls say, never when they were collected)."""
    newest: str | None = None

    def walk(value):
        nonlocal newest
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("fieldDate", "field_date", "fieldEnd") and isinstance(item, str) and (newest is None or item > newest):
                    newest = item
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for name in outputs:
        try:
            walk(json.loads((base / name).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return newest


class PollingScheduler:
    def __init__(
        self,
        *,
        state: PollingState | None = None,
        sources: tuple[registry.PollingSource, ...] | None = None,
        revisions: Callable[[list[str]], dict[str, wiki.Revision]] = wiki.check_revisions,
        run: Callable[[str], object] | None = None,
        us_sweep: Callable[..., dict] | None = None,
        us_daily_sweep: Callable[..., dict] | None = None,
        static_data: Path = STATIC_DATA,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.state = state or PollingState()
        self.sources = sources if sources is not None else registry.SOURCES
        self.by_key = {source.key: source for source in self.sources}
        self.revisions = revisions
        self.run = run or (lambda path: registry.resolve(path)())
        self.us_sweep = us_sweep
        self.us_daily_sweep = us_daily_sweep
        self._us_import_lock = threading.Lock()
        self.static_data = static_data
        self.clock = clock
        self._running: set[str] = set()
        self._semaphore: asyncio.Semaphore | None = None
        self.started = False
        self.on_change: Callable[[dict], object] | None = None      # called (and awaited if it returns an awaitable) when a source published new data: the websocket nudge to open pages

    # ---- scheduling ---------------------------------------------------------------------------------------------------------------------------------------
    def lanes(self) -> list[tuple[str, str]]:
        """(lane key, kind) for every unit of work: each source's poll lane, its roster lane when it has one, and the U.S. lane."""
        out: list[tuple[str, str]] = [(source.key, "poll") for source in self.sources]
        out += [(f"{source.key}:roster", "roster") for source in self.sources if source.roster]
        out.append((US_KEY, "us"))
        out.append((US_DAILY_KEY, "us_daily"))
        return out

    def seed(self) -> None:
        """Staggers the first run of every lane that has never been scheduled, so a fresh start spreads its work out instead of rebuilding every country at once."""
        now = self.clock()
        for index, (key, _kind) in enumerate(self.lanes()):
            if self.state.get(key)["next_due_at"] is None:
                self.state.update(key, next_due_at=(now + timedelta(seconds=index * STAGGER_SECONDS)).isoformat())
        self._clamp_us_daily()

    def _clamp_us_daily(self) -> None:
        """A deadline persisted under the old 24-hour cadence is pulled in to the six-hour one: the lane is due no later than its last attempt plus the interval, so a restart catches up once
        immediately when the last attempt is already that old instead of waiting out the old deadline."""
        record = self.state.get(US_DAILY_KEY)
        attempt, due = parse_iso(record["last_attempt_at"]), parse_iso(record["next_due_at"])
        if attempt is None or due is None or record["failure_streak"]:
            return
        latest = attempt + US_DAILY_INTERVAL
        if due > latest:
            self.state.update(US_DAILY_KEY, next_due_at=latest.isoformat())          # already past: due at once

    def due_lanes(self, now: datetime) -> list[tuple[str, str]]:
        return [(key, kind) for key, kind in self.lanes() if key not in self._running and self.state.is_due(key, now)]

    def _interval(self, key: str, kind: str, today: date) -> timedelta:
        if kind == "us_daily":
            return US_DAILY_INTERVAL
        if kind == "roster":
            return registry.ROSTER_INTERVAL
        if kind == "us":
            return US_ACTIVE_INTERVAL if date(2026, 10, 1) <= today <= date(2026, 11, 20) else registry.QUIET_INTERVAL
        return self.by_key[key].interval(today)

    def _next_due(self, key: str, kind: str, now: datetime, streak: int) -> str:
        base = self._interval(key, kind, now.date())
        if kind == "us_daily" and streak == 0:
            return (now + base).isoformat()
        wait = base if streak == 0 else min(BACKOFF_CAP, base * (2 ** min(streak, 6)))
        return (now + wait + timedelta(seconds=random.uniform(0, wait.total_seconds() * 0.1))).isoformat()

    # ---- one lane's work (runs in a worker thread) -----------------------------------------------------------------------------------------------------
    def work(self, key: str, kind: str) -> dict:
        now = self.clock()
        self.state.update(key, last_attempt_at=now.isoformat())
        if kind == "roster":
            return self._work_roster(key, now)
        if kind in ("us", "us_daily"):
            # Both sources can contain the same survey. Serialize their
            # read/check/insert transactions so deduplication sees each commit.
            with self._us_import_lock:
                return self._work_us(now) if kind == "us" else self._work_us_daily(now)
        return self._work_poll(self.by_key[key], now)

    def _fail(self, key: str, kind: str, now: datetime, error: Exception | str, *, parse: bool = False) -> dict:
        record = self.state.get(key)
        streak = record["failure_streak"] + 1
        message = f"{type(error).__name__}: {error}"[:300] if isinstance(error, Exception) else str(error)[:300]
        self.state.update(key, failure_streak=streak, last_error=message, parse_status="failed" if parse else record["parse_status"], next_due_at=self._next_due(key, kind, now, streak))
        logger.warning("polling lane %s failed (%d in a row): %s", key, streak, message)
        return {"lane": key, "ok": False, "error": message}

    def _work_roster(self, key: str, now: datetime) -> dict:
        source = self.by_key[key.split(":")[0]]
        try:
            for path in source.roster:
                registry.resolve(path)()
        except Exception as exc:
            return self._fail(key, "roster", now, exc)
        self.state.update(key, last_success_at=now.isoformat(), last_check_at=now.isoformat(), failure_streak=0, last_error=None, builds=self.state.get(key)["builds"] + 1,
                          next_due_at=self._next_due(key, "roster", now, 0))
        return {"lane": key, "ok": True, "ran": True}

    def _work_poll(self, source: registry.PollingSource, now: datetime) -> dict:
        key = source.key
        record = self.state.get(key)
        fetched: dict[str, int] = {}
        check_error: Exception | None = None
        try:
            found = self.revisions(list(source.wiki_pages()))
            fetched = {title: rev.revid for title, rev in found.items() if rev.revid is not None}
        except wiki.RevisionCheckError as exc:
            check_error = exc
        last_build = parse_iso(record.get("last_build_at"))
        reconcile_due = last_build is None or now - last_build >= registry.RECONCILE_INTERVAL
        moved = [title for title, revid in fetched.items() if record["accepted_revisions"].get(title) != revid]
        if not (moved or reconcile_due):
            if check_error is not None:                              # a failed CHECK: not evidence of anything, and the daily rebuild is not yet due
                return self._fail(key, "poll", now, check_error)
            self.state.update(key, last_success_at=now.isoformat(), last_check_at=now.isoformat(), failure_streak=0, last_error=None, checks=record["checks"] + 1,
                              next_due_at=self._next_due(key, "poll", now, 0))
            return {"lane": key, "ok": True, "ran": False, "changed": False}
        self.state.update(key, fetched_revisions=fetched)             # remembered BEFORE the build; accepted only once the build succeeds
        try:
            self.run(source.run)
        except Exception as exc:
            return self._fail(key, "poll", now, exc, parse=True)
        digest = outputs_digest(source.outputs, self.static_data)
        changed = digest != record["output_digest"]
        accepted = {**record["accepted_revisions"], **fetched}
        fields = dict(
            accepted_revisions=accepted, output_digest=digest, last_build_at=now.isoformat(), last_success_at=now.isoformat(), last_check_at=now.isoformat(), parse_status="ok",
            failure_streak=0, last_error=None, builds=record["builds"] + 1, checks=record["checks"] + 1, latest_field_date=latest_field_date(source.outputs, self.static_data),
            next_due_at=self._next_due(key, "poll", now, 0),
        )
        if changed:
            fields.update(dataset_revision=record["dataset_revision"] + 1, last_changed_at=now.isoformat())
        self.state.update(key, **fields)
        return {"lane": key, "ok": True, "ran": True, "changed": changed, "moved_pages": moved}

    def _work_us_daily(self, now: datetime) -> dict:
        if self.us_daily_sweep is None:
            from ingestion.collect_us_polls import main

            self.us_daily_sweep = lambda: main(full=None)             # routine runs read the feed heads; a complete reconciliation runs once a day
        record = self.state.get(US_DAILY_KEY)
        try:
            summary = self.us_daily_sweep()
            if not any(s.get("status") == "ok" for s in summary.get("sources", {}).values()):
                raise RuntimeError("no U.S. polling source completed; inspect the collection report")
        except Exception as exc:
            result = self._fail(US_DAILY_KEY, "us_daily", self.clock(), exc, parse=True)
            published = getattr(exc, "partial_inserted", 0)           # polls committed before the sweep raised are real: announce them now
            if published:
                self.state.update(US_DAILY_KEY, dataset_revision=self.state.get(US_DAILY_KEY)["dataset_revision"] + 1, last_changed_at=self.clock().isoformat())
                result.update(changed=True, inserted=published)
            return result
        done = self.clock()                                           # when the work FINISHED, not when the worker started
        changed = summary.get("inserted", 0) > 0 or summary.get("corrections", 0) > 0
        partial = bool(summary.get("errors"))
        sources = dict(record.get("us_sources", {}))
        for label, info in summary.get("sourceHealth", {}).items():
            prior = sources.get(label, {})
            ok = info.get("status") == "ok"
            sources[label] = {**prior, **info, "last_success_at": done.isoformat() if ok else prior.get("last_success_at"),
                              "failure_streak": 0 if ok else prior.get("failure_streak", 0) + 1}
        self.state.update(US_DAILY_KEY, last_success_at=done.isoformat(), last_check_at=done.isoformat(), last_build_at=done.isoformat(),
            last_changed_at=done.isoformat() if changed else record["last_changed_at"], dataset_revision=record["dataset_revision"] + int(changed),
            parse_status="partial" if partial else "ok", failure_streak=0, last_error=f"{len(summary['errors'])} sources unavailable; see data/us_poll_collection_report.json" if partial else None,
            builds=record["builds"] + 1, checks=record["checks"] + 1, us_sources=sources, rejected_rows=record["rejected_rows"] + sum((summary.get("rejected") or {}).values()),
            next_due_at=(done + US_DAILY_INTERVAL).isoformat() if partial else self._next_due(US_DAILY_KEY, "us_daily", done, 0))
        return {"lane": US_DAILY_KEY, "ok": True, "changed": changed, "partial": partial, "inserted": summary.get("inserted", 0)}

    def _work_us(self, now: datetime) -> dict:
        """The U.S. Wikipedia sweep, page by page: the pages it read (and the races on each) are remembered with their revision, so a check only re-reads the pages that moved."""
        if self.us_sweep is None:
            from ingestion import load_wikipedia_polls as sweep_module

            self.us_sweep = sweep_module.main
        record = self.state.get(US_KEY)
        pages: dict[str, dict] = record.get("us_pages") or {}
        last_build = parse_iso(record.get("last_build_at"))
        reconcile_due = last_build is None or not pages or now - last_build >= registry.RECONCILE_INTERVAL
        moved: list[str] = []
        fetched: dict[str, int] = {}
        if pages and not reconcile_due:
            try:
                found = self.revisions(list(pages))
            except wiki.RevisionCheckError as exc:
                return self._fail(US_KEY, "us", now, exc)
            fetched = {title: rev.revid for title, rev in found.items() if rev.revid is not None}
            moved = [title for title, revid in fetched.items() if pages[title].get("revid") != revid]
            if not moved:
                self.state.update(US_KEY, last_success_at=now.isoformat(), last_check_at=now.isoformat(), failure_streak=0, last_error=None, checks=record["checks"] + 1,
                                  next_due_at=self._next_due(US_KEY, "us", now, 0))
                return {"lane": US_KEY, "ok": True, "ran": False, "changed": False}
        race_ids = None if reconcile_due else sorted({rid for title in moved for rid in pages[title]["races"]})
        try:
            summary = self.us_sweep(None, None, False, race_ids=race_ids)
        except Exception as exc:
            return self._fail(US_KEY, "us", now, exc, parse=True)
        new_pages = dict(pages)
        for title, info in (summary or {}).get("pages", {}).items():
            new_pages[title] = info
        inserted = (summary or {}).get("inserted", 0)
        fields = dict(us_pages=new_pages, last_build_at=now.isoformat() if reconcile_due else record.get("last_build_at"), last_success_at=now.isoformat(), last_check_at=now.isoformat(),
                      parse_status="ok", failure_streak=0, last_error=None, builds=record["builds"] + 1, checks=record["checks"] + 1, rejected_rows=(summary or {}).get("skipped_uncertain", 0) + record["rejected_rows"],
                      next_due_at=self._next_due(US_KEY, "us", now, 0))
        if inserted:
            fields.update(dataset_revision=record["dataset_revision"] + 1, last_changed_at=now.isoformat())
        self.state.update(US_KEY, **fields)
        return {"lane": US_KEY, "ok": True, "ran": True, "changed": bool(inserted), "moved_pages": moved}

    # ---- the loop -----------------------------------------------------------------------------------------------------------------------------------------
    async def _guarded(self, key: str, kind: str) -> None:
        assert self._semaphore is not None
        self._running.add(key)
        try:
            async with self._semaphore:
                outcome = await jobs.to_thread(f"polling:{key}", self.work, key, kind)
            if outcome.get("changed") and self.on_change is not None:
                nudge = self.on_change(self.revisions_public())
                if asyncio.iscoroutine(nudge):
                    await nudge
        except Exception:
            logger.exception("polling lane %s crashed", key)
            self._fail(key, kind, self.clock(), "the worker crashed")
        finally:
            self._running.discard(key)

    async def tick(self) -> int:
        """Starts every due lane (at most WORKERS run at once) and returns how many were started."""
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(WORKERS)
        due = self.due_lanes(self.clock())
        for key, kind in due:
            asyncio.create_task(self._guarded(key, kind), name=f"polling:{key}")
        return len(due)

    async def run_forever(self) -> None:
        await asyncio.to_thread(self.seed)
        self.started = True
        while True:
            try:
                await self.tick()
                jobs.beat("polling_scheduler", next_in_seconds=TICK_SECONDS)
            except Exception as exc:                                  # the scheduler itself must outlive any one lane
                logger.exception("polling scheduler tick failed")
                jobs.beat("polling_scheduler", error=exc, next_in_seconds=TICK_SECONDS)
            await asyncio.sleep(TICK_SECONDS)

    # ---- what the API and the operators see ---------------------------------------------------------------------------------------------------------------
    def revisions_public(self) -> dict:
        """The light document an open page checks: a dataset revision per source (advancing only when published data really changed) with the API paths it feeds."""
        out: dict[str, dict] = {}
        for source in self.sources:
            record = self.state.get(source.key)
            out[source.key] = {"revision": record["dataset_revision"], "changed_at": record["last_changed_at"], "country": source.country, "outputs": list(source.outputs), "api_prefixes": list(source.api_prefixes)}
        us = self.state.get(US_KEY)
        out[US_KEY] = {"revision": us["dataset_revision"], "changed_at": us["last_changed_at"], "country": "USA", "outputs": [], "api_prefixes": ["/api/state/", "/api/generic-ballot/"]}
        daily = self.state.get(US_DAILY_KEY)
        out[US_DAILY_KEY] = {"revision": daily["dataset_revision"], "changed_at": daily["last_changed_at"], "country": "USA", "outputs": [],
            "api_prefixes": ["/api/state/", "/api/generic-ballot/", "/api/topic-poll/"]}
        return {"revision": sum(entry["revision"] for entry in out.values()), "sources": out}

    @staticmethod
    def _us_source_staleness(record: dict, now: datetime) -> dict:
        """Each configured U.S. source on its own: a lane that succeeded because ONE source did must not hide another that has been failing or silent."""
        out = {}
        for label, info in sorted((record.get("us_sources") or {}).items()):
            ok = parse_iso(info.get("last_success_at"))
            out[label] = {**info, "stale_hours": round((now - ok).total_seconds() / 3600, 1) if ok else None,
                          "stale": ok is None or now - ok > US_DAILY_INTERVAL * 2 + timedelta(minutes=30)}
        return out

    def snapshot(self) -> dict:
        now = self.clock()
        lanes = {}
        unhealthy = []
        for key, kind in self.lanes():
            record = self.state.get(key)
            due = parse_iso(record["next_due_at"])
            queue_age = max(0.0, (now - due).total_seconds()) if due and due < now else 0.0
            source = self.by_key.get(key.split(":")[0]) if kind not in ("us", "us_daily") else None
            lanes[key] = {
                "kind": kind, "country": source.country if source else ("USA" if kind in ("us", "us_daily") else None), "phase": source.phase(now.date()) if source and kind == "poll" else None,
                "next_check_at": record["next_due_at"], "last_attempt_at": record["last_attempt_at"], "last_success_at": record["last_success_at"], "last_changed_at": record["last_changed_at"],
                "failure_streak": record["failure_streak"], "last_error": record["last_error"], "parse_status": record["parse_status"], "queue_age_seconds": round(queue_age),
                "dataset_revision": record["dataset_revision"], "latest_field_date": record.get("latest_field_date"), "checks": record["checks"], "builds": record["builds"],
                "rejected_rows": record["rejected_rows"], "running": key in self._running,
                "direct_sources_verified": len(source.direct_sources) if source else 0,
            }
            if kind == "us_daily":
                lanes[key]["sources"] = self._us_source_staleness(record, now)
            if record["failure_streak"] >= UNHEALTHY_AFTER_FAILURES:
                unhealthy.append(key)
        return {
            "started": self.started, "workers": WORKERS, "unhealthy_lanes": unhealthy, "lanes": lanes, "in_flight": sorted(self._running),
            "unsupported_us_categories": list(registry.UNSUPPORTED_US_CATEGORIES),
            "note": "Every country source reads Wikipedia's opinion-polling table; a pollster's own feed is enabled only once verified (direct_sources_verified). A lane with repeated failures is unhealthy even though its task is alive.",
        }


scheduler = PollingScheduler()
