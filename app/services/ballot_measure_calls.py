"""Reviewed ballot identities and passage rules, shared by ingestion and display.

A referendum is not a candidate plurality contest: No can win while Yes has
more votes. Network projections are distinct from certification. Estimated
turnout never substitutes for a legally required all-ballot denominator.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path

from app.models.election import CallBasis, OfficeType, RaceStatus

CONFIG = Path(__file__).resolve().parents[2] / 'ingestion/us_ballot_measures_2026.json'
NONVOTES = frozenset({'blank', 'blanks', 'blank votes', 'overvote', 'overvotes', 'over votes', 'undervote', 'undervotes', 'under votes', 'estimated blanks'})


@lru_cache(maxsize=2)
def _read(path, stamp):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def registry():
    return _read(str(CONFIG), CONFIG.stat().st_mtime_ns) if CONFIG.exists() else {'races': {}, 'excluded': {}}


def policy(race):
    if race.office.type != OfficeType.BALLOT_MEASURE:
        return None
    row = registry()['races'].get(str(race.id))
    if row and row['fips'] == race.office.state_fips and row['date'] == str(race.election_date):
        return row['rule']
    return None


def pass_rule_label(rule):
    """"60% rule" (or "2/3 rule") for a measure whose Yes vote needs more than a simple majority; None otherwise."""
    if not rule or 'numerator' not in rule:
        return None
    numerator, denominator = rule['numerator'], rule['denominator']
    if numerator * 2 <= denominator:
        return None
    pct, rest = divmod(numerator * 100, denominator)
    return f'{numerator}/{denominator} rule' if rest else f'{pct}% rule'


def display_rows(rows):
    return [r for r in rows if str(getattr(getattr(r, 'candidate', None), 'name', '')).strip().lower() not in NONVOTES]


def display_candidates(candidates):
    candidates = [c for c in candidates if c['name'].strip().lower() not in NONVOTES]
    if candidates and all(c.get('votes') is not None for c in candidates):
        total = sum(c['votes'] for c in candidates)
        if total:
            candidates = [{**c, 'vote_pct': c['votes']/total} for c in candidates]
    return candidates


@dataclass(frozen=True)
class Decision:
    candidate_id: int
    basis: CallBasis


def decide(race, rows, *, accepted_winner=None):
    """Use only coherent statewide returns and an explicitly reviewed rule."""
    rule = policy(race)
    if rule is None or rule.get('kind') == 'local_aggregate':
        return None
    rows = [r for r in rows if r.county_fips is None and r.votes is not None]
    if not rows or any(not isinstance(r.votes, int) or isinstance(r.votes, bool) or r.votes < 0 for r in rows):
        return None
    candidates = {c.id: c for c in race.candidates}
    by_name = {c.name: c for c in race.candidates}
    choices = []
    for row in rows:
        candidate = candidates.get(getattr(row, 'candidate_id', None)) or by_name.get(getattr(row, 'candidate_external_id', None))
        if candidate is None:
            return None
        if candidate.name.strip().lower() not in NONVOTES:
            choices.append((candidate, row))
    if len({c.id for c, _ in choices}) != len(choices) or not choices:
        return None
    total = sum(r.votes for _, r in choices)
    if total <= 0:
        return None
    final = all(r.is_final for r in rows)
    projected = {c.id for c, r in choices if getattr(r, 'network_call', False)}
    # A previously accepted projection survives new counts only while the
    # legally winning side is still the same. A raw old plurality flag isn't
    # enough to override a supermajority rule.
    if accepted_winner is None and race.status == RaceStatus.CALLED:
        stored = {c.id for c, r in choices if getattr(r, 'winner', False)}
        if len(stored) == 1:
            accepted_winner = next(iter(stored))
    if accepted_winner is not None and not projected and getattr(race, 'call_basis', None) == CallBasis.NETWORK_PROJECTION:
        projected.add(accepted_winner)
    if rule.get('kind') == 'plurality_advisory':
        top = max(r.votes for _, r in choices)
        winners = [c.id for c, r in choices if r.votes == top]
        current = winners[0] if len(winners) == 1 else None
    else:
        sides = {str(c.party).upper(): (c, r) for c, r in choices}
        if set(sides) != {'YES', 'NO'} or len(choices) != 2:
            return None
        yes = sides['YES'][1].votes
        numerator, denominator = rule['numerator'], rule['denominator']
        comparison = yes * denominator - total * numerator
        passes = comparison >= 0 if rule.get('inclusive') else comparison > 0
        current = sides['YES' if passes else 'NO'][0].id
    if current is None:
        return None
    if projected == {current}:
        return Decision(current, CallBasis.PROVIDER_FINAL if final else CallBasis.NETWORK_PROJECTION)
    if projected:
        return None  # conflicting source decisions need review, never a new arithmetic guess
    if final:
        if rule.get('additional_denominator_required') and candidates[current].party.upper() == 'YES':
            return None  # final vote totals alone do not prove a turnout floor
        return Decision(current, CallBasis.PROVIDER_FINAL)
    if rule.get('require_external_projection'):
        return None  # extended mail counts cannot be bounded by a feed's estimated "complete" percentage
    # Reuse the established source-complete clinch policy and 0.5% reserve.
    # Partial source estimates do not establish mathematical impossibility.
    from app.services import race_calling_service as calls
    progress = calls._clinch_pct_reporting(rows, complete_source_progress=True)
    if progress is None or progress < calls.MIN_PCT_REPORTING_FOR_CLINCH:
        return None
    remaining = calls.estimated_outstanding_votes(total, progress)
    if rule.get('kind') == 'plurality_advisory':
        if calls.is_mathematically_clinched([r.votes for _, r in choices], progress):
            return Decision(current, CallBasis.MATH_CLINCHED)
    else:
        low = yes * denominator - (total + remaining) * numerator
        high = (yes + remaining) * denominator - (total + remaining) * numerator
        yes_safe = low >= 0 if rule.get('inclusive') else low > 0
        no_safe = high < 0 if rule.get('inclusive') else high <= 0
        if no_safe:
            return Decision(sides['NO'][0].id, CallBasis.MATH_CLINCHED)
        if yes_safe and not rule.get('additional_denominator_required'):
            return Decision(sides['YES'][0].id, CallBasis.MATH_CLINCHED)
    return None
