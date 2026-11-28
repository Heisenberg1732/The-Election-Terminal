"""Builds app/static/data/early_vote.json: 2026 early-vote counts by state and county (the data behind Data Maps & Tools -> Early Voting Map).

Source: civicAPI's free Early Vote Tracker (app/services/civicapi_early_vote.py), which collects each state's own published early-voting file. Per state and category (`requested` mail ballots,
`returned` mail ballots, `inperson` early votes) it keeps the statewide total and, where the state publishes it, each county's, split by the voter's REGISTERED PARTY. These are BALLOTS BY
REGISTERED PARTY -- never how anyone voted -- and a state only publishes some categories and some splits; what a state does not publish is simply absent here, never filled in.

Retention (improvements.txt, U.S. early voting expansion, stage B): nothing already collected is dropped because one check failed or came back empty. Every state/category keeps ITS OWN
`snapshotDate` (the date the source gave the numbers), `checkedAt` (when this app last looked) and a `status`:
  ok               -- fetched this run;
  kept_unavailable -- the fetch failed (network/server error): the last good numbers are kept, labelled by their original snapshotDate, and the key is reported for an independent retry;
  kept_not_returned-- the source answered "nothing" (HTTP 404 / empty): that does not prove the data was withdrawn, so the last good numbers stay, unconfirmed;
A state or category never seen stays absent (never zero). A real all-zero answer is stored as the zeros it is. The state set is the UNION of the national document and what was kept, so a partial
national response cannot erase a state. `report` summarises the outcome so a caller can retry only what failed (`only=` re-fetches just those "ST/category" keys).

Run: python -m ingestion.build_early_vote
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from app.services import civicapi_early_vote as civic
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "early_vote.json"
SOURCE = {"name": "civicAPI Early Vote Tracker", "url": "https://civicapi.org/early-vote", "note": "Each state's own published early-voting file, collected by civicAPI."}
OK, KEPT_UNAVAILABLE, KEPT_NOT_RETURNED = "ok", "kept_unavailable", "kept_not_returned"


def _previous(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def build(
    *,
    previous: dict | None = None,
    national: Callable = civic.fetch_national,
    state: Callable = civic.fetch_state,
    now: datetime | None = None,
    only: Iterable[str] | None = None,
) -> dict:
    previous = previous or {}
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    only_keys = set(only) if only is not None else None
    old_states = previous.get("states", {})
    report: dict = {"fresh": [], "kept_unavailable": [], "kept_not_returned": [], "absent": [], "failed": []}

    nat: dict[str, dict | None] = {}
    if only_keys is None:                                          # a targeted retry does not re-read the national documents
        for category in civic.CATEGORIES:
            try:
                nat[category] = national(category)
            except civic.EarlyVoteFetchError as exc:
                logger.warning("early vote national/%s: %s (keeping last good)", category, exc)
                nat[category] = None
                report["failed"].append(f"national/{category}")
    codes = set(old_states)
    for doc in nat.values():
        if doc:
            codes |= set(doc["states"])
    if only_keys:
        codes |= {key.split("/")[0] for key in only_keys}

    states: dict[str, dict] = {}
    for code in sorted(codes):
        categories: dict[str, dict] = dict(old_states.get(code, {}).get("categories", {}))      # last good first; replaced only by something verified
        for category in civic.CATEGORIES:
            key = f"{code}/{category}"
            if only_keys is not None and key not in only_keys:
                continue
            prior = categories.get(category)
            try:
                doc = state(code, category)
            except civic.EarlyVoteFetchError as exc:
                logger.warning("early vote %s: %s (keeping last good)", key, exc)
                report["failed"].append(key)
                if prior:
                    categories[category] = {**prior, "status": KEPT_UNAVAILABLE, "checkedAt": stamp, "error": str(exc)[:200]}
                    report["kept_unavailable"].append(key)
                continue
            if doc is None:
                national_doc = nat.get(category)
                if prior and (prior.get("counties") or not (national_doc and code in national_doc["states"])):
                    categories[category] = {**prior, "status": KEPT_NOT_RETURNED, "checkedAt": stamp}      # "no answer" is not "withdrawn"
                    report["kept_not_returned"].append(key)
                elif national_doc and code in national_doc["states"]:                                       # in the national document with no state detail: statewide numbers only
                    categories[category] = {"snapshotDate": national_doc["snapshot_date"], "checkedAt": stamp, "status": OK, "statewide": national_doc["states"][code], "counties": {}}
                    report["fresh"].append(key)
                else:
                    report["absent"].append(key)
                continue
            national_doc = nat.get(category)
            statewide = doc["statewide"] or (national_doc["states"].get(code, {}) if national_doc else {})
            categories[category] = {"snapshotDate": doc["snapshot_date"], "checkedAt": stamp, "status": OK, "statewide": statewide, "counties": doc["regions"]}
            report["fresh"].append(key)
        if categories:
            states[code] = {"categories": categories}

    snapshots = [block.get("snapshotDate") for entry in states.values() for block in entry["categories"].values() if block.get("snapshotDate")]
    return {
        "builtAt": stamp,
        "snapshotDate": max(snapshots, default=previous.get("snapshotDate")),
        "source": SOURCE,
        "caveat": "Ballots by the voter's registered party where the state publishes it. Not votes by candidate, and not every state publishes every count.",
        "states": states,
        "report": {key: sorted(value) for key, value in report.items()},
    }


def main(path: Path = OUT, only: Iterable[str] | None = None) -> dict:
    data = build(previous=_previous(path), only=only)
    if not data["states"]:
        raise RuntimeError("civicAPI returned no early-vote states and none were kept")
    atomic_write_json(path, data)
    return data


if __name__ == "__main__":
    result = main()
    report = result["report"]
    print(f"wrote {OUT}: {len(result['states'])} states, snapshot {result['snapshotDate']}; fresh {len(report['fresh'])}, kept {len(report['kept_unavailable']) + len(report['kept_not_returned'])}, failed {len(report['failed'])}")
