"""Victorian preferential calls resolve real winners without changing votes."""
from copy import deepcopy
from datetime import datetime,timezone

from app.services import vic_calls as v


def district():
    return {'formal':5000,'declared':False,'winner':None,
        'sourceUpdated':datetime.now(timezone.utc).isoformat(),
        'voteEstimate':{'available':True,'pctCounted':70,'remainingVotes':2100},
        'candidates':[{'name':'Ann Example','partyId':'ALP','party':'Labor','votes':3000},
                      {'name':'Bob Sample','partyId':'LIB','party':'Liberal','votes':2000}]}


def test_source_projected_winner_need_not_lead_on_first_preferences():
    d=district();original=deepcopy(d)
    data={'districts':{'test':d}}
    v.apply(data,{'test':{'partyId':'LIB','candidateName':'Bob Sample','status':'PROJECTED','source':'ABC News'}})
    assert d['calledWinner']['name']=='Bob Sample' and d['called']
    assert not d['declared'] and d['winner'] is None and d['callCharacterization'] is None
    assert d['formal']==original['formal'] and d['candidates']==original['candidates']
    assert d['voteEstimate']==original['voteEstimate']


def test_source_candidate_mismatch_cannot_call_the_party_nominee():
    d=district();v.apply({'districts':{'test':d}}, {'test':{'partyId':'LIB','candidateName':'Someone Else'}})
    assert not d['called'] and 'projection' not in d


def test_two_independents_need_exact_candidate_identity():
    d=district()
    for c in d['candidates']: c['partyId']='IND'
    assert v.matched_projection(d,{'partyId':'IND'}) is None
    assert v.matched_projection(d,{'partyId':'IND','candidateName':'Ann Example'})['name']=='Ann Example'


def test_no_source_call_stays_undecided_despite_first_preference_lead():
    d=district();v.apply({'districts':{'test':d}}, {})
    assert not d['called'] and d['calledWinner'] is None
    assert d['callCharacterization']['state']=='too_close'
    d['voteEstimate']['pctCounted']=25
    v.apply({'districts':{'test':d}}, {})
    assert d['callCharacterization']['state']=='too_early'


def test_outage_retains_matched_projection_and_explicit_source_withdrawal_removes_it():
    d=district();v.apply({'districts':{'test':d}}, {'test':{'partyId':'LIB'}})
    v.apply({'districts':{'test':d}}, None)
    assert d['calledWinner']['name']=='Bob Sample'
    v.apply({'districts':{'test':d}}, {})
    assert not d['called']


def test_official_declaration_has_precedence_over_news_projection():
    d=district();d['winner']={'name':'Ann Example','partyId':'ALP','party':'Labor'};d['declared']=True
    v.apply({'districts':{'test':d}}, {'test':{'partyId':'LIB'}})
    assert d['calledWinner']==d['winner'] and d['called']
