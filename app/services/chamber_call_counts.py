"""Real, live count of how many of this cycle's US Senate/House GENERAL
races have been called for each party -- the function the US Senate/
House national map's own "seats up for grabs" bar (see map_app.js's own
renderChamberBalanceBar) polls on election night so those bars actually
fill in, race by race, as real calls come in (+1 to whichever party's
own segment a call just went to, -1 from the real still-uncalled middle
block) -- never a one-time snapshot.

A race counts as "called" here exactly when this app's own Race.status
is CALLED, set by race_calling_service.py's own real reconciliation
sweep (a real ResultsProvider call, or this app's own real arithmetic
clinch) -- never re-derived or guessed at here. The winning party is
read off that race's own real statewide (county_fips IS NULL)
ResultSnapshot row with winner=True, resolved to a DEM/REP/OTHER family
via polling_service.party_family (the same real DEM/REP-vs-full-name
normalization every other cross-source party comparison in this app
already uses, since source data mixes "DEM"/"Democratic"/etc.
inconsistently across ingestion paths).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models.election import OfficeType
from app.services.election_night_summary import seat_accounting


@dataclass(frozen=True)
class ChamberCallCounts:
    total_races: int
    called_dem: int
    called_rep: int
    called_other: int
    uncalled: int


def chamber_call_counts(db: Session, office_type: OfficeType) -> ChamberCallCounts:
    """Real, fresh-from-the-DB count for office_type (OfficeType.SENATE or OfficeType.HOUSE): every eligible voting seat contested this cycle, tallied by its latest ACCEPTED call (see
    election_night_summary.seat_accounting). Each seat counts once however many Race rows belong to it, the non-voting D.C. delegate is excluded from the House total, and a later correction
    or withdrawal replaces an earlier winner. Never cached: it must reflect a call the instant race_calling_service records it."""
    accounting = seat_accounting(db, office_type)
    return ChamberCallCounts(
        total_races=accounting.seats,
        called_dem=accounting.called_dem,
        called_rep=accounting.called_rep,
        called_other=accounting.called_other,
        uncalled=accounting.unresolved,
    )
