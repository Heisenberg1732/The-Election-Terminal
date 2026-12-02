"""Victoria uses native gain/loss arrows without counting pending seats as losses."""
from collections import Counter
import json
from pathlib import Path
from playwright.sync_api import expect

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_live_seat_changes_and_new_party_gains(browser, readonly_server):
    data = json.loads(Path('app/static/data/australia_vic_election_results.json').read_text(encoding='utf-8'))
    expected = Counter()
    for rid, district in data['districts'].items():
        winner = district.get('calledWinner') or district.get('winner')
        if winner:
            expected[winner['partyId']] += 1
            expected[data['previous']['districts'][rid]['winner']['partyId']] -= 1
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
        summary = page.locator('#australia-candidate-list')

        def row_for(party):
            return summary.locator('.candidate-row').filter(has_text=f'({party})')

        # Zero-seat parties still get an explicit neutral change, including
        # parties with substantial votes but no constituency calls yet.
        for row in summary.locator('.candidate-row').all():
            assert row.locator('.seat-change').count() == 1
        if not data.get('projectedSeats', {}).get('ONP'):
            expect(row_for('ONP').locator('.seat-change.flat')).to_have_text('±0 seats')
        for party, change in expected.items():
            arrow = row_for(party).locator('.seat-change')
            assert arrow.count() == 1
            assert str(abs(change)) in arrow.inner_text()
            assert arrow.evaluate('(el)=>el.classList.contains(' + json.dumps('up' if change > 0 else 'down' if change < 0 else 'flat') + ')')
        out = Path('output/audits/victoria_seat_changes_2026-11-28')
        out.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out / 'live_seat_changes.png'))

        # In-memory cases: all newly won seats are gains for a zero-seat party;
        # the two still pending seats are not deducted from the old holders.
        fixture = {
            'election': {'seats': 4, 'final': False},
            'parties': {'ALP': {}, 'LIB': {}, 'NEW': {'newParty': True}},
            'previous': {'seats': {'ALP': 2, 'LIB': 2}, 'districts': {
                'a': {'winner': {'partyId': 'ALP'}}, 'b': {'winner': {'partyId': 'LIB'}}}},
            'districts': {'a': {'calledWinner': {'partyId': 'NEW'}}, 'b': {'calledWinner': {'partyId': 'NEW'}}, 'c': {}, 'd': {}},
            'projectedSeats': {'NEW': 2},
        }
        assert page.evaluate('(res)=>Object.fromEntries(vicSeatChanges(res))', fixture) == {'ALP': -1, 'LIB': -1, 'NEW': 2}
        fixture['election']['final'] = True
        fixture['seats'] = {'NEW': 3, 'ALP': 1}
        assert page.evaluate('(res)=>Object.fromEntries(vicSeatChanges(res))', fixture) == {'ALP': -1, 'LIB': -2, 'NEW': 3}
        fixture['election']['final'] = False
        fixture['previous'] = {}
        fixture['parties']['NEW'] = {}
        assert page.evaluate('(res)=>Object.fromEntries(vicSeatChanges(res))', fixture) == {}

        # A new live batch adds a seat (the source snapshot may already have calls).
        rid = next(rid for rid, district in data['districts'].items()
                   if not district.get('calledWinner') and not district.get('winner')
                   and data['previous']['districts'][rid]['winner']['partyId'] == 'ALP'
                   and any(c['partyId'] == 'ONP' for c in district['candidates']))
        data['districts'][rid]['calledWinner'] = next(c for c in data['districts'][rid]['candidates'] if c['partyId'] == 'ONP')
        data['projectedSeats']['ONP'] = data['projectedSeats'].get('ONP', 0) + 1
        page.evaluate('refreshAustraliaLive("VIC")')
        gained = expected['ONP'] + 1
        expect(row_for('ONP').locator('.seat-change.up')).to_have_text(f'▲ +{gained} seat' + ('s' if gained != 1 else ''))
        # Native live-result number animations finish after refresh resolves.
        expect(row_for('ALP').locator('.seat-change.down')).to_have_text(f'▼ {abs(expected["ALP"] - 1)} seats')
        assert not errors
    finally:
        context.close()
