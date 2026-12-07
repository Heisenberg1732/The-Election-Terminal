"""Seats in a proportional (party-list) legislature from votes: the legal allocation, and a projection of it from a live count.

Serbia's rule (Law on the Election of Members of Parliament): 250 seats in one nationwide constituency, allocated by the D'Hondt highest-quotient method among the lists that clear 3% of the
voters who voted; lists of national minority parties are exempt from the threshold and, when they are below it, have their quotients increased by 35%. `allocate` applies exactly that and
reproduces the real December 2023 Assembly from the real 2023 votes (SNS 129, Serbia Against Violence 65, SPS 18, NADA 13, Mi-GIN 13, SVM 6, SPP 2, SDA Sandzak 2, Albanian list 1, Russian
Party 1) -- see tests/test_seat_projection.py.

While votes are still coming in, seats cannot be known: `project_seats` draws many plausible FINAL vote totals (vote_projection.sample_final_votes: the remaining vote per unit, pooled by
region, with the model's error sources), allocates seats for each draw, and reports each list's median seats and its 5th-95th percentile range, plus the chance of a majority. A list whose
range is a single number cannot change seats on any plausible outcome; a wide range says the count could still move it. At 100% counted the range collapses to the actual allocation
(`final_seats`), which is exact.

Pure functions; nothing here reads a clock, a file or a database.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Sequence

MINORITY_BONUS = 1.35


def allocate(
    votes: Mapping[str, float],
    voted: float,
    *,
    seats: int = 250,
    threshold: float = 0.03,
    minority: Iterable[str] = (),
    minority_bonus: float = MINORITY_BONUS,
) -> dict[str, int]:
    """Seats per list. `voted` is the number of voters who voted (the threshold's denominator, valid and invalid ballots). Lists below the threshold win nothing unless they are minority
    lists, which stay in with a 35% quotient bonus while below it."""
    minority = set(minority)
    quotients: list[tuple[float, str]] = []
    for key, v in votes.items():
        if v <= 0:
            continue
        below = v / voted < threshold if voted > 0 else True
        if below and key not in minority:
            continue
        factor = minority_bonus if (below and key in minority) else 1.0
        quotients.extend((v * factor / divisor, key) for divisor in range(1, seats + 1))
    quotients.sort(reverse=True)
    out: dict[str, int] = {}
    for _, key in quotients[:seats]:
        out[key] = out.get(key, 0) + 1
    return out


def bader_ofer(
    votes: Mapping[str, float],
    *,
    seats: int = 120,
    threshold: float = 0.0325,
    agreements: Iterable[tuple[str, str]] = (),
) -> dict[str, int]:
    """Israel's Knesset allocation (Bader-Ofer): lists under `threshold` of the valid votes (3.25%) win nothing; the rest get a seat per full quotient (qualifying votes / seats), and the seats
    left over go one at a time to the highest average votes / (seats + 1). `agreements` are pairs of lists that signed a surplus-vote agreement: in the second stage the pair competes as one
    list (its votes over its seats + 1) and a seat it wins goes to the partner with the higher average. The agreements are signed before the election and published by the Central Elections
    Committee, not carried by the live vote feed, so unless they are given this is the allocation without them -- which can differ from the official one by a seat for the largest lists."""
    valid = sum(v for v in votes.values() if v > 0)
    if valid <= 0:
        return {}
    qualified = {k: v for k, v in votes.items() if v > 0 and v / valid >= threshold}
    if not qualified:
        return {}
    quotient = sum(qualified.values()) / seats
    won = {k: int(v // quotient) for k, v in qualified.items()}
    partner = {}
    for a, b in agreements:
        if a in qualified and b in qualified:
            partner[a], partner[b] = b, a
    for _ in range(seats - sum(won.values())):
        best, best_avg = None, -1.0
        for k, v in qualified.items():
            other = partner.get(k)
            if other is not None:
                if k > other:
                    continue                                        # a pair is considered once
                avg = (v + qualified[other]) / (won[k] + won[other] + 1)
            else:
                avg = v / (won[k] + 1)
            if avg > best_avg:
                best, best_avg = k, avg
        other = partner.get(best)
        if other is not None:
            pick = best if qualified[best] / (won[best] + 1) >= qualified[other] / (won[other] + 1) else other
            won[pick] += 1
        else:
            won[best] += 1
    return {k: n for k, n in won.items() if n}


def angola_province(votes: Mapping[str, float], *, seats: int = 5) -> dict[str, int]:
    """One Angolan provincial constituency (Lei 36/11, art. 27(2)): D'Hondt with divisors 1 to 5, no threshold. Where the last seat falls between equal quotients of different lists it goes
    to the list with fewer votes not yet turned into seats -- the votes of that list's quotient being weighed against the seats it already holds. Reproduces all 18 provinces' real 2022
    seats from their real votes."""
    held = {key: 0 for key, v in votes.items() if v > 0}
    for _ in range(seats):
        if not held:
            break
        quotient = max(votes[k] / (held[k] + 1) for k in held)
        tied = [k for k in held if votes[k] / (held[k] + 1) == quotient]
        pick = min(tied, key=lambda k: (votes[k] - held[k] * quotient, k))
        held[pick] += 1
    return {k: n for k, n in held.items() if n}


def angola_national(votes: Mapping[str, float], *, seats: int = 130) -> dict[str, int]:
    """Angola's 130-seat national constituency (Lei 36/11, art. 27(3)-(4)): the quotient is every valid vote (abroad included) over 130; each list gets a seat per full quotient, and the seats
    left over go in order of the largest remainder, but only among lists that have already elected a deputy. Read as "a seat from the full quotient": this reproduces the real 2022 national
    seats (MPLA 67, UNITA 57, PRS 2, FNLA 2, PHA 2)."""
    valid = sum(v for v in votes.values() if v > 0)
    if valid <= 0:
        return {}
    quota = valid / seats
    held = {k: int(v // quota) for k, v in votes.items() if v >= quota}
    order = sorted(held, key=lambda k: (-(votes[k] - held[k] * quota), -votes[k], k))
    spare = seats - sum(held.values())
    index = 0
    while spare > 0 and order:
        held[order[index % len(order)]] += 1
        index += 1
        spare -= 1
    return held


def _percentile(sorted_values: Sequence[int], q: float) -> int:
    return sorted_values[min(len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1)))))]


def project_seats(
    draws: Sequence[Mapping[str, float]],
    invalid_ratio: float,
    *,
    seats: int = 250,
    threshold: float = 0.03,
    minority: Iterable[str] = (),
    allocator=None,
) -> dict[str, dict]:
    """Per list: {seats (median), low, high (5th-95th percentile), chance of at least one seat} over the draws of final votes. `invalid_ratio` is invalid ballots per valid ballot (so the
    threshold can use voters who voted). `allocator`, when given, replaces the D'Hondt allocation (votes -> seats per list), e.g. Israel's Bader-Ofer. Also the chance each list wins an outright majority of seats, under key "_majority"."""
    minority = set(minority)
    tallies: dict[str, list[int]] = {}
    won_majority: dict[str, int] = {}
    half = seats // 2 + 1
    for votes in draws:
        voted = sum(votes.values()) * (1.0 + invalid_ratio)
        result = allocator(votes) if allocator else allocate(votes, voted, seats=seats, threshold=threshold, minority=minority)
        for key in votes:
            tallies.setdefault(key, []).append(result.get(key, 0))
        for key, n in result.items():
            if n >= half:
                won_majority[key] = won_majority.get(key, 0) + 1
    out: dict[str, dict] = {}
    for key, counts in tallies.items():
        counts = sorted(counts)
        out[key] = {
            "seats": _percentile(counts, 0.5), "low": _percentile(counts, 0.05), "high": _percentile(counts, 0.95),
            "chanceAny": round(sum(1 for c in counts if c > 0) / len(counts), 3), "chanceMajority": round(won_majority.get(key, 0) / len(draws), 3) if draws else 0.0,
        }
    return out


def final_seats(votes: Mapping[str, float], voted: float, *, seats: int = 250, threshold: float = 0.03, minority: Iterable[str] = ()) -> dict[str, dict]:
    """The exact allocation once every vote is counted, in the same shape as `project_seats` (low == high == seats)."""
    result = allocate(votes, voted, seats=seats, threshold=threshold, minority=minority)
    half = seats // 2 + 1
    return {
        key: {"seats": result.get(key, 0), "low": result.get(key, 0), "high": result.get(key, 0), "chanceAny": 1.0 if result.get(key, 0) else 0.0,
              "chanceMajority": 1.0 if result.get(key, 0) >= half else 0.0}
        for key in votes
    }
