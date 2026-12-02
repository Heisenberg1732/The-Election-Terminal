"""Constituency votes reorder live; the legislature is ranked by seats."""
import copy
import json
from pathlib import Path

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_vote_order_survives_source_order_and_live_lead_changes(browser, readonly_server):
    data = json.loads(Path('app/static/data/australia_vic_election_results.json').read_text(encoding='utf-8'))
    district = data['districts']['euroa']
    # Browser-only fixture: source arrays and seat projections deliberately
    # disagree with vote order. No production counts or projections are written.
    district['candidates'].reverse()
    district['finalCount']['candidates'].reverse()
    ranked_parties = sorted(data['firstPrefs'], key=lambda p: (p['pct'], p['votes']), reverse=True)
    data['projectedSeats'] = {p['partyId']: 0 for p in ranked_parties}
    data['projectedSeats'][ranked_parties[-1]['partyId']] = 50
    source_candidates = copy.deepcopy(district['candidates'])
    source_preferred = copy.deepcopy(district['finalCount']['candidates'])
    context = browser.new_context(viewport={'width': 1440, 'height': 1000})
    try:
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/static/data/australia_vic_election_results.json*', lambda route: route.fulfill(json=data))
        page.goto(readonly_server + '/', wait_until='domcontentloaded')
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100', timeout=60000)
        page.evaluate('enterAustraliaFromWorld()')
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        page.evaluate('enterAustraliaElection("VIC")')
        page.wait_for_function('australiaCode==="VIC" && australiaCurrent().geojson')
        page.evaluate('showAustraliaDistrictDetail("euroa")')

        def assert_display_order():
            for stage, candidates in [('preferred', district['finalCount']['candidates']), ('first', district['candidates'])]:
                expected = sorted(candidates, key=lambda c: (c['pct'], c['votes']), reverse=True)
                labels = page.locator(f'#australia-region-detail [data-preference-stage="{stage}"] .candidate-row > span:first-child').all_text_contents()
                assert len(labels) == len(expected)
                assert all(candidate['name'] in label for candidate, label in zip(expected, labels))
            parties = sorted(data['firstPrefs'], key=lambda p: (data['projectedSeats'].get(p['partyId'], 0), p['votes']), reverse=True)
            labels = page.locator('#australia-candidate-list .candidate-row > span:first-child').all_text_contents()
            # Parties without votes may remain at the bottom when seats are known.
            assert all(f"({party['partyId']})" in label for party, label in zip(parties, labels))
            html = page.evaluate('australiaDistrictTooltip({id:"euroa",name:"Euroa"})')
            preferred = sorted(district['finalCount']['candidates'], key=lambda c: (c['pct'], c['votes']), reverse=True)
            assert html.index(preferred[0]['name']) < html.index(preferred[1]['name'])

        assert_display_order()
        assert page.evaluate('australiaCurrent().results.districts.euroa.candidates') == source_candidates
        assert page.evaluate('australiaCurrent().results.districts.euroa.finalCount.candidates') == source_preferred
        # Incoming counts change the leaders in all three lists. Exercise the
        # real refresh path, including the already-open constituency card.
        for candidates in [data['firstPrefs'], district['candidates'], district['finalCount']['candidates']]:
            first, second = sorted(candidates, key=lambda c: (c['pct'], c['votes']), reverse=True)[:2]
            for key in ['votes', 'pct']:
                first[key], second[key] = second[key], first[key]
        page.evaluate('refreshAustraliaLive("VIC")')
        assert_display_order()
        assert not errors
    finally:
        context.close()
