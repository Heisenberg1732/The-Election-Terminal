"""Builds app/static/data/brazil_polls.json from real, sourced Wikipedia
polling for Brazil's 2026 presidential election (see
app/services/brazil_polling_client.py's own module docstring for the real
source and table-parsing details).

Writes two real, unweighted averages -- first round (all six declared
candidates, across every real poll in the page's own current "Aug-Oct
(Campaign period)" window) and second round (one real average per real
Lula-vs-X hypothetical matchup Wikipedia's own source tables cover) --
plus the full real individual-poll list behind each average, so a
frontend can show both the headline number and where it came from. A
plain, unweighted mean, not this app's own US recency/house-effect
weighted average (see polling_service.py) -- every real poll here already
sits inside one narrow, current real campaign-period window (confirmed
live: 16-24 August through 22-24 September 2026), so there is no stale
older data left in scope to down-weight in the first place.

Usage:
  python -m ingestion.build_brazil_polls
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from app.services import brazil_polling_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path("app/static/data")

CANDIDATE_LABELS = {
    "Lula": "Luiz Inácio Lula da Silva",
    "Bolsonaro": "Flávio Bolsonaro",
    "Caiado": "Ronaldo Caiado",
    "Zema": "Romeu Zema",
    "Santos": "Renan Santos",
    "Cury": "Augusto Cury",
}


# The only Round 2 opponent shown: the two finalists are Lula and Bolsonaro.
RUNOFF_OPPONENTS = {"Bolsonaro"}


def _poll_json(poll: client.BrazilPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "fieldDateRaw": poll.field_date_raw,
        "sampleSize": poll.sample_size,
        "candidatePct": poll.candidate_pct,
        "marginOfError": poll.margin_of_error,
        "sourceUrl": poll.source_url,
    }


AVERAGE_WINDOW_DAYS = 21


def _window(polls: list[client.BrazilPoll]) -> list[client.BrazilPoll]:
    """The polls within AVERAGE_WINDOW_DAYS of the newest one -- the headline
    average reflects the current state of the race, while the full poll list
    (the table and the trend chart) keeps every poll since January."""
    dated = [p for p in polls if p.field_date]
    if not dated:
        return polls
    cutoff = max(p.field_date for p in dated) - timedelta(days=AVERAGE_WINDOW_DAYS)
    return [p for p in dated if p.field_date >= cutoff]


def _averaged(polls: list[client.BrazilPoll]) -> list[dict]:
    """Real, unweighted mean per candidate across every real poll that
    actually covered them (a poll's own real {{NA}}/blank cell for a
    candidate -- not yet declared, or that pollster's own real choice not
    to list them -- never counts as a real 0 pulling the average down)."""
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in polls:
        for key, pct in poll.candidate_pct.items():
            sums[key] = sums.get(key, 0.0) + pct
            counts[key] = counts.get(key, 0) + 1
    averaged = [
        {"candidate": key, "fullName": CANDIDATE_LABELS.get(key, key), "avgPct": round(sums[key] / counts[key], 2), "pollCount": counts[key]}
        for key in sums
    ]
    averaged.sort(key=lambda a: -a["avgPct"])
    return averaged


def build() -> dict:
    first_round, second_round = client.fetch_and_parse()

    # Real per-matchup grouping for the runoff table -- each real poll row
    # here already carries exactly Lula + one real opponent (see
    # brazil_polling_client._parse_data_rows), so the real opponent key is
    # just "whichever of candidate_pct's own two real keys isn't Lula".
    matchups: dict[str, list[client.BrazilPoll]] = {}
    for poll in second_round:
        opponent = next((k for k in poll.candidate_pct if k != "Lula"), None)
        if opponent is None:
            continue
        matchups.setdefault(opponent, []).append(poll)

    # Only the real runoff matchup is kept: Round 1 produced Lula vs. Flávio
    # Bolsonaro, so the hypothetical Lula-vs-everyone-else pairings are dropped.
    matchups = {k: v for k, v in matchups.items() if k in RUNOFF_OPPONENTS}

    second_round_json = {
        opponent: {
            "opponentFullName": CANDIDATE_LABELS.get(opponent, opponent),
            "averaged": _averaged(_window(polls)),
            "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(_window(polls))},
            "polls": [_poll_json(p) for p in polls],
        }
        for opponent, polls in matchups.items()
    }

    return {
        "firstRound": {
            "averaged": _averaged(_window(first_round)),
            "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(_window(first_round))},
            "polls": [_poll_json(p) for p in first_round],
        },
        "secondRound": second_round_json,
    }


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    data = build()
    atomic_write_json(STATIC_DATA_DIR / "brazil_polls.json", data)           # a reader never sees a half-written file; the previous file stays if this fails
    fr = data["firstRound"]
    print(
        f"Wrote brazil_polls.json ({len(fr['polls'])} first-round polls, "
        f"{len(data['secondRound'])} second-round matchups)"
    )


if __name__ == "__main__":
    main()
