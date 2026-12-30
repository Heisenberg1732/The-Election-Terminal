"""Builds app/static/data/early_vote_nbc.json: NBC News's statewide early-vote figures (see app/services/nbc_early_vote_client.py) for every state NBC has an early-vote block for.

Statewide only -- NBC publishes no county breakdown. Retention follows build_early_vote.py: a state's last good figures are never dropped because a check failed (status `kept_unavailable`, reported
for an independent retry) or came back empty (`kept_not_returned`: no answer is not withdrawal); each state carries its own `checkedAt`. NBC's own `last_modified` stays on the figures. The party
split's origin (`party_source`: the state's registration versus TargetSmart's model) is kept and shown. The file is written atomically.

Run: python -m ingestion.build_early_vote_nbc
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from app.services import nbc_early_vote_client as nbc
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "early_vote_nbc.json"
SOURCE = {"name": "NBC News early vote tracker (voter-file data from TargetSmart)", "url": "https://www.nbcnews.com/politics/2026-elections/early-vote"}
OK, KEPT_UNAVAILABLE, KEPT_NOT_RETURNED = "ok", "kept_unavailable", "kept_not_returned"


def _previous(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def build(states: list[tuple[str, str]], *, previous: dict | None = None, fetch: Callable = nbc.fetch_state, now: datetime | None = None, only: Iterable[str] | None = None) -> dict:
    """`states` = [(abbr, name)]; `only` re-checks just those abbreviations (the rest carry over untouched)."""
    old = (previous or {}).get("states", {})
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    only_keys = set(only) if only is not None else None
    out: dict[str, dict] = dict(old)
    report: dict = {"fresh": [], "unchanged": [], "kept_unavailable": [], "kept_not_returned": [], "absent": [], "failed": []}
    for abbr, name in states:
        if only_keys is not None and abbr not in only_keys:
            continue
        try:
            facts = fetch(name, etag=(old.get(abbr) or {}).get("etag"))
        except nbc.NbcEarlyVoteError as exc:
            logger.warning("NBC early vote %s: %s (keeping last good)", abbr, exc)
            report["failed"].append(abbr)
            if abbr in old:
                out[abbr] = {**old[abbr], "status": KEPT_UNAVAILABLE, "checkedAt": stamp, "error": str(exc)[:200]}
                report["kept_unavailable"].append(abbr)
            continue
        if facts is nbc.NOT_MODIFIED and abbr in old:             # the server confirmed nothing changed: no download, only the check time moves
            out[abbr] = {**old[abbr], "status": OK, "checkedAt": stamp}
            report["unchanged"].append(abbr)
            continue
        if facts is None or facts is nbc.NOT_MODIFIED:
            if abbr in old:
                out[abbr] = {**old[abbr], "status": KEPT_NOT_RETURNED, "checkedAt": stamp}
                report["kept_not_returned"].append(abbr)
            else:
                report["absent"].append(abbr)
            continue
        out[abbr] = {**facts, "status": OK, "checkedAt": stamp}
        report["fresh"].append(abbr)
    return {"builtAt": stamp, "source": SOURCE, "states": out, "report": {key: sorted(value) for key, value in report.items()}}


def main(path: Path = OUT, only: Iterable[str] | None = None) -> dict:
    from app.db import SessionLocal
    from app.models.election import State
    from app.services.local_places import LOCAL_PLACE_FIPS

    db = SessionLocal()
    try:
        states = sorted((s.abbr, s.name) for s in db.query(State).all() if s.fips not in LOCAL_PLACE_FIPS)      # NBC has no page for a city
    finally:
        db.close()
    data = build(states, previous=_previous(path), only=only)
    if not data["states"]:
        raise RuntimeError("NBC returned no early-vote states and none were kept")
    atomic_write_json(path, data)
    return data


if __name__ == "__main__":
    result = main()
    print(f"wrote {OUT}: {len(result['states'])} states; fresh {len(result['report']['fresh'])}, failed {len(result['report']['failed'])}")
