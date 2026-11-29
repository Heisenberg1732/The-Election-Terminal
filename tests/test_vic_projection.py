"""Independent preference calls and conservative government seat bounds."""
from copy import deepcopy

from app.services import vic_projection as v


def district(a=9000,b=1000,expected=12000):
    candidates=[{'name':'Ann','party':'Liberal','partyId':'LIB','votes':a},
                {'name':'Bob','party':'Labor','partyId':'ALP','votes':b}]
    return {'candidates':deepcopy(candidates),'formal':a+b,'winner':None,'declared':False,
        'finalCount':{'candidates':candidates,'total':a+b},
        'voteEstimate':{'available':True,'expectedTotalVotes':expected,'pctCounted':(a+b)/expected*100}}


def test_strong_preferred_count_has_own_projection_and_does_not_change_votes():
    d=district();original=deepcopy(d);p=v.district_projection(d)
    assert p['state']=='PROJECTED' and p['candidateName']=='Ann'
    assert p['source']=='Election Terminal' and p['winProbability']>=.995
    assert d==original and p['remainingPreferenceVotes']==2000


def test_close_preferred_count_is_not_called():
    assert v.district_projection(district(5100,4900,20000))['state']=='UNCALLED'


def test_unprocessed_first_preferences_remain_in_preference_estimate():
    d=district();d['formal']=11000
    assert v.district_projection(d)['remainingPreferenceVotes']==2000


def test_indicative_pair_cannot_call_over_a_stronger_excluded_contender():
    d=district();d['candidates'].append({'name':'Chris','partyId':'GRN','votes':1500})
    assert v.district_projection(d)['state']=='UNCALLED'
    assert 'exclude' in v.district_projection(d)['reason']


def test_turnout_model_exhaustion_or_missing_pair_stays_unknown():
    d=district();d['voteEstimate']['baselineExceeded']=True
    assert v.district_projection(d)['state']=='UNCALLED'
    d=district();d['finalCount']=None
    assert v.district_projection(d)['state']=='UNCALLED'


def settled(parties):
    return {str(i):{'winner':{'partyId':p},'calledWinner':{'partyId':p},'candidates':[{'partyId':p}]} for i,p in enumerate(parties)}


def test_coalition_majority_does_not_imply_liberal_party_majority():
    d=settled(['LIB']*40+['NAT']*10+['ALP']*30+['GRN']*8)
    p=v.national_projection(d,88)
    assert p['largestParty']=='LIB'
    assert p['government']=={'bloc':'COALITION','type':'majority','minSeats':50,'maxSeats':50}


def test_largest_party_short_of_a_majority_gets_minority_assessment():
    d=settled(['ALP']*40+['LIB']*25+['NAT']*5+['GRN']*18)
    p=v.national_projection(d,88)
    assert p['largestParty']=='ALP' and p['government']['type']=='minority'


def test_unresolved_seats_block_premature_largest_and_majority_labels():
    d=settled(['LIB']*20)
    p=v.national_projection(d,88)
    assert p['state']=='TOO_EARLY' and p['government'] is None and p['largestParty'] is None
    assert p['undecidedSeats']==68


def test_apply_replaces_news_call_with_own_math_without_finalizing_count():
    d=district();d['projection']={'partyId':'ALP','source':'ABC News'}
    original=deepcopy(d);data={'districts':{'a':d},'election':{'seats':88}}
    v.apply(data)
    assert d['calledWinner']['partyId']=='LIB' and d['calledWinner']['source']=='Election Terminal'
    assert d['winner'] is None and not d['declared']
    assert d['candidates']==original['candidates'] and d['voteEstimate']==original['voteEstimate']
