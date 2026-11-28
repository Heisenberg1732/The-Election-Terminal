"""Builds app/static/data/spain_polls.json from real, sourced Wikipedia
polling for Spain's 2026 general election (see
app/services/spain_polling_client.py's own module docstring for the source
and table details). Same shape as israel_polls.json: every poll, plus an
unweighted mean per party over all of them, with each party's colour,
leader and leader photo from ingestion/spain_parties.py.

Usage:
  python -m ingestion.build_spain_polls
"""
from __future__ import annotations

from pathlib import Path

from app.services import spain_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.spain_parties import SPAIN_PARTIES, photo_url

STATIC_DATA_DIR = Path("app/static/data")
_BY_NAME = {p["name"]: p for p in SPAIN_PARTIES}


def _poll_json(poll: client.SpainPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "fieldDateRaw": poll.field_date_raw,
        "sampleSize": poll.sample_size,
        "partyPct": poll.party_pct,
        "sourceUrl": poll.source_url,
    }


def build_from_polls(polls: list[client.SpainPoll]) -> dict:
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in polls:
        for name, pct in poll.party_pct.items():
            sums[name] = sums.get(name, 0.0) + pct
            counts[name] = counts.get(name, 0) + 1
    averaged = [
        {
            "party": name,
            "fullName": _BY_NAME[name]["full"],
            "avgPct": round(sums[name] / counts[name], 2),
            "pollCount": counts[name],
            "color": _BY_NAME[name]["color"],
            "leader": _BY_NAME[name]["leader"],
            "photo": photo_url(_BY_NAME[name]),
        }
        for name in sums
    ]
    averaged.sort(key=lambda a: -a["avgPct"])
    return {"averaged": averaged, "polls": [_poll_json(p) for p in polls]}


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    data = build_from_polls(client.fetch_and_parse())
    path = STATIC_DATA_DIR / "spain_polls.json"
    if not data["polls"]:
        # A failed/rate-limited fetch or a changed page layout must never replace the last good file with an
        # empty one (that is how the Spanish polling page went blank).
        raise RuntimeError("no Spanish polls parsed; keeping the existing spain_polls.json")
    atomic_write_json(path, data)
    print(f"Wrote spain_polls.json ({len(data['polls'])} polls, {len(data['averaged'])} parties)")


if __name__ == "__main__":
    main()
