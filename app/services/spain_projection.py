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
        if (counted is None or not total) and p.get("pctCounted") is not None:        # the public feed gives the share counted, to a tenth here
            counted, total = round(p["pctCounted"] * 10), 1000
        if not magnitude or counted is None or not total or not parties:
            return None
        votes = {party["name"]: int(party["votes"]) for party in parties if party.get("votes") is not None}
        if not votes:
            return None
        units.append(vote_projection.ProjectionUnit(key, (community_of or {}).get(key, "ES"), votes, int(counted), int(total)))
    return units


MINIMUM_COUNTED_PCT = 25.0      # below this a province's count is too early to say who is elected there


def seat_chances(provinces: Mapping[str, Mapping], *, samples: int = 400, seed: int = 2026) -> dict[str, dict[str, list[float]]]:
    """{province: {party id: [chance of at least 1 seat, at least 2, ...]}} for every province with at least MINIMUM_COUNTED_PCT counted. Spain's lists are closed, so a list's chance of
    holding an n-th seat is its n-th candidate's chance of being elected. The final counts are drawn as in project_congress (uncounted vote valued from the province's own count pooled with its
    autonomous community's, with shifts shared across provinces); a fully counted province is exact. The error sizes are the shared model's conservative defaults, not fitted to past elections."""
    units, magnitude = [], {}
    for key, p in provinces.items():
        votes = {str(row["id"]): int(row["votes"]) for row in p.get("parties") or [] if row.get("votes") is not None}
        pct = p.get("pctCounted")
        if not p.get("seatMagnitude") or not pct or not sum(votes.values()):
            continue
        units.append(vote_projection.ProjectionUnit(key, str(p.get("community") or "ES"), votes, max(1, round(pct * 10)), 1000))
        magnitude[key] = int(p["seatMagnitude"])
    reported = [u.key for u in units if (provinces[u.key].get("pctCounted") or 0) >= MINIMUM_COUNTED_PCT]
    if not reported:
        return {}
    exact = {u.key: u.counted for u in units if u.done >= u.total}
    draws = [{u.key: dict(u.counted) for u in units}] if len(exact) == len(units) else vote_projection.sample_unit_votes(units, samples=samples, seed=seed)
    held: dict[str, dict[str, list[int]]] = {key: {} for key in reported}
    for draw in draws:
        for key in reported:
            votes = exact.get(key) or draw[key]
            blank = int(provinces[key].get("blankBallots") or 0)
            for party, seats in seat_projection.allocate(votes, sum(votes.values()) + blank, seats=magnitude[key], threshold=THRESHOLD).items():
                tally = held[key].setdefault(party, [])
                tally.extend([0] * (seats - len(tally)))
                for index in range(seats):
                    tally[index] += 1
    return {key: {party: [round(n / len(draws), 3) for n in tally] for party, tally in parties.items() if tally} for key, parties in held.items()}


def senate_chances(constituencies: Mapping[str, Mapping], *, samples: int = 400, seed: int = 2026) -> dict[str, dict[str, float]]:
    """{constituency: {candidate id: chance of finishing among the seats}} for the Senate, where candidates are voted for by name and the most-voted win. Only constituencies with at least
    MINIMUM_COUNTED_PCT counted and still counting (a finished count needs no model). Same draws and the same conservative error sizes as the Congress."""
    result = {}
    for key, c in constituencies.items():
        votes = {str(row["candidateId"]): int(row["votes"]) for row in c.get("candidates") or [] if row.get("votes") is not None}
        seats, pct = c.get("seats"), c.get("pctCounted")
        if not seats or pct is None or not MINIMUM_COUNTED_PCT <= pct < 100 or not sum(votes.values()):
            continue
        draws = vote_projection.sample_unit_votes([vote_projection.ProjectionUnit(key, "ES", votes, round(pct * 10), 1000)], samples=samples, seed=seed)
        held = {candidate: 0 for candidate in votes}
        for draw in draws:
            for candidate in sorted(draw[key], key=draw[key].get, reverse=True)[:int(seats)]:
                held[candidate] += 1
        result[key] = {candidate: round(n / len(draws), 3) for candidate, n in held.items() if n}
    return result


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
    allotted = []
    for draw in draws:
        totals: dict[str, int] = {}
        for key, votes in draw.items():
            valid = sum(votes.values()) + blank[key]
            for party, n in seat_projection.allocate(votes, valid, seats=magnitude[key], threshold=THRESHOLD).items():
                totals[party] = totals.get(party, 0) + n
        for party in {k for votes in draw.values() for k in votes}:
            totals.setdefault(party, 0)
        allotted.append(totals)
    return {"final": final, "total": TOTAL_SEATS, "majority": MAJORITY, "thresholdPct": THRESHOLD * 100, "lists": _summaries(allotted, MAJORITY)}


def _summaries(allotted: Sequence[Mapping[str, int]], majority: int) -> dict:
    """{party: {seats, low, high, chanceMajority, chanceMost}} over the drawn final seat totals."""
    tallies: dict[str, list[int]] = {}
    majority_hits: dict[str, int] = {}
    most_hits: dict[str, int] = {}
    for totals in allotted:
        for party, n in totals.items():
            tallies.setdefault(party, []).append(n)
            if n >= majority:
                majority_hits[party] = majority_hits.get(party, 0) + 1
        top = max(totals.values(), default=0)
        leaders = [party for party, n in totals.items() if n == top and top > 0]
        if len(leaders) == 1:                                       # a tie for the most seats is nobody's "most"
            most_hits[leaders[0]] = most_hits.get(leaders[0], 0) + 1
    # Projected seats are the average over the draws, rounded so that they add up to the seats being filled (each party's own median need not).
    means = {party: sum(counts) / len(allotted) for party, counts in tallies.items()}
    projected = {party: int(mean) for party, mean in means.items()}
    spare = round(sum(means.values())) - sum(projected.values())
    for party in sorted(means, key=lambda p: (projected[p] - means[p], p))[:spare]:
        projected[party] += 1
    lists = {}
    for party, counts in tallies.items():
        lists[party] = {
            "seats": projected[party], "low": min(projected[party], _percentile(counts, 0.05)), "high": max(projected[party], _percentile(counts, 0.95)),
            "chanceMajority": round(majority_hits.get(party, 0) / len(allotted), 3), "chanceMost": round(most_hits.get(party, 0) / len(allotted), 3),
        }
    return lists


seat_summaries = _summaries              # also Angola's assembly (angola_projection)


# The Senate's elected seats; its chamber-wide figures count the ERC and EH Bildu alliance once, whichever way round a regional list prints the names.
SENATE_SEATS = 209
SENATE_MAJORITY = 105
SENATE_NAMES = {"EH BILDU-ERC": "ERC-EH BILDU"}


def project_senate(constituencies: Mapping[str, Mapping], *, samples: int = 400, seed: int = 2026) -> dict | None:
    """Each party's elected senators when every constituency is counted: the final candidate votes are drawn constituency by constituency (as in the Congress), the most-voted candidates take
    the seats, and seats are totalled by party. A constituency with nothing reported is not guessed: its seats are left out and counted in `unreportedSeats`."""
    units, seats, party_of, unreported = [], {}, {}, 0
    for key, c in constituencies.items():
        rows = sorted((r for r in c.get("candidates") or [] if r.get("votes") is not None), key=lambda r: -r["votes"])
        pct = c.get("pctCounted")
        if not c.get("seats"):
            return None
        if not pct or not sum(r["votes"] for r in rows):
            unreported += int(c["seats"])
            continue
        counted, ranks = {}, {}
        for row in rows:
            party = SENATE_NAMES.get(row["abbrev"], row["abbrev"])
            ranks[party] = ranks.get(party, 0) + 1
            slot = f"{party}#{ranks[party]}"                         # a party's first, second, third candidate: shared names keep the draws quick
            counted[slot], party_of[slot] = int(row["votes"]), party
        units.append(vote_projection.ProjectionUnit(key, "ES", counted, round(pct * 10), 1000))
        seats[key] = int(c["seats"])
    if not units:
        return None
    final = not unreported and all(u.done >= u.total for u in units)
    draws = [{u.key: dict(u.counted) for u in units}] if all(u.done >= u.total for u in units) else vote_projection.sample_unit_votes(units, samples=samples, seed=seed)
    allotted = []
    for draw in draws:
        totals = {party: 0 for party in set(party_of.values())}
        for key, votes in draw.items():
            for slot in sorted(votes, key=votes.get, reverse=True)[:seats[key]]:
                totals[party_of[slot]] += 1
        allotted.append(totals)
    return {"final": final, "total": SENATE_SEATS, "majority": SENATE_MAJORITY, "unreportedSeats": unreported, "lists": _summaries(allotted, SENATE_MAJORITY)}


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
