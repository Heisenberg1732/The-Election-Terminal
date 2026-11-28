"""Estimate actual remaining valid votes without confusing turnout and reporting."""
from copy import deepcopy

import pytest

from app.services import vic_vote_estimate as v


def test_own_historical_turnout_scaled_to_current_roll():
    e=v.estimate({'formal':20000,'enrolment':55000}, {'formal':40000,'source':'https://example.test/2022'},
                 {'formal':40000,'enrolment':50000})
    assert e['expectedTotalVotes']==44000 and e['remainingVotes']==24000
    assert e['pctCounted']==pytest.approx(45.454545)
    assert e['method']=='previous_formal_vote_scaled_by_enrolment'
    # 55,000 registered voters are not 55,000 expected valid votes.
    assert e['expectedTotalVotes']!=55000


def test_missing_old_roll_uses_existing_previous_vote_not_the_whole_roll():
    e=v.estimate({'formal':20000,'enrolment':55000}, {'formal':40000})
    assert e['expectedTotalVotes']==40000 and e['remainingVotes']==20000 and e['pctCounted']==50
    assert e['method']=='previous_formal_vote'


def test_mismatched_historical_roll_is_not_used():
    e=v.estimate({'formal':20000,'enrolment':55000},{'formal':40000},{'formal':100,'enrolment':50000})
    assert e['expectedTotalVotes']==40000


def test_declaration_or_projection_does_not_mean_all_votes_counted():
    e=v.estimate({'formal':20000,'enrolment':55000,'declared':True,'winner':{'partyId':'LIB'},
                  'projection':{'status':'PROJECTED'}},{'formal':40000})
    assert e['remainingVotes']==20000 and e['pctCounted']==50


def test_preferred_votes_not_counted_twice():
    e=v.estimate({'formal':20000,'finalCount':{'total':19000},'informal':1000},{'formal':40000})
    assert e['countedVotes']==20000


def test_estimate_exhausted_is_not_certification():
    e=v.estimate({'formal':41000},{'formal':40000})
    assert e['remainingVotes']==0 and e['pctCounted']==99.9 and e['baselineExceeded']
    assert e['expectedTotalVotes']==41000


def test_explicit_completed_count_has_zero_left():
    e=v.estimate({'formal':41000,'countComplete':True},None)
    assert e['remainingVotes']==0 and e['pctCounted']==100 and not e['estimated']


@pytest.mark.parametrize('previous',[None,{}, {'formal':0}, {'formal':True}])
def test_missing_history_stays_unknown(previous):
    assert not v.estimate({'formal':20000},previous)['available']


def sample():
    return {'election':{'jurisdiction':'VIC','final':True},'districtList':[{'id':'a'},{'id':'b'}],
        'districts':{'a':{'formal':100,'enrolment':200,'declared':True}},
        'previous':{'districts':{'a':{'formal':150},'b':{'formal':200}}}}


def test_all_district_estimates_reconcile_and_unreported_districts_have_left():
    data=sample();original=deepcopy(data)
    v.apply(data,{})
    assert data['voteEstimate']['expectedTotalVotes']==350
    assert data['voteEstimate']['remainingVotes']==250
    assert data['voteEstimate']['countedVotes']==100
    assert data['districtVoteEstimates']['b']['remainingVotes']==200
    assert data['voteEstimate']['pctCounted']==pytest.approx(100/350*100)
    assert data['districts']['a']['formal']==original['districts']['a']['formal']
    assert data['previous']==original['previous']


def test_incomplete_history_does_not_disguise_partial_state_estimate_as_complete():
    data=sample();del data['previous']['districts']['b'];v.apply(data,{})
    assert not data['voteEstimate']['available'] and data['voteEstimate']['coveredDistricts']==1


def test_new_vote_batch_recomputes_remaining_without_changing_source_votes():
    data=sample();v.apply(data,{});before=data['voteEstimate']['remainingVotes']
    data['districts']['a']['formal']+=25;v.apply(data,{})
    assert data['voteEstimate']['remainingVotes']==before-25
