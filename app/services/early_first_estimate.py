"""Votes remaining where the source posts early votes BEFORE any precinct (Louisiana).

There, "share of precincts reporting" describes Election Day precincts only. Dividing the whole count by it gives millions of "votes left" while early votes are in and
hardly any precinct is. So the estimate is built parish by parish from the early vote itself:

  early vote     the parish's last posting while its precinct share was still 0 (else its first posting at 10% or less)
  Election Day   early x (1 - s) / s, where s is the share early votes had of the parish's votes in the reference election; from 20% of precincts in it moves toward what
                 those precincts actually show, and from 60% it is their figure alone
  no early vote  sized from the parish's first-round total (or the reference election) at the rate the other parishes are running

The reference shares are data, not code: ingestion/early_vote_reference.json (python -m ingestion.build_early_vote_reference). A state is covered when it is listed there.
An ESTIMATE, for display ("Votes Left"). Nothing here is used to call a race.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.election import Race, ResultSnapshot

REFERENCE_PATH = Path(__file__).resolve().parents[2] / "ingestion" / "early_vote_reference.json"
FIRST_ROUND_WITHIN_DAYS = 120
BLEND_FROM, BLEND_FULL = 0.2, 0.6


def reference(state_fips: str) -> dict | None:
    try:
        return json.loads(REFERENCE_PATH.read_text(encoding="utf-8")).get(state_fips)
    except (OSError, ValueError):
        return None


def parish_histories(rows) -> dict[str, dict]:
    """{parish: {counted, share, final, early}} from the race's parish rows, oldest first."""
    votes: dict[str, dict] = {}
    out: dict[str, dict] = {}
    first_low: dict[str, tuple] = {}
    for row in rows:
        county = row.county_fips
        votes.setdefault(county, {})[row.candidate_id] = row.votes or 0
        total = sum(votes[county].values())
        state = out.setdefault(county, {"early": None})
        state.update(counted=total, share=row.pct_reporting or 0.0, final=bool(row.is_final))
        if not total:
            continue
        if not state["share"]:
            state["early"] = total
        elif state["share"] <= 0.1 and first_low.get(county, (row.timestamp,))[0] == row.timestamp:
            first_low[county] = (row.timestamp, total)
    for county, (_, total) in first_low.items():
        if out[county]["early"] is None:
            out[county]["early"] = total
    return out


def estimate(histories: dict[str, dict], sizes: dict[str, int], shares: dict[str, float], statewide_share: float, turnout_ratio: float | None) -> dict[str, float] | None:
    """{parish: votes estimated remaining}. `sizes`: each parish's total in the first round (or the reference election). `turnout_ratio`: used only before any early vote
    is in (an expected turnout as a share of `sizes`); without it nothing is estimated until there are votes to go on."""
    def share_of(county: str) -> float:
        return shares.get(county) or statewide_share

    expected_early = {c: h["early"] / share_of(c) for c, h in histories.items() if h["early"]}
    sized = sum(sizes.get(c, 0) for c in expected_early)
    rate = sum(total for c, total in expected_early.items() if sizes.get(c)) / sized if sized else turnout_ratio
    remaining: dict[str, float] = {}
    for county in set(sizes) | set(histories):
        h = histories.get(county) or {"counted": 0, "share": 0.0, "final": False, "early": None}
        counted, reported, s = h["counted"], h["share"], share_of(county)
        if h["final"] or reported >= 1:
            remaining[county] = 0.0
            continue
        if h["early"]:
            election_day = h["early"] * (1 - s) / s
            if reported >= BLEND_FROM:
                weight = min(1.0, (reported - BLEND_FROM) / (BLEND_FULL - BLEND_FROM))
                election_day = (1 - weight) * election_day + weight * max(counted - h["early"], 0) / reported
            remaining[county] = election_day * (1 - reported)
            continue
        if not sizes.get(county) or rate is None:
            if counted:                                     # votes in, nothing to size the parish by: no figure for it, so none for the district
                return None
            continue
        total = rate * sizes[county]
        remaining[county] = max(total - counted, total * (1 - s) * (1 - reported))
    return remaining or None


def remaining_by_parish(db: Session, race: Race) -> dict[str, float] | None:
    """The estimate for one race, or None where this method does not apply (another state, the reference election or earlier). A call does not switch it off: precincts can
    still be out when a race is called, and the precinct-share figure would come back."""
    ref = reference(race.office.state_fips)
    if ref is None or race.election_date is None or race.election_date <= date.fromisoformat(ref["electionDate"]):
        return None
    columns = (ResultSnapshot.county_fips, ResultSnapshot.candidate_id, ResultSnapshot.votes, ResultSnapshot.pct_reporting, ResultSnapshot.is_final, ResultSnapshot.timestamp)

    def rows(race_id: int):
        return db.query(*columns).filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.isnot(None)).order_by(ResultSnapshot.timestamp, ResultSnapshot.id)

    earlier = (db.query(Race).filter(Race.office_id == race.office_id, Race.election_type == race.election_type, Race.election_date < race.election_date)
               .order_by(Race.election_date.desc()).first())
    sizes: dict[str, int] = {}
    if earlier is not None and (race.election_date - earlier.election_date).days <= FIRST_ROUND_WITHIN_DAYS:
        sizes = {county: h["counted"] for county, h in parish_histories(rows(earlier.id)).items()}
    # Before any vote: statewide early voting for this election against the reference election's, where it has been entered.
    before = ref.get("earlyVotesBeforeElection", {}).get(race.election_date.isoformat())
    ratio = before / ref["statewideEarlyVotes"] if before and ref.get("statewideEarlyVotes") else None
    return estimate(parish_histories(rows(race.id)), sizes, ref.get("parishShares", {}), ref["statewideShare"], ratio)


def vote_estimate(by_parish: dict[str, float] | None, counted: int, precinct_share: float | None, is_final: bool, county_fips: str | None = None) -> tuple[int, float] | None:
    """(votes estimated remaining, share of the expected vote in) for a district, or one of its parishes."""
    if not by_parish or (county_fips is not None and county_fips not in by_parish):
        return None
    if is_final or (precinct_share or 0.0) >= 1:
        return 0, 1.0
    remaining = by_parish[county_fips] if county_fips is not None else sum(by_parish.values())
    return round(remaining), (counted / (counted + remaining) if counted + remaining else 1.0)
