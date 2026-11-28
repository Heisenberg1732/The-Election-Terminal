"""Estimates have their own denominator and never create a final result."""
import json
from pathlib import Path
import pytest
from app.services.nz_vote_estimate import estimate
from app.services import nz_results_client as source
from app.services.nz_results import merge
from tests.test_nz_results import FIX,meta,live,NOW

REF=json.loads((Path(__file__).resolve().parents[1]/'app/static/data/nz_vote_estimate_reference.json').read_text())


def test_current_official_ballot_estimate_replaces_historical_turnout():
    national=dict(countedBallots=2432403,reportingPct=100)
    result=estimate(2418565,{'registeredElectors':3796891},REF,national=national)
    assert result['basis']=='official_ballot_estimate'
    assert result['scope']=='ballots_including_informal_and_specials'
    assert result['countedVotes']==2432403  # includes informal ballots in both numerator and denominator
    assert result['countedValidPartyVotes']==2418565
    assert result['expectedTotalVotes']==2831768 and result['remainingVotes']==399365
    assert result['countedPct']==pytest.approx(85.8969732)
    assert result['estimated'] and 'special' in result['method']


def test_source_ballot_count_is_separate_from_party_votes(meta):
    from xml.etree import ElementTree as ET
    root=ET.fromstring((FIX/'election.xml').read_bytes())
    root.set('updated','2026-11-07T19:30:00')
    root.find('./statistics/total_votes_cast').text='110'
    root.find('./partystatus/party/votes').text='100'
    parsed=source.national(ET.tostring(root),meta,NOW)
    assert parsed['countedBallots']==110 and parsed['totalVotes']==100


@pytest.mark.parametrize('ballots',[None,True,-1,100])
def test_invalid_ballot_count_cannot_mix_valid_votes_with_ballot_estimate(ballots):
    result=estimate(2418565,{'registeredElectors':3796891},REF,
        national=dict(countedBallots=ballots,reportingPct=100))
    assert result['basis']=='historical_valid_vote_rate'
    assert result['scope']=='valid_party_votes_including_specials'


def test_overtaken_official_estimate_is_not_certification_or_a_fallback_to_old_turnout():
    result=estimate(2900000,{'registeredElectors':3796891},REF,
        national=dict(countedBallots=3000000,reportingPct=100))
    assert not result['available'] and 'remainingVotes' not in result
    assert result['basis']=='official_ballot_estimate'


def test_merge_uses_ballot_progress_without_changing_valid_party_results(meta):
    data=live(meta)
    data['national'].update(totalVotes=2418565,countedBallots=2432403,reportingPct=100)
    out=merge(json.loads((FIX/'presentation.json').read_text()),data,now=NOW)
    assert out['totalVotes']==2418565
    assert out['voteEstimate']['remainingVotes']==399365
    assert out['voteEstimate']['countedPct']==pytest.approx(85.8969732)
    assert not out['isFinal'] and not out['specialVotesComplete']
    assert out['projection'] is None or not out['projection']['eligibleForCall']


def test_expected_party_votes_and_remaining_counts_include_final_specials():
    result=estimate(600000,{'registeredElectors':3796891},REF)
    assert result['available'] and result['estimated']
    assert result['expectedTotalVotes']==2935163
    assert result['remainingVotes']==2335163
    assert result['countedPct']==pytest.approx(600000/2935163*100)
    assert result['scope']=='valid_party_votes_including_specials'


@pytest.mark.parametrize('counted,stats,ref',[
    (None,{},REF),(True,{},REF),(-1,{},REF),(1,{},REF),
    (100,{'registeredElectors':0},REF),(100,{'registeredElectors':True},REF),
    (100,{'registeredElectors':3796891},{}),
    (100,{'registeredElectors':3796891},{'validPartyVotes':20,'registeredElectors':10,'referenceYear':2023}),
])
def test_missing_or_invalid_data_does_not_invent_estimates(counted,stats,ref):
    assert not estimate(counted,stats,ref)['available']


def test_estimate_does_not_become_a_final_total_when_count_overtakes_it():
    result=estimate(3000000,{'registeredElectors':3796891},REF)
    assert not result['available'] and 'remainingVotes' not in result
    final=estimate(3000000,None,None,is_final=True)
    assert final['countedPct']==100 and final['remainingVotes']==0 and not final['estimated']


def test_statistics_parser_preserves_official_enrolment():
    stats=source.election_statistics((FIX/'statistics.xml').read_bytes(),NOW)
    assert stats['registeredElectors']==3796891
    assert stats['sourceUrl'].endswith('/statistics.xml')


def test_national_estimate_does_not_relabel_source_places_or_turnout(meta):
    data=live(meta)
    data['statistics']=source.election_statistics((FIX/'statistics.xml').read_bytes(),NOW)
    data['national']['totalVotes']=600000
    data['national']['reportedTurnoutPct']=15.8
    data['national']['reportingPct']=8.5
    out=merge(json.loads((FIX/'presentation.json').read_text()),data,now=NOW)
    assert out['reportingPct']==8.5 and out['reportingBasis']=='voting_places'
    assert out['voteEstimate']['countedPct']==pytest.approx(20.442,abs=.001)
    assert out['voteEstimate']['remainingVotes']==2335163
    assert 'voteEstimate' not in out['electorates'][0]
    assert out['projection'] is None or not out['projection']['eligibleForCall']
