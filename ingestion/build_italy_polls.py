"""Builds app/static/data/italy_polls.json from real, sourced Wikipedia polling for Italy's next general election
(see app/services/italy_polling_client.py for the source and table handling).

Same shape as spain_polls.json (every poll, plus an unweighted mean per party), with each party's full name,
colour, leader and leader photo from italy_parties.json (ingestion/build_italy_parties.py). The mean covers the
polls of the last AVERAGE_WINDOW_DAYS before the newest poll; a party a poll does not list is "not polled", never
zero. Seat projections on the source page depend on which electoral law applies (the current Rosatellum or the
proposed Stabilicum), so none is collected: only vote intention.

Usage: python -m ingestion.build_italy_polls
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from app.services import italy_polling_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path("app/static/data")
AVERAGE_WINDOW_DAYS = 30
NEUTRAL = "#8a8f98"


def parties_by_abbr() -> dict[str, dict]:
    path = STATIC_DATA_DIR / "italy_parties.json"
    if not path.exists():
        return {}
    return {p["abbr"]: p for p in json.loads(path.read_text(encoding="utf-8"))["parties"]}


def _poll_json(poll: client.ItalyPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "sampleSize": poll.sample_size,
        "partyPct": poll.party_pct,
        "sourceUrl": poll.source_url,
    }


def build(polls: list[client.ItalyPoll]) -> dict:
    meta = parties_by_abbr()
    dated = sorted((p for p in polls if p.field_date), key=lambda p: p.field_date, reverse=True)
    newest = dated[0].field_date if dated else None
    window = [p for p in dated if p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)] if newest else []
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in window:
        for abbr, pct in poll.party_pct.items():
            sums[abbr] = sums.get(abbr, 0.0) + pct
            counts[abbr] = counts.get(abbr, 0) + 1
    averaged = sorted(
        ({
            "party": abbr, "fullName": (meta.get(abbr) or {}).get("name", abbr),
            "avgPct": round(sums[abbr] / counts[abbr], 2), "pollCount": counts[abbr],
            "color": (meta.get(abbr) or {}).get("color", NEUTRAL), "leader": (meta.get(abbr) or {}).get("leader"),
            "photo": (meta.get(abbr) or {}).get("photo"),
        } for abbr in sums),
        key=lambda a: -a["avgPct"],
    )
    return {"averaged": averaged, "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
            "polls": [_poll_json(p) for p in dated]}


def main() -> None:
    data = build(client.fetch_and_parse())
    if not data["polls"]:
        raise RuntimeError("no Italian polls parsed; keeping the existing italy_polls.json")
    atomic_write_json(STATIC_DATA_DIR / "italy_polls.json", data)
    print(f"Wrote italy_polls.json ({len(data['polls'])} polls, {len(data['averaged'])} parties)")


if __name__ == "__main__":
    main()
