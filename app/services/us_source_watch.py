"""Recurring discovery of the November 3, 2026 U.S. general-election results sources (the source registry of ingestion/us_2026_results_sources.py).

Most states publish their general-election feed (a Clarity/Enhanced Voting election id, an ENR portal, a bulk file) only days or hours before the polls close, and Ohio's report starts as a test feed.
Nothing here PROMOTES a source: it re-runs the registry's own discovery readers (Enhanced Voting listings, Clarity election lists, the NCSBE precinct file, Ohio's XML, the portal fingerprints),
rewrites the registry and gap report, and logs every state whose evidence changed, so a feed that appears is noticed within the hour instead of at the next manual audit. A feed is still only used
once its provider is verified for generals and (for the vendor platforms) its election row is in enhanced_voting_elections.csv / clarity_elections.csv.

Cadence: every six hours until Nov 1 UTC, then hourly through Nov 10 UTC. Dated production feeds remain valid when counting starts; test/unknown environments are never promoted. Each reader is bounded and a failed reader does not stop the others.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from ingestion import us_2026_results_sources as registry_tools

logger = logging.getLogger(__name__)

HOURLY_FROM = datetime(2026, 11, 1, tzinfo=timezone.utc)
STOP_AT = datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)

READERS = (
    ("enhanced_voting", registry_tools.discover_enhanced_voting_general),
    ("clarity", registry_tools.discover_clarity_general),
    ("ncsbe", registry_tools.discover_ncsbe_general),
    ("ohio", registry_tools.discover_ohio_general),
)


def next_interval(now: datetime) -> timedelta:
    if now < HOURLY_FROM:
        return timedelta(hours=6)
    return timedelta(hours=1) if now < STOP_AT else timedelta(days=1)


def readiness_snapshot(registry: dict) -> dict[str, str]:
    return {e["abbr"]: e.get("readiness", "") for e in registry["jurisdictions"]}


def run_once() -> list[str]:
    """One discovery cycle. Returns the log lines (state + what changed)."""
    registry = registry_tools.load_registry()
    before = readiness_snapshot(registry)
    lines: list[str] = []
    for name, reader in READERS:
        try:
            lines += [f"{name}: {line}" for line in reader(registry)]
        except Exception as exc:                                              # one source down must not stop the others
            lines.append(f"{name}: reader failed ({type(exc).__name__}: {exc})")
    registry_tools.write_registry(registry)
    (registry_tools.REPORT_PATH).write_text(registry_tools.render_report(registry), encoding="utf-8")
    after = readiness_snapshot(registry)
    changed = {abbr: (before[abbr], after[abbr]) for abbr in after if before.get(abbr) != after[abbr]}
    if changed:
        logger.warning("US general-election source readiness changed: %s", json.dumps(changed))
    logger.info("US source watch cycle done (%d reader lines)", len(lines))
    return lines


async def run_forever() -> None:
    while True:
        try:
            if datetime.now(timezone.utc) < STOP_AT:
                await asyncio.to_thread(run_once)
        except Exception:
            logger.exception("US source watch cycle failed")
        await asyncio.sleep(next_interval(datetime.now(timezone.utc)).total_seconds())
