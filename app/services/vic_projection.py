"""Independent Victorian Assembly projection from official preference counts.

No network calls or news projections. The count's current two-candidate split
is extrapolated over the historical-turnout estimate, with deliberately wide
late-vote and turnout uncertainty. These default errors are not calibrated.
An indicative pair excluding a stronger first-preference contender cannot
support a call. Constituency calls use the shared 99.5% threshold; statewide
seat bounds never allocate an undecided seat to its current leader.
"""
from __future__ import annotations

import math
from collections import Counter

from app.services import vic_calls
from app.services.vote_projection import CALL_PROBABILITY

MODEL = 'vic-preferences-v1'
COALITION = frozenset({'LIB','NAT'})


def district_projection(d):
    pair=(d.get('finalCount') or {}).get('candidates', [])
    estimate=d.get('voteEstimate') or {}
    pending={'state':'UNCALLED','model':MODEL,'reason':'Preferred results unavailable'}
    if len(pair)!=2 or not all(isinstance(c.get('votes'),int) and not isinstance(c['votes'],bool) and c['votes']>=0 for c in pair): return pending
    pair=sorted(pair,key=lambda c:-c['votes'])
    total=sum(c['votes'] for c in pair)
    if total<=0: return pending
    roster={(vic_calls.name_key(c['name']),c['partyId']):c for c in d.get('candidates',[])}
    keys={(vic_calls.name_key(c['name']),c['partyId']) for c in pair}
    if len(keys)!=2 or not keys.issubset(roster): return {**pending,'reason':'Preferred roster mismatch'}
    weakest=min(roster[k]['votes'] for k in keys)
    if any(c['votes']>=weakest for k,c in roster.items() if k not in keys):
        return {**pending,'reason':'Indicative pair may exclude a final contender'}
    if not estimate.get('available') or estimate.get('baselineExceeded'):
        return {**pending,'reason':'Expected turnout is unavailable or exceeded'}
    expected=estimate.get('expectedTotalVotes',0)
    if not isinstance(expected,int) or expected<=0: return pending
    if expected<=total: return {**pending,'reason':'Expected turnout is exhausted'}
    remaining=expected-total  # Includes counted first preferences not yet processed into 2CP.
    fraction=total/expected
    diff=(pair[0]['votes']-pair[1]['votes'])/total
    mean=expected*diff
    share_sd=max(.08,.15*(1-fraction))
    sd=math.sqrt((2*remaining*share_sd)**2 + (remaining*.20*diff)**2 + (.005*expected)**2)
    probability=.5*math.erfc(-mean/(sd*math.sqrt(2)))
    projected=fraction>=.5 and probability>=CALL_PROBABILITY
    return {'state':'PROJECTED' if projected else 'UNCALLED','model':MODEL,
        'candidateName':pair[0]['name'],'name':pair[0]['name'],'partyId':pair[0]['partyId'],
        'party':pair[0]['party'],'winProbability':probability,'preferredVotes':total,
        'remainingPreferenceVotes':remaining,'fractionCounted':fraction,
        'marginMean':mean,'marginSd':sd,'source':'Election Terminal',
        'confidenceThreshold':CALL_PROBABILITY,
        'uncertaintyBasis':'Uncalibrated conservative defaults: 8pp late-share floor, 20% remaining-turnout error, 0.5% count correction',
        'sourceUrl':d.get('sourceUrl'),'sourceUpdated':d.get('sourceUpdated'),
        'reason':'Conservative preferred-vote projection' if projected else 'Insufficient confidence'}


def national_projection(districts, total_seats):
    counts=Counter()
    errors={}
    for rid,d in districts.items():
        winner=d.get('calledWinner')
        if not winner: continue
        counts[winner['partyId']]+=1
        errors[rid]=0 if d.get('winner') else 1-(d.get('modelProjection') or {}).get('winProbability',0)
    undecided=max(0,total_seats-sum(counts.values()))
    parties={c['partyId'] for d in districts.values() for c in d.get('candidates',[])} | set(counts)
    pending_rosters=[{c['partyId'] for c in d.get('candidates',[])} for d in districts.values() if not d.get('calledWinner')]
    missing=max(0,total_seats-len(districts))
    if missing or any(not r for r in pending_rosters): parties.add('UNRESOLVED')
    bounds={p:{'min':counts[p],'max':counts[p]+missing+sum(p in r or not r for r in pending_rosters)} for p in sorted(parties)}
    largest=None
    # All constituency-call errors are union-bounded; no independence assumption.
    if sum(errors.values())<=1-CALL_PROBABILITY:
        largest=next((p for p in parties if p!='IND' and counts[p]>0 and all(counts[p]>bounds[q]['max'] for q in parties if q!=p)),None)
    blocs=Counter()
    for p,n in counts.items(): blocs['COALITION' if p in COALITION else p]+=n
    bloc_ids={'COALITION' if p in COALITION else p for p in parties}
    majority=total_seats//2+1
    government=None
    for bloc in bloc_ids:
        if bloc=='IND': continue  # Independent MPs are not a governing party/bloc.
        members=COALITION if bloc=='COALITION' else {bloc}
        low=blocs[bloc];high=low+missing+sum(bool(r & members) or not r for r in pending_rosters)
        call_errors=sum(error for rid,error in errors.items()
            if ('COALITION' if districts[rid]['calledWinner']['partyId'] in COALITION else districts[rid]['calledWinner']['partyId'])==bloc)
        # Markov bound on losing enough currently projected seats to miss a
        # majority; valid even when late-vote errors are correlated across seats.
        if low>=majority and call_errors/(low-majority+1)<=1-CALL_PROBABILITY:
            government={'bloc':bloc,'type':'majority','minSeats':low,'maxSeats':high}
        elif largest and high<majority and low>0 and all(low>blocs[b]+undecided for b in bloc_ids if b!=bloc):
            government={'bloc':bloc,'type':'minority','minSeats':low,'maxSeats':high}
    return {'state':'PROJECTED' if government or largest else 'TOO_EARLY',
        'model':MODEL,'largestParty':largest,'government':government,'seatBounds':bounds,
        'calledSeats':sum(counts.values()),'undecidedSeats':undecided,'totalSeats':total_seats,
        'method':'Conservative preferred-vote model and unresolved-seat bounds',
        'uncertainty':'Uncalibrated conservative late-vote and turnout error defaults; no news calls used'}


def apply(data):
    calls={}
    for rid,d in data.get('districts',{}).items():
        model=district_projection(d)
        d['modelProjection']=model
        if model['state']=='PROJECTED': calls[rid]=model
    vic_calls.apply(data,calls)  # Removes prior news-source calls; VEC declarations retain precedence.
    data['projectedSeats']=dict(Counter(d['calledWinner']['partyId'] for d in data['districts'].values() if d.get('calledWinner')))
    data['nationalProjection']=national_projection(data['districts'],data['election']['seats'])
