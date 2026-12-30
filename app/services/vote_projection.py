"""Decision-desk style projection of a live count, for every country whose feed reports by sub-national unit (municipality, state, district) and counting progress (polling stations,
sections) -- the method the major networks' and the political databases' decision desks describe, not just the "can the trailer still mathematically catch up" arithmetic of
race_calling_service (which stays as the stricter, outer check and still calls on its own).

What a decision desk does, and what is done here:
  1. Every unit's still-uncounted vote is ESTIMATED from its own progress: the votes counted per station so far times the stations still to come. A unit with nothing counted yet takes
     its stratum's (region's) average station size.
  2. How that uncounted vote will split is PREDICTED from the best proxy available: the unit's own counted split, pulled toward its stratum's (region's) counted split in proportion
     to how little of the unit has reported (empirical-Bayes shrinkage). A late-reporting big city is therefore valued as a big city, not as the national average.
  3. The projected final margin is the counted margin plus the predicted margin of the vote to come, and its UNCERTAINTY is built from the independent sources of error: station-to-station
     variation in the stations still to come, the unit-level prediction error, a region-wide shift (a whole region's late vote leaning differently), a nationwide shift, and error in the
     remaining-vote estimate itself. Errors that are shared (region, nation, turnout) are added as shared terms, not averaged away as if independent.
  4. The probability that the leader wins is the normal probability of that margin staying above zero, against EVERY rival (summed, so a call never ignores a third candidate). A race is
     called when that probability reaches `CALL_PROBABILITY` (99.5%, the figure decision desks publish for AP-style calls) -- and only once the count is past "too early" (see
     call_characterization.py), so a few early boxes never call anything.
  5. Vote this model cannot ground in a real unit (voters abroad, institutions with nothing counted yet) is never guessed: its maximum possible size is assumed to go entirely to the
     rival, the same conservative treatment as the arithmetic rule.

The error scales below are fixed, conservative defaults chosen wide on purpose (a call made too late costs a headline; a call retracted costs credibility). They are NOT fitted to past
elections -- this app has no replay archive for these countries -- and are disclosed as such wherever a projection is shown.

Pure functions: nothing here reads a clock, a file or a database.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Mapping, Sequence

MODEL_VERSION = "vote-projection/1"

CALL_PROBABILITY = 0.995          # decision-desk call threshold
KEEP_PROBABILITY = 0.95           # a standing call is withdrawn only if the model falls below this (hysteresis: no flicker around the line)

CREDIBILITY_VOTES = 3000          # votes a unit needs counted before its own split outweighs its stratum's (shrinkage strength)
STATION_SD = 0.20                 # sd of (leader share - rival share) between individual stations still to come
WITHIN_UNIT_SD = 0.06             # extra unit-level error: the stations still to come differ systematically from those counted
STRATUM_SHIFT_SD = 0.03           # a whole stratum's (region's) late vote leaning differently from its counted vote
NATIONAL_SHIFT_SD = 0.015         # a nationwide late shift
REMAINING_SD = 0.20               # relative error in one unit's remaining-vote estimate
TURNOUT_SD = 0.05                 # relative error shared by every unit's remaining-vote estimate (late turnout differing from early turnout)


@dataclass(frozen=True)
class ProjectionUnit:
    """One reporting unit: its counted vote per candidate and its progress in stations (or sections) counted / total."""
    key: str
    stratum: str
    counted: Mapping[str, int]
    done: int
    total: int
    expected: Mapping[str, float] | None = None   # shares of the vote still to come, where the caller can predict them better than the unit's own count (a first round, early vs election day)


@dataclass(frozen=True)
class Projection:
    leader: str
    target: str                    # "plurality" (most votes) | "majority" (more than half of the valid votes)
    margin_mean: float             # projected final votes of the leader minus the rival (or minus all others for "majority")
    margin_sd: float
    win_probability: float
    remaining_estimate: int        # estimated votes still to come in the modelled units
    unmodelled_max: int            # votes the model refused to guess (assumed all against the leader)

    def to_json(self) -> dict:
        return {
            "leader": self.leader, "target": self.target, "winProbability": round(self.win_probability, 5), "marginMean": round(self.margin_mean),
            "marginSd": round(self.margin_sd), "remainingEstimate": self.remaining_estimate, "unmodelledMax": self.unmodelled_max, "model": MODEL_VERSION,
        }


def _phi(z: float) -> float:
    """Standard normal CDF."""
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def _total(counted: Mapping[str, int]) -> int:
    return sum(counted.values())


def _remaining(unit: ProjectionUnit, stratum_station_size: float) -> float:
    """Estimated votes still to come in a unit: its own votes per processed station, else the stratum's average station size, times the stations left."""
    left = max(unit.total - unit.done, 0)
    if left == 0:
        return 0.0
    votes = _total(unit.counted)
    per_station = votes / unit.done if unit.done > 0 and votes > 0 else stratum_station_size
    return per_station * left


def _shares(counted: Mapping[str, int]) -> dict[str, float]:
    total = _total(counted)
    return {k: v / total for k, v in counted.items()} if total > 0 else {}


def _stratum_tables(units: Sequence[ProjectionUnit]):
    """Per stratum: counted votes by candidate, and the average votes per processed station (falling back to the all-units average)."""
    by_votes: dict[str, dict[str, int]] = {}
    done: dict[str, int] = {}
    for u in units:
        bucket = by_votes.setdefault(u.stratum, {})
        for k, v in u.counted.items():
            bucket[k] = bucket.get(k, 0) + v
        done[u.stratum] = done.get(u.stratum, 0) + u.done
    overall_done = sum(done.values())
    overall_votes = sum(_total(b) for b in by_votes.values())
    overall_size = overall_votes / overall_done if overall_done else 0.0
    sizes = {s: (_total(by_votes[s]) / done[s] if done[s] else overall_size) for s in by_votes}
    overall = {}
    for b in by_votes.values():
        for k, v in b.items():
            overall[k] = overall.get(k, 0) + v
    return by_votes, sizes, overall


def project(
    units: Sequence[ProjectionUnit],
    counted_totals: Mapping[str, int],
    *,
    target: str = "plurality",
    unmodelled_max: int = 0,
    extra_unit_sd: float = 0.0,
) -> Projection | None:
    """Project the final result of the contest from the units' progress. `counted_totals` is the authority's own national count per candidate (the authoritative counted margin);
    the units supply the geography of what is still to come. None when there is nothing to model (no votes counted, fewer than two candidates)."""
    candidates = {k: v for k, v in counted_totals.items() if v is not None}
    if len(candidates) < 2 or sum(candidates.values()) <= 0 or not units:
        return None
    by_votes, sizes, overall_counted = _stratum_tables(units)
    stratum_shares = {s: _shares(b) for s, b in by_votes.items()}
    overall_shares = _shares(overall_counted)

    # per unit: remaining votes R_i and the predicted share of every candidate in them
    prepared = []
    for u in units:
        r = _remaining(u, sizes.get(u.stratum, 0.0))
        if r <= 0:
            continue
        n = _total(u.counted)
        w = n / (n + CREDIBILITY_VOTES) if n > 0 else 0.0
        own = _shares(u.counted)
        prior = stratum_shares.get(u.stratum) or overall_shares
        shares = {k: (u.expected.get(k, 0.0) if u.expected else w * own.get(k, 0.0) + (1 - w) * prior.get(k, 0.0)) for k in candidates}
        prepared.append((u, r, w, shares))
    remaining_total = sum(p[1] for p in prepared)

    def versus(leader: str, rival: str | None) -> tuple[float, float]:
        """(mean, sd) of the final margin: leader minus `rival`, or minus every other candidate for a majority target (rival None)."""
        diff = candidates[leader] - (sum(v for k, v in candidates.items() if k != leader) if rival is None else candidates[rival])
        mean = float(diff) - unmodelled_max
        var_independent = 0.0
        stratum_sum: dict[str, float] = {}
        weighted_sum = 0.0
        remaining_in_stratum: dict[str, float] = {}
        for u, r, w, shares in prepared:
            d = (2 * shares[leader] - 1) if rival is None else (shares[leader] - shares[rival])
            mean += r * d
            weighted_sum += r * d
            left = max(u.total - u.done, 1)
            share_sd = math.sqrt(STATION_SD ** 2 / left + WITHIN_UNIT_SD ** 2 + extra_unit_sd ** 2 + (STRATUM_SHIFT_SD * (1 - w)) ** 2)
            if rival is None:
                share_sd *= 2                                     # a majority margin moves twice as fast as a head-to-head share gap
            var_independent += (r * share_sd) ** 2 + (r * REMAINING_SD * d) ** 2
            remaining_in_stratum[u.stratum] = remaining_in_stratum.get(u.stratum, 0.0) + r
            stratum_sum[u.stratum] = stratum_sum.get(u.stratum, 0.0) + r * d
        shift = 2 if rival is None else 1
        var_stratum = sum((rem * STRATUM_SHIFT_SD * shift) ** 2 for rem in remaining_in_stratum.values())
        var_national = (remaining_total * NATIONAL_SHIFT_SD * shift) ** 2
        var_turnout = (TURNOUT_SD * weighted_sum) ** 2
        return mean, math.sqrt(var_independent + var_stratum + var_national + var_turnout)

    ranked = sorted(candidates, key=lambda k: -candidates[k])
    significant = [k for k in ranked if candidates[k] >= 0.005 * sum(candidates.values())]
    # the candidate to test: whoever is projected to finish ahead (counted lead plus the predicted margin of the vote to come), normally the counted leader
    best, best_mean = None, -math.inf
    for k in significant[:4]:
        mean, _ = versus(k, None) if target == "majority" else versus(k, next(r for r in ranked if r != k))
        if mean > best_mean:
            best, best_mean = k, mean
    leader = best or ranked[0]

    if target == "majority":
        mean, sd = versus(leader, None)
        probability = 1.0 - _phi(-mean / sd) if sd > 0 else (1.0 if mean > 0 else 0.0)
    else:
        mean_min, sd_at_min = math.inf, 0.0
        miss = 0.0
        for rival in significant:
            if rival == leader:
                continue
            mean, sd = versus(leader, rival)
            miss += _phi(-mean / sd) if sd > 0 else (0.0 if mean > 0 else 1.0)
            if mean < mean_min:
                mean_min, sd_at_min = mean, sd
        probability = max(0.0, 1.0 - miss)
        mean, sd = (mean_min, sd_at_min) if mean_min != math.inf else (0.0, 0.0)
    return Projection(
        leader=leader, target=target, margin_mean=mean, margin_sd=sd, win_probability=probability, remaining_estimate=round(remaining_total), unmodelled_max=int(unmodelled_max),
    )


def decide(
    projection: Projection | None,
    *,
    previous: Mapping | None = None,
    too_early: bool = False,
) -> dict | None:
    """The call record a results file stores: {state: PROJECTED | UNCALLED, candidate, ...the projection's own numbers}. None when there is no projection to speak of.

    PROJECTED needs the win probability at CALL_PROBABILITY and a count that is not "too early". A call already standing for the same candidate is kept while the probability stays at or
    above KEEP_PROBABILITY, so the label does not flicker as batches arrive; it is withdrawn (state UNCALLED, `retracted` set) when the model no longer supports it."""
    if projection is None:
        return None
    record = projection.to_json()
    standing = bool(previous) and previous.get("state") == "PROJECTED" and str(previous.get("candidate")) == projection.leader
    if too_early:
        called = False
    elif projection.win_probability >= CALL_PROBABILITY:
        called = True
    else:
        called = standing and projection.win_probability >= KEEP_PROBABILITY
    record["state"] = "PROJECTED" if called else "UNCALLED"
    record["candidate"] = projection.leader if called else None
    if previous and previous.get("state") == "PROJECTED" and not called:
        record["retracted"] = previous.get("candidate")
    return record


def sample_final_votes(
    units: Sequence[ProjectionUnit],
    counted_totals: Mapping[str, int],
    *,
    unmodelled_max: int = 0,
    samples: int = 1000,
    seed: int = 2026,
    extra_unit_sd: float = 0.0,
) -> list[dict[str, float]]:
    """Plausible FINAL vote totals per candidate/list, for a proportional contest whose seats depend on every list's share (not just who leads). Each draw takes the counted votes plus the
    predicted remaining vote (same per-unit estimate and regional pooling as `project`) and perturbs every list with the same error sources -- station-level, unit-level, a regional shift,
    a national shift, and the remaining-vote estimate -- scaled to the list's own size (a 2% list wavers by points, not tens of points). The unmodelled vote is spread over the lists in
    proportion to their counted share. `extra_unit_sd` widens every unit's own error (a country whose count has no geography, only national totals, passes a wide one to say so). Deterministic for a given input and seed, so a rebuild with no new votes gives the same answer."""
    keys = [k for k, v in counted_totals.items() if v is not None]
    if not keys or not units:
        return []
    by_votes, sizes, overall_counted = _stratum_tables(units)
    stratum_shares = {s: _shares(b) for s, b in by_votes.items()}
    overall_shares = _shares(overall_counted)
    rows = []
    for u in units:
        r = _remaining(u, sizes.get(u.stratum, 0.0))
        if r <= 0:
            continue
        n = _total(u.counted)
        w = n / (n + CREDIBILITY_VOTES) if n > 0 else 0.0
        own = _shares(u.counted)
        prior = stratum_shares.get(u.stratum) or overall_shares
        rows.append((u, r, w, {k: w * own.get(k, 0.0) + (1 - w) * prior.get(k, 0.0) for k in keys}))
    base_share_sd = STATION_SD / math.sqrt(2)                 # one list's share, given the sd of a two-list difference
    total_counted = sum(counted_totals[k] for k in keys)
    unmodelled_share = {k: counted_totals[k] / total_counted for k in keys} if total_counted else {}
    rng = random.Random(seed)
    out = []
    for _ in range(samples):
        turnout = 1.0 + rng.gauss(0.0, TURNOUT_SD)
        national = {k: rng.gauss(0.0, NATIONAL_SHIFT_SD) for k in keys}
        stratum_shift: dict[tuple[str, str], float] = {}
        votes = {k: float(counted_totals[k]) + unmodelled_max * 0.5 * unmodelled_share.get(k, 0.0) for k in keys}
        for u, r, w, shares in rows:
            left = max(u.total - u.done, 1)
            r_draw = max(r * turnout * (1.0 + rng.gauss(0.0, REMAINING_SD)), 0.0)
            for k in keys:
                p = shares[k]
                scale = math.sqrt(max(p * (1 - p), 0.0)) / 0.5            # 1.0 for a 50% list, small for a small one
                key = (u.stratum, k)
                if key not in stratum_shift:
                    stratum_shift[key] = rng.gauss(0.0, STRATUM_SHIFT_SD * scale)
                sd = scale * math.sqrt(base_share_sd ** 2 / left + WITHIN_UNIT_SD ** 2 + extra_unit_sd ** 2 + (STRATUM_SHIFT_SD * (1 - w)) ** 2)
                share = p + rng.gauss(0.0, sd) + stratum_shift[key] + national[k] * scale
                votes[k] += r_draw * max(share, 0.0)
        out.append(votes)
    return out


def sample_unit_votes(
    units: Sequence[ProjectionUnit],
    *,
    samples: int = 1000,
    seed: int = 2026,
    extra_unit_sd: float = 0.0,
) -> list[dict[str, dict[str, float]]]:
    """Plausible FINAL vote totals per unit and candidate/list, for a contest whose seats are allocated unit by unit (Spain: D'Hondt in each province) -- the same draws as
    `sample_final_votes`, but kept per unit so each unit's own allocation can be run. The national and regional shifts are shared across the units of a draw (a party having a good night
    lifts it everywhere), which is what lets the seat totals have an honest range rather than provinces averaging each other's errors away. A list only on the ballot in some units
    (a regional party) only receives votes there. Units with nothing left to count are returned as counted."""
    keys = sorted({k for u in units for k in u.counted})
    if not keys or not units:
        return []
    by_votes, sizes, overall_counted = _stratum_tables(units)
    stratum_shares = {s: _shares(b) for s, b in by_votes.items()}
    overall_shares = _shares(overall_counted)
    rows = []
    for u in units:
        r = _remaining(u, sizes.get(u.stratum, 0.0))
        n = _total(u.counted)
        w = n / (n + CREDIBILITY_VOTES) if n > 0 else 0.0
        own = _shares(u.counted)
        prior = stratum_shares.get(u.stratum) or overall_shares
        # a list absent from a unit's ballot stays at zero there: its share is only ever the unit's own, never pooled in from elsewhere
        shares = {k: (w * own.get(k, 0.0) + (1 - w) * prior.get(k, 0.0)) if (k in u.counted or w == 0.0) else 0.0 for k in keys}
        rows.append((u, r, w, shares))
    base_share_sd = STATION_SD / math.sqrt(2)
    rng = random.Random(seed)
    out = []
    for _ in range(samples):
        turnout = 1.0 + rng.gauss(0.0, TURNOUT_SD)
        national = {k: rng.gauss(0.0, NATIONAL_SHIFT_SD) for k in keys}
        stratum_shift: dict[tuple[str, str], float] = {}
        draw: dict[str, dict[str, float]] = {}
        for u, r, w, shares in rows:
            votes = {k: float(u.counted.get(k, 0)) for k in keys if k in u.counted}
            if r > 0:
                left = max(u.total - u.done, 1)
                r_draw = max(r * turnout * (1.0 + rng.gauss(0.0, REMAINING_SD)), 0.0)
                for k in keys:
                    p = shares[k]
                    if p <= 0.0:
                        continue
                    scale = math.sqrt(max(p * (1 - p), 0.0)) / 0.5
                    key = (u.stratum, k)
                    if key not in stratum_shift:
                        stratum_shift[key] = rng.gauss(0.0, STRATUM_SHIFT_SD * scale)
                    sd = scale * math.sqrt(base_share_sd ** 2 / left + WITHIN_UNIT_SD ** 2 + extra_unit_sd ** 2 + (STRATUM_SHIFT_SD * (1 - w)) ** 2)
                    share = p + rng.gauss(0.0, sd) + stratum_shift[key] + national[k] * scale
                    votes[k] = votes.get(k, 0.0) + r_draw * max(share, 0.0)
            draw[u.key] = votes
        out.append(draw)
    return out
