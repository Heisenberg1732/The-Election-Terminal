"""Vote estimates with an explicit, consistent counting scope.

Prefer the Commission's current estimate of all ballots, including informal
and special ballots, against its count of all ballots. If unavailable, compare
valid party votes with a historical estimate of valid party votes. Never divide
valid votes by expected ballots or relabel voting-place progress as vote progress.
Neither estimate is a bound, certification, or a race call.
"""
from __future__ import annotations
import math


def estimate(counted, statistics, reference, *, is_final=False, national=None):
    result=dict(available=False,estimated=True,scope='valid_party_votes_including_specials')
    if isinstance(counted,bool) or not isinstance(counted,int) or counted<0:
        return dict(result,reason='No valid national count available')
    if is_final:
        return dict(result,available=True,estimated=False,countedVotes=counted,expectedTotalVotes=counted,
            remainingVotes=0,countedPct=100.0,basis='certified_count')
    current=(reference or {}).get('currentElectionEstimate') or {}
    ballots=(national or {}).get('countedBallots')
    ordinary=current.get('ordinaryBallots')
    special=current.get('estimatedSpecialBallots')
    expected=current.get('estimatedTotalBallots')
    # The public preliminary XML includes informal ballots in total_votes_cast.
    # Use that same scope for the denominator from the Commission's release.
    if (all(isinstance(n,int) and not isinstance(n,bool) and n>0 for n in (ballots,ordinary,special,expected))
            and ordinary+special==expected and ballots>=counted
            and current.get('electionDate')=='2026-11-07'
            and (national or {}).get('reportingPct')==100):
        scoped=dict(result,scope='ballots_including_informal_and_specials',countedVotes=ballots,
            countedValidPartyVotes=counted,basis='official_ballot_estimate',sourceUrl=current.get('sourceUrl'),
            referencePublishedDate=current.get('publishedDate'),
            method='Electoral Commission estimate of all ballots, including informal and special ballots; '
                'counted ballots include informal votes. Outstanding special ballots are estimated and may change.')
        if ballots>=expected:
            return dict(scoped,reason='Count exceeds official ballot estimate; outstanding total needs revision',
                supersededExpectedTotalVotes=expected)
        return dict(scoped,available=True,expectedTotalVotes=expected,remainingVotes=expected-ballots,
            countedPct=100*ballots/expected)
    electors=(statistics or {}).get('registeredElectors')
    prior_votes=(reference or {}).get('validPartyVotes')
    prior_electors=(reference or {}).get('registeredElectors')
    year=(reference or {}).get('referenceYear')
    if not all(isinstance(n,int) and not isinstance(n,bool) and n>0 for n in (electors,prior_votes,prior_electors)) or prior_votes>prior_electors:
        return dict(result,reason='Official enrolment or historical reference unavailable')
    if not isinstance(year,int) or isinstance(year,bool) or not 2000<=year<=2100:
        return dict(result,reason='Historical reference year unavailable')
    # Round half up; every input remains separately available for audit.
    expected=math.floor(electors*prior_votes/prior_electors+0.5)
    if counted>=expected:
        # A turnout assumption that the returns have overtaken is no longer
        # a useful total. Do not invent a residual or declare counting complete.
        return dict(result,countedVotes=counted,reason='Count exceeds historical turnout estimate; outstanding total needs revision',
            supersededExpectedTotalVotes=expected)
    return dict(result,available=True,countedVotes=counted,expectedTotalVotes=expected,
        remainingVotes=expected-counted,countedPct=100*counted/expected,
        basis='historical_valid_vote_rate',referenceYear=year,
        currentRegisteredElectors=electors,enrolmentSourceUpdated=statistics.get('sourceUpdated'),
        sourceUrl=reference.get('sourceUrl'),
        method=f'{year} final valid-party-vote rate applied to current official enrolment; actual turnout may differ')
