"""Persistent January 1, 2027 midterm grading job; ordinary Python, no AI calls.

The app loop and Windows task share an OS-owned lock. Missed runs catch up;
unsettled results retry daily; unchanged evidence never creates another version.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "ingestion" / "poll_score_refresh_schedule.json"
STATE_PATH = ROOT / "data" / "poll_score_refresh_2026.json"
LOCK_PATH = ROOT / "data" / "poll_score_refresh_2026.lock"
logger = logging.getLogger(__name__)


@contextlib.contextmanager
def single_writer(path):
    """Kernel lock releases on crashes; a leftover file is harmless."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def evidence_digest(pairs):
    # Receipt timestamps/row ids can advance without a single vote changing.
    fields = ("key", "label", "survey", "field", "sample_size", "url", "contest", "election", "ballot", "location", "names", "parties", "poll", "actual")
    payload = [{k: pair[k] for k in fields} for pair in sorted(pairs, key=lambda p: p["key"])]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _backup(db, folder):
    bind = db.get_bind()
    if bind.dialect.name != "sqlite" or not bind.url.database or bind.url.database == ":memory:":
        return None
    path = folder / "before_2026_grading.sqlite"
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".partial")
        with sqlite3.connect(str(bind.url.database)) as source:
            with sqlite3.connect(temporary) as target:
                source.backup(target)
        os.replace(temporary, path)
    return str(path)


def run_once(session_factory=None, *, now=None, config_path=CONFIG_PATH, state_path=STATE_PATH, lock_path=LOCK_PATH):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("scheduler clock must include a timezone")
    config = _read(config_path)
    due = datetime.fromisoformat(config["runAt"])
    if due.tzinfo is None:
        raise ValueError("scheduled time must include an explicit UTC offset")
    if not config["enabled"] or now < due:
        return {"status": "scheduled", "run_at": config["runAt"], "timezone": config["timezone"]}
    with single_writer(lock_path) as held:
        if not held:
            return {"status": "busy"}
        state = _read(state_path)
        next_due = state.get("next_attempt_at")
        if state.get("status") == "complete" or (next_due and now < datetime.fromisoformat(next_due)):
            return state
        if session_factory is None:
            from app.db import SessionLocal
            session_factory = SessionLocal
        state.update({"job": "midterm_poll_scores_2026", "run_at": config["runAt"], "last_attempt_at": now.isoformat(),
                      "attempts": state.get("attempts", 0) + 1})
        try:
            from app.models.polling_history import RatingVersion
            from ingestion import archive_completed_2026_polls as archive
            from ingestion import rate_pollsters

            with session_factory() as db:
                try:
                    pairs, coverage = archive.collect(db, now)
                    digest = evidence_digest(pairs)
                    marker = f"[midterms2026:{digest}]"
                    previous = db.query(RatingVersion).filter(RatingVersion.data_note.contains(marker)).first()
                    changed = pairs and state.get("digest") != digest and previous is None
                    if changed:
                        state["backup"] = _backup(db, state_path.parent / "poll_score_refresh_backups")
                        archive.archive(db, pairs)
                        note = (f"Historical polling archive through 2025 plus {len(pairs)} matched 2026 poll/result comparisons; "
                                f"{len(coverage['pending'])} result targets remain pending. 2026 outcomes require provider-final complete candidate shares, "
                                "a coherent latest result batch and a post-canvass recheck; projections and partial county sums are excluded. "
                                "Source polls are preserved raw; overseas/postal/recount gaps are not filled with estimates. "
                                "Earlier history retains FiveThirtyEight (CC BY 4.0) and Silver Bulletin free-data attribution. " + marker)
                        publication = rate_pollsters.publish(db, now.date(), data_note=note)
                        state.update(digest=digest, rating_version=publication["version"], last_changed_at=now.isoformat())
                        atomic_write_json(state_path.parent / "poll_score_refresh_history" / f"version_{publication['version']}.json",
                                          {"publication": publication, "coverage": coverage, "pairs": pairs})
                    elif previous is not None:
                        state.update(digest=digest, rating_version=previous.id)
                    else:
                        db.rollback()
                except Exception:
                    db.rollback()
                    raise
            settled = not coverage["pending"] and bool(pairs)
            watch_until = datetime.fromisoformat(config["watchUntil"])
            state.update(status="complete" if settled and now >= watch_until else "watching" if settled else "waiting_for_final_results",
                         coverage=coverage, last_success_at=now.isoformat(), last_error=None,
                         next_attempt_at=None if settled and now >= watch_until else (now + timedelta(hours=config["retryHours"])).isoformat())
        except Exception as exc:
            logger.exception("Scheduled 2026 poll-score refresh failed")
            state.update(status="error", last_error=f"{type(exc).__name__}: {exc}", next_attempt_at=(now + timedelta(hours=1)).isoformat())
        atomic_write_json(state_path, state)
        return state


async def run_forever(session_factory):
    from app.services.job_registry import jobs

    while True:
        result = await jobs.to_thread("poll_score_refresh", run_once, session_factory)
        error = RuntimeError(result["last_error"]) if result.get("status") == "error" else None
        jobs.beat("poll_score_refresh", error=error, next_in_seconds=15 * 60)
        await asyncio.sleep(15 * 60)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Check the persistent schedule and run only if due")
    parser.parse_args()
    result = run_once()
    if result["status"] == "scheduled" and not STATE_PATH.exists():
        atomic_write_json(STATE_PATH, result)
    print(json.dumps(result, indent=2))
    return 1 if result["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
