"""Merge current official returns with existing NZ presentation and polling.

The results artifact has a separate owner from the polling builder. Native
national party votes are never added to electorate or voting-place totals.
"""
from __future__ import annotations
import re
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import unicodedata

from app.services.nz_results_updater import DATA, LIVE, read_json
from app.services.call_characterization import characterize, as_json, leader_decided
from app.services.vote_projection import ProjectionUnit, project
from app.services.nz_vote_estimate import estimate


def name_key(name):
    return ''.join(c for c in unicodedata.normalize('NFKD',name or '').casefold() if c.isalnum())


# Special votes (cast outside the electorate, overseas, or on the day after enrolment) are counted after election night and were about a fifth of the 2023 vote: no election-night count includes
# them. An electorate is therefore called only when the leader's lead is both beyond the ordinary vote still to come (the app's usual arithmetic) AND at least this share of the votes counted --
# a conservative default of this app, not fitted to past New Zealand counts, which no plausible split of the special votes could erase.
SPECIAL_VOTE_MARGIN = 0.10


def electorate_call(candidates, total, fraction):
    """(called, winner) for one single-member electorate from its candidates' counted votes and the share of its voting places counted (0..1, or None). Plurality decides a seat, so the
    leader wins when the count cannot be overturned (leader_decided) and the lead is wide enough to survive the uncounted special votes (SPECIAL_VOTE_MARGIN); otherwise nothing is called."""
    votes = [c['votes'] for c in candidates if c.get('votes') is not None]
    if not total or len(votes) < 2 or votes[0] <= votes[1]:
        return False, None
    if (votes[0] - votes[1]) / total < SPECIAL_VOTE_MARGIN or not leader_decided(votes, fraction):
        return False, None
    leader = candidates[0]
    return True, dict(name=leader['name'], party=leader['party'], sourceId=leader.get('sourceId'))


def clean_leader(text):
    """Co-leaders arrive from the source wikitext as "A<br>& B": shown as "A / B", never with the markup."""
    if not text:
        return text
    return re.sub(r"\s*(?:<br\s*/?>)\s*(?:&amp;|&)?\s*", " / ", text).strip()


def merge(base, live, *, now=None):
    result=deepcopy(base)
    now=now or datetime.now(timezone.utc)
    result.update(available=False,isFinal=False,isLive=False)
    if not live or not live.get('metadata'):
        result['feedStatus']='Waiting for the official results feed'
        return result
    meta=live['metadata'];national=live.get('national',{})
    stamp=live.get('lastSuccess')
    stale_after=900 if national.get('reportingPct')==100 else 180
    available=bool(national.get('available'))
    final=available and bool(national.get('isFinal'))              # the official result, special votes included: it does not go stale
    stale=not final and (not stamp or (now-datetime.fromisoformat(stamp)).total_seconds()>stale_after)
    result.update(available=available,isLive=available and not stale and not final,isFinal=final,source=live['source'],
        sourceUpdated=national.get('sourceUpdated'),lastRetrieved=stamp,stale=stale,
        coverage=live.get('coverage',{}),sourceErrors=live.get('errors',{}),revision=live.get('revision'),
        feedStatus='Official results' if final else 'Preliminary results' if available else 'Awaiting first official results',
        reportingPct=national.get('reportingPct'),reportingBasis='voting_places',
        totalVotes=national.get('totalVotes') if available else None,
        hasLocalResults=any(e.get('available') for e in live.get('electorates',{}).values()),
        specialVotesComplete=final,seatsProvisional=not final)
    reference=read_json(DATA/'nz_vote_estimate_reference.json',{})
    result['voteEstimate']=estimate(national.get('totalVotes'),live.get('statistics'),reference,national=national,is_final=final)
    old_parties={}
    for p in result['partyVote']['parties']:      # a party listed twice by the polling-table builder: keep the row that carries its colour, never let a bare duplicate replace it
        if p['name'] not in old_parties or (p.get('color') and not old_parties[p['name']].get('color')):
            old_parties[p['name']]=p
    party_rows=[]
    for pid,p in meta['parties'].items():
        if not p['registered']:continue
        row=deepcopy(old_parties.get(p['name'],{}))
        row.update(name=p['name'],sourceId=pid,officialName=p['officialName'])
        row['abbrev']=row.get('abbrev') or p['abbrev'];row.setdefault('color',None)
        row['leader']=clean_leader(row.get('leader'))
        votes=national.get('parties',{}).get(pid,{})
        row['votes']=votes.get('votes') if available else None
        row['votePct']=100*row['votes']/national['totalVotes'] if row['votes'] is not None and national.get('totalVotes') else None
        allocated=national.get('allocationAvailable',False)
        row.update(seats=votes.get('seats') if allocated else None,
            listSeats=votes.get('listSeats') if allocated else None,
            electorateSeats=votes.get('electorateSeats') if allocated else None)
        # The official list ranks supply missing lists; retained presentation
        # metadata and portraits continue to come from the established builder.
        if not row.get('partyList'):
            roster=[c for c in meta['candidates'].values() if c['partyId']==pid and c['listRank']]
            row['partyList']=[dict(rank=c['listRank'],name=c['name'],contesting=meta['electorates'].get(c['electorate'],{}).get('name'))
                for c in sorted(roster,key=lambda c:c['listRank'])] or None
        party_rows.append(row)
    result['partyVote']['parties']=party_rows
    if national.get('allocationAvailable'):
        result['totalSeats']=sum(p['seats'] for p in party_rows)
        result['majoritySeats']=result['totalSeats']//2+1
        result['listSeats']=sum(p['listSeats'] for p in party_rows)
    existing={e['name']:e for e in result['electorates']}
    rows=[];units=[]
    for eid,official in meta['electorates'].items():
        e=deepcopy(existing[official['name']])
        local=live.get('electorates',{}).get(eid,{})
        old_names={name_key(c['name']):c for c in e['candidates']}
        candidates=[]
        total=sum(local.get('candidateVotes',{}).values())
        for cid,c in meta['candidates'].items():
            if c['electorate']!=eid:continue
            row=deepcopy(old_names.get(name_key(c['name']),{}))
            row.update(name=row.get('name',c['name']),sourceId=cid,party=c['party'],listRank=c['listRank'])
            row['votes']=local.get('candidateVotes',{}).get(cid) if total else None
            row['votePct']=100*row['votes']/total if row['votes'] is not None and total else None
            candidates.append(row)
        candidates.sort(key=lambda c:-(c['votes'] or 0))
        done=total>0 and bool(local.get('isFinal'))
        e.update(sourceId=eid,candidates=candidates,available=total>0,totalVotes=total or None,
            reportingPct=local.get('reportingPct'),reportingBasis='voting_places',isFinal=done,
            sourceUpdated=local.get('sourceUpdated'),stale=not done and (eid in live.get('errors',{}) or stale))
        leads=bool(total and len(candidates)>1 and candidates[0]['votes']>candidates[1]['votes'])
        e['leadingParty']=candidates[0]['party'] if leads else None
        pct=local.get('reportingPct')
        fraction=pct/100 if pct is not None else None
        if done:                    # the official count decides the seat, however close (a judicial recount would arrive as a new official count)
            e['called']=leads
            e['winner']=dict(name=candidates[0]['name'],party=candidates[0]['party'],sourceId=candidates[0].get('sourceId')) if leads else None
        else:
            e['called'],e['winner']=electorate_call(candidates,total,fraction)
        e['callCharacterization']=as_json(characterize(live=total>0 and not done and not e['stale'],called=e['called'],
            counted_votes=total,fraction_counted=fraction,contenders=len(candidates)))
        rows.append(e)
        if local.get('placesTotal') and local.get('placesCounted') is not None:
            units.append(ProjectionUnit(eid,e['electorateType'],local.get('partyVotes',{}),local['placesCounted'],local['placesTotal']))
    result['electorates']=rows
    # The general election is classified from the count so far: counting is unfinished until the special votes are in (the Commission's preliminary count is not the result), so the contest is
    # labelled even when the election-night feed has gone quiet -- "too early" while little of the expected vote is counted, else "too close" (no party can be called a governing majority, and
    # the special votes are not bounded). The share counted is the national estimate's (see nz_vote_estimate); with none, the label waits.
    estimate_pct=result['voteEstimate'].get('countedPct') if result['voteEstimate'].get('available') else None
    result['callCharacterization']=as_json(characterize(live=available and not result['specialVotesComplete'],called=False,counted_votes=national.get('totalVotes'),
        fraction_counted=estimate_pct/100 if estimate_pct is not None else None,batches=live.get('batches'),contenders=len(party_rows)))
    # Preserve the shared model interface, but do NOT convert a plurality of
    # party votes into an MMP government call or ignore unknown special votes.
    model=project(units,{pid:p['votes'] for pid,p in national.get('parties',{}).items()}) if available and units and not final else None
    result['projection']=dict(ordinaryVoteModel=model.to_json(),eligibleForCall=False,
        reason='Party-vote plurality is not a governing majority; uncounted special votes are not bounded.',
        uncertainty='Conservative default model errors, not fitted to NZ election replays.') if model else None
    # Include current poll metadata in the revision, so a new poll isn't hidden
    # by an otherwise unchanged official vote snapshot.
    result['revision']=hashlib.sha256(json.dumps([live.get('revision'),stale,result['partyVote']['polls'],result['voteEstimate']],sort_keys=True).encode()).hexdigest()[:20]
    return result


def current_results():
    from app.services.data_generations import default_store
    resolved=default_store().resolve('nz_election_results.json')
    base=read_json(resolved[0] if resolved else DATA/'nz_election_results.json')
    if base is None:raise ValueError('NZ presentation data is unavailable')
    return merge(base,read_json(LIVE))
