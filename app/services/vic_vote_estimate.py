"""Estimated valid first-preference votes still to count in Victoria.

Uses the district's own previous formal vote, scaled by enrolment growth when
both rolls are known. This is a historical turnout model, not a VEC forecast.
Preferred votes are never added to first preferences. A call/declaration alone
does not mean all ballots have been counted.
"""
from __future__ import annotations

import json
from pathlib import Path

BASELINE = Path(__file__).resolve().parents[1]/'static/data/australia_vic_turnout_baseline.json'


def positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def estimate(current: dict | None, previous: dict | None, roll: dict | None = None) -> dict:
    current, previous, roll = current or {}, previous or {}, roll or {}
    counted = current.get('formal', 0)
    if not isinstance(counted, int) or isinstance(counted, bool) or counted < 0:
        return {'available': False}
    if current.get('countComplete') is True:
        return {'available': True, 'estimated': False, 'countedVotes': counted,
                'expectedTotalVotes': counted, 'remainingVotes': 0, 'pctCounted': 100,
                'method': 'official_count_complete', 'basis': 'formal_first_preferences'}
    historical = previous.get('formal')
    if not positive(historical): return {'available': False, 'countedVotes': counted}
    # The source's old roll is usable only with the matching historical count.
    old_roll = roll.get('enrolment') if roll.get('formal') == historical else previous.get('enrolment')
    new_roll = current.get('enrolment')
    adjusted = positive(old_roll) and positive(new_roll) and historical <= old_roll
    expected = max(1, round(historical * new_roll / old_roll)) if adjusted else historical
    if positive(new_roll): expected = min(expected, new_roll)
    exceeded = counted >= expected
    expected = max(counted, expected)
    remaining = max(0, expected-counted)
    return {'available': True, 'estimated': True, 'countedVotes': counted,
            'expectedTotalVotes': expected, 'remainingVotes': remaining,
            'pctCounted': min(99.9, counted/expected*100), 'baselineExceeded': exceeded,
            'method': 'previous_formal_vote_scaled_by_enrolment' if adjusted else 'previous_formal_vote',
            'basis': 'formal_first_preferences', 'sourceUrl': previous.get('source'),
            'baselineFormalVotes': historical, 'baselineEnrolment': old_roll if adjusted else None}


def apply(data: dict, baselines: dict | None = None) -> None:
    if data.get('election', {}).get('jurisdiction') != 'VIC': return
    if baselines is None:
        baselines = json.loads(BASELINE.read_text(encoding='utf-8')) if BASELINE.exists() else {}
    previous = data.get('previous', {}).get('districts', {})
    estimates = {}
    for entry in data.get('districtList', []):
        rid = entry['id']
        current = data.get('districts', {}).get(rid)
        est = estimate(current, previous.get(rid), baselines.get('districts', {}).get(rid))
        estimates[rid] = est
        if current is not None: current['voteEstimate'] = est
    data['districtVoteEstimates'] = estimates
    known = [e for e in estimates.values() if e['available']]
    if len(known) != len(estimates) or not known:
        data['voteEstimate'] = {'available': False, 'coveredDistricts': len(known), 'totalDistricts': len(estimates)}
        return
    counted = sum(e['countedVotes'] for e in known)
    expected = sum(e['expectedTotalVotes'] for e in known)
    complete = all(e['method'] == 'official_count_complete' for e in known)
    data['voteEstimate'] = {'available': True, 'estimated': not complete,
        'countedVotes': counted, 'expectedTotalVotes': expected,
        'remainingVotes': sum(e['remainingVotes'] for e in known),
        'pctCounted': 100 if complete else min(99.9, counted/expected*100),
        'method': 'district_estimates_summed', 'basis': 'formal_first_preferences',
        'coveredDistricts': len(known), 'totalDistricts': len(estimates),
        'baselineExceeded': any(e.get('baselineExceeded') for e in known)}
