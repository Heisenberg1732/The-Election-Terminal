"""Pulls the Victorian Electoral Commission's 2026 results into
app/static/data/australia_vic_election_results.json while (and after) the count runs.

The published 2026 district and Council links are discovered on the public VEC
site. First preferences and preferred votes remain distinct. Group totals in the
Council never become elected STV candidates. Explicit ABC SAFE calls populate
separate provisional projections; official winners still require VEC declarations.
The 2022 baseline stays separate. Last-good counts survive source failures.
The public indexes are checked each cycle; unchanged complete index generations
reuse district/region counts instead of downloading all 96 pages again.

Usage: python -m ingestion.build_vic_live_results
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from app.services import vec_client as vec
from app.services import abc_vic_client as abc
from app.services import vic_vote_estimate
from ingestion import australia_parties as parties
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "australia_vic_election_results.json"
POLL_CLOSE = datetime(2026,11,28,18,tzinfo=ZoneInfo('Australia/Melbourne'))
HEALTH = Path(__file__).resolve().parent.parent / 'data/vic_results_health.json'
PEOPLE = OUT.with_name('australia_vic_people.json')


def apply_portraits(data):
    """Reviewed, election-scoped identities; refreshes never overwrite cutouts."""
    if not PEOPLE.exists(): return
    people = json.loads(PEOPLE.read_text(encoding='utf-8'))
    for pid, person in people.get('partyLeaders', {}).items():
        if pid in data['parties']:
            data['parties'][pid].update(leader=person['name'], photo=person.get('photo'))
    by_name = people.get('candidates', {})
    for district in data['districts'].values():
        candidates = district['candidates'] + (district.get('finalCount') or {}).get('candidates', [])
        for c in candidates:
            photo = by_name.get(c['name'], {}).get('photo')
            if photo: c['photo'] = photo


def district_record(page: dict, party_info: dict) -> dict | None:
    cands = page["candidates"]
    if not cands or not any(c['votes'] for c in cands):
        return None
    for c in cands + page["final"]:
        pid, col = parties.vic_party(c["party"])
        c["partyId"] = pid
        party_info.setdefault(pid, {"name": c["party"], "color": col})
    cands.sort(key=lambda c: -c["votes"])
    later = sorted(page["final"], key=lambda c: -c["votes"])
    elected = page["elected"]
    winner = None
    if elected:
        pid, _ = parties.vic_party(elected["party"])
        winner = {"name": elected["name"], "partyId": pid, "party": elected["party"]}
    top = later[0] if later else cands[0]
    leader = {"name": top["name"], "partyId": top["partyId"], "party": top["party"]}
    for c in cands + later:
        c["elected"] = bool(winner and c["name"] == winner["name"])
    return {
        "formal": page["formal"] or sum(c["votes"] for c in cands), "informal": page["informal"], "enrolment": page["enrolment"],
        "candidates": cands, "finalCount": {"total": sum(c["votes"] for c in later), "candidates": later} if later else None,
        "winner": winner, "leader": leader, "declared": winner is not None,
        "decidedOn": ("preferences" if later else "first preferences") if winner else None,
    }


def refresh(now=None) -> bool:
    """One pass. Returns True when the file was rewritten."""
    data = json.loads(OUT.read_text(encoding="utf-8"))
    before = json.dumps(data, sort_keys=True)
    results_url = vec.find_2026_results_url(vec.fetch(vec.RESULTS_INDEX))
    if not results_url and data['election'].get('resultsUrl'):
        # Navigation/CDN variants can omit a link after publication. A previously
        # verified current-election URL remains usable, with identical URL checks.
        saved_url = data['election']['resultsUrl']
        results_url = vec.find_2026_results_url('<a href="'+saved_url+'">Results</a>')
    checked = now or datetime.now(timezone.utc)
    health = {'checkedAt': checked.isoformat(), 'pollClose': POLL_CLOSE.isoformat(),
              'resultsIndex': vec.RESULTS_INDEX, 'publishedResultsUrl': results_url,
              'expectedAssemblyDistricts': 88, 'expectedCouncilRegions': 8,
              'availableDistricts': len(data['districts']), 'status': 'waiting_for_poll_close'}
    if (now or datetime.now(timezone.utc)) < POLL_CLOSE:
        atomic_write_json(HEALTH, health)
        return False  # rehearsal/placeholder figures must never become real results
    if not results_url:
        logger.info("VEC has not published a 2026 results page yet")
        health['status'] = 'waiting_for_public_results'
        atomic_write_json(HEALTH, health)
        return False
    districts, party_info = dict(data["districts"]), dict(data["parties"])
    index_html = vec.fetch(results_url)
    published_districts = vec.district_links(index_html, results_url)
    modern = '/2026-results' in results_url
    if modern and set(published_districts) != {e['id'] for e in data['districtList']}:
        raise ValueError('Published VEC district roster does not match the 88 mapped districts')
    index_updated = vec.source_timestamp(index_html) if modern else None
    council=dict(data.get('council',{}))
    regions=dict(council.get('regions',{}))
    unchanged_assembly = bool(index_updated and index_updated == data['election'].get('indexSourceUpdated')
        and data['election'].get('assemblyIndexComplete') is True and len(districts)==88)
    unchanged_regions = False
    region_updated = None
    # Unlike the Assembly, Council seats are multi-member STV. Store the
    # published regional count/declarations without applying plurality calls.
    try:
        region_index = vec.fetch(vec.BASE+'/results/2026-results/region-election-page') if modern else index_html
        links=vec.region_links(region_index,results_url)
        region_updated = vec.source_timestamp(region_index) if modern else None
        unchanged_regions = bool(region_updated and region_updated == council.get('indexSourceUpdated')
            and council.get('indexComplete') is True and len(regions)==8)
    except Exception:
        links={}
        logger.exception('VEC Council index unavailable; retaining last good regions')
    def read_region(item):
        rid,entry=item
        try:
            try:
                html=vec.fetch(entry['url'])
            except Exception:
                html=vec.fetch(entry['url'])
            page=vec.parse_region_page_live(html)
            if not any(c['votes'] for c in page['candidates']):return rid,None
            return rid,{'name':entry['name'],'sourceUrl':entry['url'],**page}
        except Exception as exc:
            logger.warning('VEC Council region %s unavailable (%s); retaining last good count',rid,type(exc).__name__)
            return rid,None
    def read(entry):
        try:
            url = published_districts.get(entry['id']) or vec.district_url(results_url, entry["name"])
            try:
                html = vec.fetch(url)
            except Exception:
                html = vec.fetch(url)  # one bounded retry for a transient public-site failure
            if modern: vec.verify_district_identity(html, entry['name'])
            page = vec.parse_district_page_live(html)
            page['sourceUrl'] = url
            page['sourceUpdated'] = vec.source_timestamp(html) if modern else None
            if page['sourceUpdated'] and datetime.fromisoformat(page['sourceUpdated']) < POLL_CLOSE:
                raise ValueError('VEC result timestamp predates poll close')
            return entry, page
        except Exception as exc:
            logger.warning("VEC district %s unavailable (%s); keeping the previous value", entry["name"], type(exc).__name__)
            return entry, None
    # Bounded concurrency avoids an 88-request serial sweep while leaving
    # party aggregation and publication on one thread.
    with ThreadPoolExecutor(max_workers=4) as pool:
        successes, failures, region_successes = 0, 0, 0
        for entry, page in pool.map(read, [] if unchanged_assembly else data['districtList']):
            if page is None: failures += 1
            else: successes += 1
            rec = district_record(page, party_info) if page else None
            if rec:
                rec['sourceUrl'] = page['sourceUrl']
                rec['sourceUpdated'] = page.get('sourceUpdated')
                old_stamp = districts.get(entry['id'], {}).get('sourceUpdated')
                if old_stamp and rec['sourceUpdated'] and datetime.fromisoformat(old_stamp) > datetime.fromisoformat(rec['sourceUpdated']):
                    continue
                if districts.get(entry['id'], {}).get('projection'):
                    rec['projection'] = districts[entry['id']]['projection']
                districts[entry['id']] = rec
        for rid,region in pool.map(read_region, [] if unchanged_regions else links.items()):
            if region:
                regions[rid]=region
                region_successes += 1
    health.update(successfulAssemblyPages=successes,failedAssemblyPages=failures,
                  successfulCouncilPages=region_successes,failedCouncilPages=0 if unchanged_regions else len(links)-region_successes,
                  unchangedAssemblyIndex=unchanged_assembly,unchangedCouncilIndex=unchanged_regions,
                  availableDistricts=len(districts),availableCouncilRegions=len(regions),
                  status='counting' if districts or regions else 'waiting_for_results')
    if failures == len(data['districtList']): health['status'] = 'source_unavailable'
    atomic_write_json(HEALTH, health)
    if regions:
        council.update(regions=regions,regionCount=8,totalSeats=40,
            indexSourceUpdated=region_updated,
            indexComplete=unchanged_regions or region_successes==8,
            declaredSeats=sum(len(r['electedMembers']) for r in regions.values()),
            final=len(regions)==8 and all(r['declared'] for r in regions.values()))
    if not districts and not regions:
        return False
    # A broadcaster's explicit projection is not an official VEC declaration.
    # Missing/unmatched candidate data cannot acquire a projected seat.
    try:
        calls = abc.fetch_calls({e['id'] for e in data['districtList']}, POLL_CLOSE)
        for rid, district in districts.items():
            district.pop('projection', None)
            call = calls.get(rid)
            if call and call['partyId'] in {c['partyId'] for c in district['candidates']}:
                district['projection'] = call
    except Exception:
        logger.warning('ABC projections unavailable; keeping previous projections and VEC votes')
    declared = [d for d in districts.values() if d["declared"]]
    seats = Counter(d["winner"]["partyId"] for d in declared)
    first: Counter = Counter()
    for d in districts.values():
        for c in d["candidates"]:
            first[c["partyId"]] += c["votes"]
    total = sum(first.values())
    final = len(declared) == data["election"]["seats"]
    data["election"].update({
        "status": "FINAL" if final else "COUNTING", "final": final, "resultsUrl": results_url,
        "source": results_url,
        "indexSourceUpdated": index_updated,
        "assemblyIndexComplete": unchanged_assembly or successes == 88,
        "indexComplete": (unchanged_assembly or successes == 88) and (unchanged_regions or region_successes == 8),
        "sourceUpdated": max((d['sourceUpdated'] for d in districts.values() if d.get('sourceUpdated')), default=None),
        "lastRetrieved": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "declaredSeats": len(declared),
    })
    data.update({
        "parties": party_info, "districts": districts, "seats": dict(seats.most_common()),
        "firstPrefs": [{"partyId": p, "votes": v, "pct": round(v / total * 100, 2)} for p, v in first.most_common()], "formal": total,
        "projectedSeats": dict(Counter((d.get('winner') or d.get('projection'))['partyId']
            for d in districts.values() if d.get('winner') or d.get('projection'))),
    })
    if council:data['council']=council
    apply_portraits(data)
    vic_vote_estimate.apply(data)
    comparable = json.loads(before)
    if {**data, 'election': {**data['election'], 'lastRetrieved': comparable['election'].get('lastRetrieved')}} == comparable:
        return False
    atomic_write_json(OUT, data)
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("rewritten" if refresh() else "nothing to do")
