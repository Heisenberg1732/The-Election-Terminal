"""Our own race call for a U.S. contest, from the count itself: no network's call is read.

The decision-desk model of app/services/vote_projection.py, run county by county. Each county's vote still to come is estimated from its own progress and split as that county (and the
state) has been voting; votes the figures cannot place in a county are all given to the runner-up; and the whole remaining vote is allowed to swing by `SHIFT_SD`, because in U.S.
counts the vote counted last (mail, early or election day) often leans differently from the vote counted first. That figure was chosen by replaying the November 2026 counts
(ingestion/backtest_us_calls.py). Pure functions.
"""
from __future__ import annotations

import math
from typing import Mapping

from app.services import vote_projection

BLOCK = 500.0            # votes treated as one "station" still to be counted
CALL_PROBABILITY = vote_projection.CALL_PROBABILITY
SHIFT_SD = 0.14          # sd of the leader-minus-runner-up share in ALL the remaining vote, shared by every county
MIN_COUNTED = 0.35       # never before this share of the expected vote is in
HOLD_MINUTES = 5.0       # the model must say the same, update after update, for this long before the call is made
DIP = 0.95
JUMP = 1.5               # an update that multiplies the count by more than this (or drops it below DIP) is not to be trusted yet: a bad batch is usually taken back within minutes


def assess(counties: Mapping[str, tuple[Mapping[str, int], float]], totals: Mapping[str, int], progress: float | None, *, remaining: Mapping[str, float] | None = None,
           expected: Mapping[str, Mapping[str, float]] | None = None, stratum: str = "s") -> dict | None:
    """`counties`: {county: (votes by candidate, share of that county's vote counted)}. `totals`: the race's own counted totals. `progress`: the share of the race's vote counted.
    `remaining`: a better estimate of votes to come per county where there is one (early votes post before precincts). `expected`: predicted shares of that remaining vote.
    None when there is nothing to judge; otherwise {leader, meanMargin, sd (without the shared shift), remaining, counted, share}."""
    counted_total = sum(totals.values())
    if len(totals) < 2 or counted_total <= 0:
        return None
    units, placed = [], 0.0
    for county, (votes, share) in counties.items():
        counted = sum(votes.values())
        if remaining is not None and county in remaining:
            left = remaining[county]
        elif share and 0 < share <= 1 and counted:
            left = counted * (1 - share) / share
        else:
            continue
        placed += left
        units.append(vote_projection.ProjectionUnit(county, stratum, dict(votes), counted / BLOCK, (counted + left) / BLOCK, (expected or {}).get(county)))
    if remaining is not None:
        for county, left in remaining.items():                      # nothing counted yet: usable only with a predicted split
            if county not in counties and (expected or {}).get(county) and left > 0:
                placed += left
                units.append(vote_projection.ProjectionUnit(county, stratum, {}, 0.0, left / BLOCK, expected[county]))
        total_left = max(sum(remaining.values()), placed)
    elif progress and 0 < progress <= 1:
        total_left = max(counted_total * (1 - progress) / progress, placed)
    else:
        return None
    if not units:
        return None
    projection = vote_projection.project(units, totals, unmodelled_max=round(total_left - placed))
    if projection is None:
        return None
    return {"leader": projection.leader, "meanMargin": projection.margin_mean, "sd": projection.margin_sd, "remaining": total_left, "counted": counted_total,
            "share": counted_total / (counted_total + total_left)}


def expected_from_first_round(first: Mapping[str, Mapping[str, int]], counties: Mapping[str, Mapping[str, int]]) -> dict[str, dict[str, float]]:
    """{county: {candidate: predicted share of the vote to come}} for a two-candidate runoff. `first`: each county's first-round votes added up by the party of the runoff
    candidate they correspond to (keyed by that candidate). The county's own runoff count leads; where little or nothing is counted, its first round, moved by the swing seen
    in the counties that have counted, stands in."""
    priors = {c: {k: v / sum(votes.values()) for k, v in votes.items()} for c, votes in first.items() if sum(votes.values()) > 0}
    seen = [(sum(v.values()), c) for c, v in counties.items() if sum(v.values()) > 0 and c in priors]
    weight = sum(n for n, _ in seen)
    keys = {k for p in priors.values() for k in p}
    swing = {k: (sum(n * (counties[c].get(k, 0) / n - priors[c].get(k, 0.0)) for n, c in seen) / weight if weight else 0.0) for k in keys}
    out = {}
    for county, prior in priors.items():
        votes = counties.get(county) or {}
        n = sum(votes.values())
        w = n / (n + vote_projection.CREDIBILITY_VOTES)
        out[county] = {k: w * (votes.get(k, 0) / n if n else 0.0) + (1 - w) * min(max(prior.get(k, 0.0) + swing[k], 0.0), 1.0) for k in keys}
    return out


def probability(assessment: Mapping, shift_sd: float = SHIFT_SD) -> float:
    sd = math.hypot(assessment["sd"], assessment["remaining"] * shift_sd)
    if sd <= 0:
        return 1.0 if assessment["meanMargin"] > 0 else 0.0
    return 0.5 * math.erfc(-assessment["meanMargin"] / sd / math.sqrt(2.0))


def confirmed(steps, shift_sd: float = SHIFT_SD, min_counted: float = MIN_COUNTED, hold_minutes: float = HOLD_MINUTES, jump: float = JUMP):
    """The first moment a count supports a call that has held. `steps`: [(time, assessment)] oldest first, one per update of the race's totals. Returns (time, candidate) or None."""
    since = pick = None
    previous = 0
    for when, found in steps:
        counted = found["counted"]
        unsteady = previous and (counted < previous * DIP or counted > previous * jump)      # feeds taking turns differ by a little; that is not a retraction
        previous = counted
        now = None if unsteady else called(found, shift_sd, min_counted)
        if now is None or now != pick:
            since, pick = (when if now is not None else None), now
        if pick is not None and (when - since).total_seconds() >= hold_minutes * 60:
            return when, pick
    return None


def called(assessment: Mapping | None, shift_sd: float = SHIFT_SD, min_counted: float = MIN_COUNTED) -> str | None:
    """The candidate this count supports calling, or None."""
    if not assessment or assessment["share"] < min_counted or probability(assessment, shift_sd) < CALL_PROBABILITY:
        return None
    return assessment["leader"]
