"""Seat projection for Spain's Congress of Deputies from a live count, ready for election night (29 November 2026).

Congress is 350 seats in 52 constituencies, closed-list D'Hondt in each, with a 3% threshold of the valid votes (blank ballots included) in the constituency (LOREG arts. 162-163). The seats
each constituency elects are set by the convocation decree's annex and are never recalculated here: a constituency whose `seatMagnitude` is not on file stops the projection (None), as does
any constituency without a party count or counting progress. Nothing is ever guessed in their place.

The input is the shape spain_election_results.json already carries per province -- {"seatMagnitude", "parties": [{"name", "votes"}], "blankBallots", "countedUnits", "totalUnits"} -- so
whichever results feed is wired in later only has to fill those fields. The projection draws many plausible final counts per province (vote_projection.sample_unit_votes: the uncounted
mesas of each province valued from that province's own count, pooled with its autonomous community's, with national and regional shifts shared across provinces), runs D'Hondt in each
province for every draw, and totals the seats per party: the median, the 5th-95th percentile range, the chance of a majority (176) and the chance of finishing with the most seats -- which is
what the call for the largest party is made from (99.5%, as for every other country).

Pure functions; nothing here reads a clock, a file or a database.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from app.services import seat_projection, vote_projection

TOTAL_SEATS = 350
MAJORITY = 176
THRESHOLD = 0.03


def _percentile(values: Sequence[int], q: float) -> int:
    values = sorted(values)
    return values[min(len(values) - 1, max(0, int(round(q * (len(values) - 1)))))]


def projection_units(provinces: Mapping[str, Mapping], community_of: Mapping[str, str] | None = None) -> list[vote_projection.ProjectionUnit] | None:
    """One unit per province from its results record, or None when any province lacks what the projection needs (never a guess)."""
    units = []
    for key, p in provinces.items():
        magnitude, counted, total, parties = p.get("seatMagnitude"), p.get("countedUnits"), p.get("totalUnits"), p.get("parties")
        if not magnitude or counted is None or not total or not parties:
            return None
        votes = {party["name"]: int(party["votes"]) for party in parties if party.get("votes") is not None}
        if not votes:
            return None
        units.append(vote_projection.ProjectionUnit(key, (community_of or {}).get(key, "ES"), votes, int(counted), int(total)))
    return units


def project_congress(provinces: Mapping[str, Mapping], *, community_of: Mapping[str, str] | None = None, samples: int = 400, seed: int = 2026) -> dict | None:
    """{"final", "lists": {party: {seats, low, high, chanceMajority, chanceMost}}} for the whole Congress, or None when the projection cannot be made. Final (every mesa in every province
    counted) is the exact D'Hondt allocation of the counted votes, with no range."""
    units = projection_units(provinces, community_of)
    if not units:
        return None
    magnitude = {key: int(p["seatMagnitude"]) for key, p in provinces.items()}
    blank = {key: int(p.get("blankBallots") or 0) for key, p in provinces.items()}
    final = all(u.done >= u.total for u in units)
    if final:
        draws = [{u.key: {k: float(v) for k, v in u.counted.items()} for u in units}]
    else:
        draws = vote_projection.sample_unit_votes(units, samples=samples, seed=seed)
    tallies: dict[str, list[int]] = {}
    majority_hits: dict[str, int] = {}
    most_hits: dict[str, int] = {}
    for draw in draws:
        totals: dict[str, int] = {}
        for key, votes in draw.items():
            valid = sum(votes.values()) + blank[key]
            for party, n in seat_projection.allocate(votes, valid, seats=magnitude[key], threshold=THRESHOLD).items():
                totals[party] = totals.get(party, 0) + n
        for party in {k for votes in draw.values() for k in votes}:
            tallies.setdefault(party, []).append(totals.get(party, 0))
        for party, n in totals.items():
            if n >= MAJORITY:
                majority_hits[party] = majority_hits.get(party, 0) + 1
        top = max(totals.values(), default=0)
        leaders = [party for party, n in totals.items() if n == top and top > 0]
        if len(leaders) == 1:                                       # a tie for the most seats is nobody's "most"
            most_hits[leaders[0]] = most_hits.get(leaders[0], 0) + 1
    lists = {}
    for party, counts in tallies.items():
        lists[party] = {
            "seats": _percentile(counts, 0.5), "low": _percentile(counts, 0.05), "high": _percentile(counts, 0.95),
            "chanceMajority": round(majority_hits.get(party, 0) / len(draws), 3), "chanceMost": round(most_hits.get(party, 0) / len(draws), 3),
        }
    return {"final": final, "total": TOTAL_SEATS, "majority": MAJORITY, "thresholdPct": THRESHOLD * 100, "lists": lists}


def largest_party_call(block: dict | None, *, too_early: bool = False, previous: Mapping | None = None) -> dict | None:
    """The call record for "which party finishes with the most seats": PROJECTED at 99.5% (kept down to 95%), never while the count is too early. Same {state, candidate, winProbability}
    shape as vote_projection.decide, so a results file stores it under `projection` like every other country."""
    if not block or not block["lists"]:
        return None
    best, entry = max(block["lists"].items(), key=lambda kv: kv[1]["chanceMost"])
    probability = entry["chanceMost"]
    standing = bool(previous) and previous.get("state") == "PROJECTED" and previous.get("candidate") == best
    called = not too_early and (probability >= vote_projection.CALL_PROBABILITY or (standing and probability >= vote_projection.KEEP_PROBABILITY))
    return {
        "leader": best, "target": "most-seats", "winProbability": probability, "state": "PROJECTED" if called else "UNCALLED", "candidate": best if called else None,
        "model": vote_projection.MODEL_VERSION,
    }
