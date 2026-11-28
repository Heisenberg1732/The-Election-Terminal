"""One-time, resumable official previous-election roll lookup for vote estimates.

Only the matching district's historical formal total can authenticate its roll.
Does not modify live vote totals and is never run inside the results polling loop.
"""
from __future__ import annotations

import json
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.services import vec_client as vec
from app.services.vic_vote_estimate import BASELINE
from ingestion.build_vic_live_results import OUT
from ingestion.atomic_write import atomic_write_json


def build():
    data=json.loads(OUT.read_text(encoding='utf-8'))
    cache=json.loads(BASELINE.read_text(encoding='utf-8')) if BASELINE.exists() else {'districts':{}}
    def read(item):
        rid, previous=item
        saved=cache['districts'].get(rid)
        if saved and saved['formal']==previous['formal']: return rid,saved
        url=previous['source'];p=urlsplit(url)
        if p.scheme!='https' or p.hostname not in vec.HOSTS or not p.path.startswith('/results/state-election-results/'):
            raise ValueError('Historical source is not a VEC result URL')
        try:
            page=vec.fetch(url)
            if rid=='narracan' and url==vec.NARRACAN_SUPPLEMENTARY:
                heading=BeautifulSoup(page,'html.parser').find('h1')
                if not heading or heading.get_text(' ',strip=True)!='Narracan District supplementary election results':
                    raise ValueError('Historical supplementary election identity mismatch')
            else:
                vec.verify_district_identity(page,previous['name'])
            status=vec.parse_district_status(page)
            if status['formal']!=previous['formal'] or not status['enrolment']:
                raise ValueError('Historical formal total or roll does not match')
            return rid,{'formal':status['formal'],'enrolment':status['enrolment'],
                'source':url,'retrieved':datetime.now(timezone.utc).isoformat()}
        except Exception as exc:
            print(rid,type(exc).__name__,flush=True)
            return rid,None
    with ThreadPoolExecutor(max_workers=2) as pool:
        for rid,row in pool.map(read,data['previous']['districts'].items()):
            if row: cache['districts'][rid]=row
    atomic_write_json(BASELINE,cache)
    print('Verified historical district rolls:',len(cache['districts']),flush=True)


if __name__=='__main__': build()
