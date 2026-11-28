"""Pulls the Victorian Electoral Commission's 2026 results into
app/static/data/australia_vic_election_results.json while (and after) the count runs.

Discovery: the VEC publishes results under .../results/state-election-results/2026-...
(see vec_client.find_2026_results_url); until its results index links such a page
this does nothing and the file keeps showing the scheduled election with the 2022
baseline. Once it does, each district page (.../results-by-district/<slug>-district-results,
the same layout as the 2022 pages, which the parser was tested on) is read:

  * first preferences, and the later count if the page shows one (preference
    distribution or two-candidate-preferred), the page's status block (enrolment,
    formal and informal votes) and its "Elected member" line;
  * a district is *declared* only when the page names an elected member; until then
    its leader (top of the later count, else top first preference) colours the map as
    provisional and no seat is counted;
  * the election is FINAL only when all 88 districts are declared.

Nothing has seen a real 2026 page: the 2022 layout is the assumption, and a page
that does not parse is skipped (the previous good data stays) rather than guessed.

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
from ingestion import australia_parties as parties
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "australia_vic_election_results.json"
POLL_CLOSE = datetime(2026,11,28,18,tzinfo=ZoneInfo('Australia/Melbourne'))
HEALTH = Path(__file__).resolve().parent.parent / 'data/vic_results_health.json'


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
    results_url = vec.find_2026_results_url(vec.fetch(vec.RESULTS_INDEX))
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
    council=dict(data.get('council',{}))
    regions=dict(council.get('regions',{}))
    # Unlike the Assembly, Council seats are multi-member STV. Store the
    # published regional count/declarations without applying plurality calls.
    try:
        region_index = vec.fetch(vec.BASE+'/results/2026-results/region-election-page') if modern else index_html
        links=vec.region_links(region_index,results_url)
    except Exception:
        links={}
        logger.exception('VEC Council index unavailable; retaining last good regions')
    def read_region(item):
        rid,entry=item
        try:
            page=vec.parse_region_page_live(vec.fetch(entry['url']))
            if not any(c['votes'] for c in page['candidates']):return rid,None
            return rid,{'name':entry['name'],'sourceUrl':entry['url'],**page}
        except Exception:
            logger.exception('VEC Council region %s unavailable; retaining last good count',rid)
            return rid,None
    def read(entry):
        try:
            url = published_districts.get(entry['id']) or vec.district_url(results_url, entry["name"])
            page = vec.parse_district_page_live(vec.fetch(url))
            page['sourceUrl'] = url
            return entry, page
        except Exception:
            logger.exception("VEC district %s did not parse; keeping the previous value", entry["name"])
            return entry, None
    # Bounded concurrency avoids an 88-request serial sweep while leaving
    # party aggregation and publication on one thread.
    with ThreadPoolExecutor(max_workers=4) as pool:
        successes, failures = 0, 0
        for entry, page in pool.map(read, data['districtList']):
            if page is None: failures += 1
            else: successes += 1
            rec = district_record(page, party_info) if page else None
            if rec:
                rec['sourceUrl'] = page['sourceUrl']
                districts[entry['id']] = rec
        for rid,region in pool.map(read_region,links.items()):
            if region:regions[rid]=region
    health.update(successfulAssemblyPages=successes,failedAssemblyPages=failures,
                  availableDistricts=len(districts),availableCouncilRegions=len(regions),
                  status='counting' if districts or regions else 'waiting_for_results')
    if failures == len(data['districtList']): health['status'] = 'source_unavailable'
    atomic_write_json(HEALTH, health)
    if regions:
        council.update(regions=regions,regionCount=8,totalSeats=40,
            declaredSeats=sum(len(r['electedMembers']) for r in regions.values()),
            final=len(regions)==8 and all(r['declared'] for r in regions.values()))
    if not districts and not regions:
        return False
    declared = [d for d in districts.values() if d["declared"]]
    seats = Counter(d["winner"]["partyId"] for d in declared)
    first: Counter = Counter()
    for d in districts.values():
        for c in d["candidates"]:
            first[c["partyId"]] += c["votes"]
    total = sum(first.values())
    final = len(declared) == data["election"]["seats"]
    if districts == data['districts'] and party_info == data['parties'] and council == data.get('council',{}):
        return False
    data["election"].update({
        "status": "FINAL" if final else "COUNTING", "final": final, "resultsUrl": results_url,
        "source": results_url,
        "sourceUpdated": None,  # the public HTML parser has no v