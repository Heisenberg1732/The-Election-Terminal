"""Builds app/static/data/gambia_polls.json from ingestion/gambia_polls.json, the published surveys of The Gambia's presidential election of 5 December
2026 (each with the page that reports it). Same shape as serbia_presidential_polls.json: every poll, plus an unweighted mean per candidate over the polls in
the last AVERAGE_WINDOW_DAYS before the newest one. A candidate a survey gave no figure for is left out of it, never counted as zero. Polling is over, so
nothing refreshes this file.

Usage:
  python -m ingestion.build_gambia_polls
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.gambia_candidates import CANDIDATES

SEED_PATH = Path(__file__).resolve().parent / "gambia_polls.json"
OUT_PATH = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "gambia_polls.json"
AVERAGE_WINDOW_DAYS = 60
_BY_NAME = {c["name"]: c for c in CANDIDATES}


def build(seed: dict) -> dict:
    polls = sorted(seed["polls"], key=lambda p: p["fieldDate"], reverse=True)
    unknown = {name for p in polls for name in p["candidatePct"]} - set(_BY_NAME)
    if unknown:
        raise ValueError(f"a poll names someone who is not on the ballot: {sorted(unknown)}")
    cutoff = (date.fromisoformat(polls[0]["fieldDate"]) - timedelta(days=AVERAGE_WINDOW_DAYS)).isoformat()
    window = [p for p in polls if p["fieldDate"] >= cutoff]
    shares: dict[str, list[float]] = {}
    for poll in window:
        for name, pct in poll["candidatePct"].items():
            shares.setdefault(name, []).append(pct)
    averaged = sorted(
        ({"party": name, "fullName": name, "avgPct": round(sum(v) / len(v), 2), "pollCount": len(v), "color": _BY_NAME[name]["color"],
          "photo": portrait_manifest.canonical_for(name)} for name, v in shares.items()),
        key=lambda a: -a["avgPct"],
    )
    return {
        "averaged": averaged,
        "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
        "note": seed.get("note"),
        "polls": [{"pollster": p["pollster"], "fieldDate": p["fieldDate"], "fieldDateRaw": p["fieldDateRaw"], "sampleSize": p.get("sampleSize"),
                   "partyPct": p["candidatePct"], "sourceUrl": p["sourceUrl"]} for p in polls],
    }


def main() -> None:
    data = build(json.loads(SEED_PATH.read_text(encoding="utf-8")))
    atomic_write_json(OUT_PATH, data)
    print(f"Wrote gambia_polls.json ({len(data['polls'])} polls, {len(data['averaged'])} candidates)")


if __name__ == "__main__":
    main()
