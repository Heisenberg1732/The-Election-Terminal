"""Builds app/static/data/israel_polls.json from real, sourced Wikipedia
polling for Israel's 2026 Knesset election (see
app/services/israel_polling_client.py's own module docstring for the
real source and table-parsing details, including why the real yield is
currently small -- only the current real table's own genuinely
per-party-granular rows are used, real bloc-only/colspan-merged rows are
skipped rather than approximated).

Real party colour/leader reused directly from israel_election_results.json
(see ingestion/build_israel_election_results.py) rather than re-derived
here, so a party's own swatch/leader name never drifts between this
app's real results view and its real pre-election polling view.

Usage:
  python -m ingestion.build_israel_polls
"""
from __future__ import annotations

import json
from pathlib import Path

from ingestion.israel_leader_photos import photo_for
from ingestion.israel_party_names import shorten
from app.services import israel_polling_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path("app/static/data")


# Polling names that differ from the ballot-list names in israel_election_results.json, and the leader of a party the results file does not name one for.
_RESULTS_NAME = {"Democrats": "The Democrats", "RZP": "Religious Zionist Party and Zehut", "NEP": "The Reservists and the Economic Party"}
_KNOWN_LEADERS = {"Democrats": "Yair Golan", "RZP": "Bezalel Smotrich", "NEP": "Yoaz Hendel"}


def _party_lookup() -> dict[str, dict]:
    results_path = STATIC_DATA_DIR / "israel_election_results.json"
    if not results_path.exists():
        return {}
    with open(results_path, encoding="utf-8") as f:
        results = json.load(f)
    lookup = {p["name"]: p for p in results.get("parties", [])}
    for poll_name, results_name in _RESULTS_NAME.items():
        if results_name in lookup and poll_name not in lookup:
            lookup[poll_name] = lookup[results_name]
    for poll_name, leader in _KNOWN_LEADERS.items():
        entry = dict(lookup.get(poll_name) or {})
        entry.setdefault("leader", None)
        entry["leader"] = entry["leader"] or leader
        lookup[poll_name] = entry
    return lookup


def _poll_json(poll: client.IsraelPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "publisher": poll.publisher,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "fieldDateRaw": poll.field_date_raw,
        "sampleSize": poll.sample_size,
        "partyPct": shorten(poll.party_pct),
        "sourceUrl": poll.source_url,
    }


def build() -> dict:
    polls = client.fetch_and_parse()
    party_lookup = _party_lookup()

    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in polls:
        for name, pct in shorten(poll.party_pct).items():
            sums[name] = sums.get(name, 0.0) + pct
            counts[name] = counts.get(name, 0) + 1

    averaged = [
        {
            "party": name,
            "avgPct": round(sums[name] / counts[name], 2),
            "pollCount": counts[name],
            "color": party_lookup.get(name, {}).get("color"),
            "leader": party_lookup.get(name, {}).get("leader"),
            "photo": photo_for(party_lookup.get(name, {}).get("leader")),
        }
        for name in sums
    ]
    averaged.sort(key=lambda a: -a["avgPct"])

    seat_polls = client.fetch_and_parse_seats()
    seat_sums: dict[str, int] = {}
    seat_counts: dict[str, int] = {}
    # The headline average uses the newest two weeks of seat polls (the list below keeps every one): the August and September polls are history, not the current picture.
    newest = max((p.field_date for p in seat_polls), default=None)
    recent = [p for p in seat_polls if newest and (newest - p.field_date).days <= 14]
    for poll in recent:
        for name, seats in poll.seats.items():
            seat_sums[name] = seat_sums.get(name, 0) + seats
            seat_counts[name] = seat_counts.get(name, 0) + 1
    seat_averaged = [
        {
            "party": name,
            "avgSeats": round(seat_sums[name] / seat_counts[name], 2),
            "pollCount": seat_counts[name],
            "color": party_lookup.get(name, {}).get("color"),
            "leader": party_lookup.get(name, {}).get("leader"),
            "photo": photo_for(party_lookup.get(name, {}).get("leader")),
        }
        for name in seat_sums
    ]
    seat_averaged.sort(key=lambda a: -a["avgSeats"])

    return {
        "averaged": averaged,
        "polls": [_poll_json(p) for p in polls],
        # Israeli pollsters publish SEATS (of 120), and nearly every recent poll is one (see israel_polling_client.parse_seat_polls): the newest data is here, the percentage polls above
        # stop in early September.
        "seatAveraged": seat_averaged,
        "seatPolls": [
            {"pollster": p.pollster, "publisher": p.publisher, "fieldDate": p.field_date.isoformat(), "sampleSize": p.sample_size, "partySeats": p.seats, "sourceUrl": p.source_url}
            for p in seat_polls
        ],
    }


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    data = build()
    atomic_write_json(STATIC_DATA_DIR / "israel_polls.json", data)           # a reader never sees a half-written file; the previous file stays if this fails
    print(f"Wrote israel_polls.json ({len(data['polls'])} percentage polls, {len(data['seatPolls'])} seat polls, {len(data['averaged'])} parties)")


if __name__ == "__main__":
    main()
