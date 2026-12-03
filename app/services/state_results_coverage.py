"""Which states have ANY real live-results source wired up, and the derived
`live_state` shown for a race whose polls have closed (improvements.txt plan,
sections 2f/3). Three honest answers, never a guess:

- UNAVAILABLE: polls closed, no provider covers this state at all -- the UI
  says "data unavailable" rather than implying results are coming.
- AWAITING: a provider covers the state but has delivered no real snapshot
  for this race yet (polls just closed / feed hasn't started).
- LIVE: real snapshots exist.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.election import ClarityElection, EnhancedVotingElection, Race, ResultSnapshot

# Providers whose coverage is driven by a config table rather than a fixed
# state set (STATE_FIPS_COVERAGE is None on them).
_BESPOKE_COVERAGE: frozenset[str] | None = None


_BESPOKE_GENERAL_COVERAGE: frozenset[str] | None = None


def _bespoke_states(general: bool = False) -> frozenset[str]:
    """States a fixed-coverage provider can serve. For a GENERAL-stage race only providers verified for the general count (ResultsProvider.GENERAL_ELECTION_READY): the
    composite does not consult the others for a general, so counting them would show 'awaiting results' for a state nothing is polling."""
    global _BESPOKE_COVERAGE, _BESPOKE_GENERAL_COVERAGE
    cached = _BESPOKE_GENERAL_COVERAGE if general else _BESPOKE_COVERAGE
    if cached is None:
        from app.services import results_provider as rp

        from app.services.ncsbe_client import NcsbeResultsProvider  # adapters that live in their own module (they import results_provider)

        fixed: set[str] = set(NcsbeResultsProvider.STATE_FIPS_COVERAGE)
        for cls in vars(rp).values():
            if isinstance(cls, type) and issubclass(cls, rp.ResultsProvider) and (not general or cls.GENERAL_ELECTION_READY):
                cov = getattr(cls, "STATE_FIPS_COVERAGE", None)
                if cov:
                    fixed |= set(cov)
        cached = frozenset(fixed)
        if general:
            _BESPOKE_GENERAL_COVERAGE = cached
        else:
            _BESPOKE_COVERAGE = cached
    return cached


def covered_state_fips(db: Session, general: bool = False) -> set[str]:
    covered = set(_bespoke_states(general))
    if not general:                                                         # Clarity is not verified for any general yet; Enhanced Voting rows are read by date
        covered |= {row.state_fips for row in db.query(ClarityElection.state_fips).all()}
    covered |= {row.state_fips for row in db.query(EnhancedVotingElection.state_fips).all()}
    if general:
        from app.services.us_general_results import configured_states
        covered |= configured_states()
    return covered


def live_state(effective_status: str, state_fips: str, covered: set[str], has_snapshots: bool, race=None) -> str | None:
    """None for a race that isn't in the live window (UPCOMING / CALLED)."""
    if effective_status != "LIVE":
        return None
    if has_snapshots:
        return "LIVE"
    if race is not None and getattr(race.election_type, 'value', None)=='GENERAL':
        from app.services.us_general_results import read_registry
        registry=read_registry()
        if registry['races'] and str(race.election_date)==registry.get('election_date'):
            binding=registry['races'].get(str(race.id))
            supported=bool(binding and not binding.get('disabled_reason')) or str(race.id) in registry.get('official_rosters',{})
            from app.services.statewide_secondary import registry as secondary_registry
            secondary=secondary_registry()
            supported=supported or str(race.id) in secondary['races'] or str(race.id) in secondary.get('joint_tickets',{}) or str(race.id) in secondary.get('aliases',{})
            return 'AWAITING' if supported else 'UNAVAILABLE'
    return "AWAITING" if state_fips in covered else "UNAVAILABLE"


def race_ids_with_snapshots(db: Session, race_ids: list[int]) -> set[int]:
    if not race_ids:
        return set()
    # One index seek per race: DISTINCT walked every history row (several seconds for Georgia's race list).
    rows = db.query(Race.id).filter(Race.id.in_(race_ids), db.query(ResultSnapshot.id).filter(ResultSnapshot.race_id == Race.id).exists()).all()
    return {r[0] for r in rows}
