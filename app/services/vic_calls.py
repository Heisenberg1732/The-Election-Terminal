"""Match projection records to real candidates and assess each constituency.

The updater supplies its independent model's calls, separate from official VEC
winners. Unknown or ambiguous candidate identities remain uncalled. The matcher
also accepts older stored records for compatibility with historical replay tools.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone

from app.services.call_characterization import characterize, as_json, results_are_live


def name_key(value):
    text=unicodedata.normalize('NFKD', value or '').casefold()
    return re.sub(r'[^a-z0-9]', '', text)


def matched_projection(district, call):
    candidates=[c for c in district.get('candidates', []) if c['partyId']==call.get('partyId')]
    if call.get('candidateName'):
        candidates=[c for c in candidates if name_key(c['name'])==name_key(call['candidateName'])]
    # A single named nominee for the projected party is unambiguous even in
    # older stored projections which predate ABC's candidate-name field.
    if len(candidates)!=1: return None
    candidate=candidates[0]
    return {**call, 'name':candidate['name'], 'candidateName':candidate['name'],
            'party':candidate['party'], 'partyId':candidate['partyId']}


def apply(data, calls=None):
    """None calls = source outage: validate and retain prior matched projections."""
    for rid,district in data.get('districts', {}).items():
        existing=district.get('projection')
        incoming=calls.get(rid) if calls is not None else existing
        projection=matched_projection(district,incoming) if incoming else None
        if projection: district['projection']=projection
        else: district.pop('projection',None)
        winner=district.get('winner') or projection
        district['called']=bool(winner)
        district['calledWinner']=winner
        estimate=district.get('voteEstimate') or {}
        fraction=estimate.get('pctCounted',0)/100 if estimate.get('available') else None
        stamp=district.get('sourceUpdated') or data.get('election',{}).get('lastRetrieved')
        try: stamp=datetime.fromisoformat(stamp) if stamp else None
        except ValueError: stamp=None
        district['callCharacterization']=as_json(characterize(
            live=results_are_live(stamp,now=datetime.now(timezone.utc)),called=bool(winner),
            is_final=district.get('countComplete') is True,counted_votes=district.get('formal'),
            fraction_counted=fraction,batches=None,contenders=len(district.get('candidates',[]))))
