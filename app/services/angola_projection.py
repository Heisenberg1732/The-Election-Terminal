"""Seat projection for Angola's National Assembly from a live count.

235 seats: 130 from the whole country's vote (abroad included), by the law's quota, and five in each of the 21 provinces by D'Hondt (Lei 36/11, art. 27, as amended; the allocation
rules are in seat_projection.angola_national / angola_province and reproduce the real 2022 seats). There is no projection until all 21 provinces have a count: nothing is guessed for a
province that has not reported. The final counts are drawn province by province as for Spain (vote_projection.sample_unit_votes), whose conservative error sizes are not fitted to past
Angolan elections.

Pure functions; nothing here reads a clock, a file or a database.
"""
from __future__ import annotations

from typing import Mapping

from app.services import seat_projection, spain_projection, vote_projection

NATIONAL_SEATS = 130
PROVINCE_SEATS = 5
PROVINCE_COUNT = 21
TOTAL_SEATS = NATIONAL_SEATS + PROVINCE_SEATS * PROVINCE_COUNT
MAJORITY = TOTAL_SEATS // 2 + 1

largest_party_call = spain_projection.largest_party_call


def _unit(key: str, row: Mapping | None) -> vote_projection.ProjectionUnit | None:
    votes = {p["id"]: int(p["votes"]) for p in (row or {}).get("parties") or []}
    if not row or not row.get("stations") or not row.get("stationsCounted") or not sum(votes.values()):
        return None
    return vote_projection.ProjectionUnit(key, "AO", votes, int(row["stationsCounted"]), int(row["stations"]))


def project_assembly(provinces: Mapping[str, Mapping], abroad: Mapping | None = None, *, final: bool = False, samples: int = 400, seed: int = 2027) -> dict | None:
    """{"final", "total", "majority", "lists": {party: {seats, low, high, chanceMajority, chanceMost}}}, or None while any province has no count. `final` (the CNE has declared it, or every
    station is in) gives the exact allocation of the counted votes."""
    units = [_unit(key, row) for key, row in provinces.items()]
    if len(units) != PROVINCE_COUNT or None in units:
        return None
    overseas = _unit("abroad", abroad)
    if overseas:
        units.append(overseas)
    final = final or all(u.done >= u.total for u in units)
    draws = [{u.key: dict(u.counted) for u in units}] if final else vote_projection.sample_unit_votes(units, samples=samples, seed=seed)
    allotted = []
    for draw in draws:
        nation: dict[str, float] = {}
        totals: dict[str, int] = {}
        for key, votes in draw.items():
            for party, n in votes.items():
                nation[party] = nation.get(party, 0) + n
                totals.setdefault(party, 0)
            if key != "abroad":
                for party, seats in seat_projection.angola_province(votes, seats=PROVINCE_SEATS).items():
                    totals[party] += seats
        for party, seats in seat_projection.angola_national(nation, seats=NATIONAL_SEATS).items():
            totals[party] += seats
        allotted.append(totals)
    return {"final": final, "total": TOTAL_SEATS, "majority": MAJORITY, "lists": spain_projection.seat_summaries(allotted, MAJORITY)}
