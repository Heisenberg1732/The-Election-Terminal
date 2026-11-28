"""Election-night display in a real browser (ELECTION_NIGHT_DISPLAY_AUDIT.md): seat bars keep their nodes and move to the new accepted seats, ticking whole seats and finishing exactly; a baseline or
reduced motion draws final values at once; a ticking total is serialized at its accepted value; map fills follow the light/solid rule; live updates are coalesced and matched to the view. Synthetic
results are fed to the renderers inside the test page only."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")

BAR = """() => {
  const host = document.createElement('div');
  host.id = 'edn-test'; host.style.cssText = 'position:fixed;left:0;top:0;width:900px;z-index:99999;background:#fff';
  host.innerHTML = '<div class="senate-balance-track-row"><div id="edn-d" class="senate-balance-total"></div><div class="senate-balance-track"><div id="edn-segs" class="senate-balance-segments"></div></div><div id="edn-r" class="senate-balance-total"></div></div>';
  document.body.appendChild(host);
  window.__bal = { totalSeats: 100, seatsUp: 35, majoritySeats: 51, republican: { before: 53, up: 22, notUp: 31 }, democratic: { before: 47, up: 13, notUp: 34 } };
  window.__els = { segmentsEl: document.getElementById('edn-segs'), totalDemEl: document.getElementById('edn-d'), totalRepEl: document.getElementById('edn-r') };
  window.__draw = (d, r, o, baseline) => ElectionNightDisplay.drawChamberBar(window.__els, ElectionNightDisplay.segmentsFor(window.__bal, { calledDem: d, calledRep: r, calledOther: o }, PARTY_COLORS), window.__bal, PARTY_COLORS, baseline);
  window.__state = () => ({
    nums: [...document.querySelectorAll('#edn-segs .senate-balance-segment')].map(n => Number(n.firstElementChild.textContent)),
    widths: [...document.querySelectorAll('#edn-segs .senate-balance-segment')].map(n => n.getBoundingClientRect().width),
    dem: Number(document.querySelector('#edn-d .senate-balance-count').textContent),
    rep: Number(document.querySelector('#edn-r .senate-balance-count').textContent),
  });
}"""


def open_page(p, server, reduced=False):
    browser = p.chromium.launch(executable_path=CHROME)
    context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce" if reduced else "no-preference")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server + "/", timeout=120000)
    page.wait_for_selector("#race-summary", state="attached")
    page.wait_for_timeout(1500)
    page.evaluate(BAR)
    return browser, page, errors


def test_a_call_grows_the_winners_segment_in_place_and_ticks_whole_seats_to_the_exact_total(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("() => window.__draw(0, 0, 0, true)")
        base = page.evaluate("() => window.__state()")
        assert base["nums"] == [34, 35, 0, 31] and base["dem"] == 34 and base["rep"] == 31       # a baseline shows the sourced seats at once
        page.evaluate("() => { window.__segs = [...document.querySelectorAll('#edn-segs .senate-balance-segment')]; }")
        page.evaluate("() => window.__draw(3, 1, 0, false)")
        page.wait_for_timeout(180)
        mid = page.evaluate("() => window.__state()")
        assert page.evaluate("() => window.__segs.every((n, i) => n === document.querySelectorAll('#edn-segs .senate-balance-segment')[i])")   # the same nodes
        page.wait_for_timeout(900)
        end = page.evaluate("() => window.__state()")
        assert base["widths"][0] < mid["widths"][0] < end["widths"][0]                           # growing through the transition: neither still at the start nor already finished
        assert end["nums"] == [37, 31, 0, 32] and end["dem"] == 37 and end["rep"] == 32       # exact accepted seats; unresolved shrank by the same four
        assert sum(end["nums"]) == 100
        assert errors == []
        browser.close()


def test_a_retraction_counts_down_and_an_independent_win_gets_its_own_segment(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("() => window.__draw(2, 0, 0, true)")
        page.evaluate("() => window.__draw(1, 0, 1, false)")
        page.wait_for_timeout(1000)
        state = page.evaluate("() => window.__state()")
        assert state["nums"] == [35, 33, 1, 31] and state["dem"] == 35
        assert errors == []
        browser.close()


def test_reduced_motion_shows_final_values_immediately(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server, reduced=True)
        page.evaluate("() => window.__draw(0, 0, 0, true)")
        page.evaluate("() => window.__draw(5, 2, 0, false)")
        state = page.evaluate("() => window.__state()")                                       # no wait: nothing is mid-flight
        assert state["nums"] == [39, 28, 0, 33]
        assert errors == []
        browser.close()


def test_a_total_still_ticking_is_serialized_at_its_accepted_value(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("() => window.__draw(0, 0, 0, true)")
        page.evaluate("() => window.__draw(4, 0, 0, false)")
        page.wait_for_timeout(120)
        sent = page.evaluate("() => { const c = document.getElementById('edn-test').cloneNode(true); ElectionNightDisplay.canonicalize(c); return [...c.querySelectorAll('[data-edn-count]')].map(e => e.textContent); }")
        assert sent == ["38", "38", "31", "0", "31", "31"]                                     # the D total and segment read the accepted 38 (unresolved 31, R 31), never a half-counted figure
        browser.close()


def test_map_fills_follow_the_light_versus_solid_rule_and_a_key_race_keeps_an_outline(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        out = page.evaluate("""() => {
          currentNationalOfficeType = 'SENATE';
          const f = (res, key) => ({ properties: { status: 'LIVE', is_key_race: !!key, election_result: res } });
          const live = f({ election_type: 'GENERAL', phase: 'live', leading_party: 'DEM', tied: false });
          const called = f({ election_type: 'GENERAL', phase: 'called', leading_party: 'REP', called_party: 'DEM' });
          const keyCalled = f({ election_type: 'GENERAL', phase: 'called', called_party: 'REP' }, true);
          const tie = f({ election_type: 'GENERAL', phase: 'live', tied: true });
          return { live: statusColor(live), called: statusColor(called), keyCalled: statusColor(keyCalled), tie: statusColor(tie), liveLabel: nationalStatusLabel(live),
                   calledLabel: nationalStatusLabel(called), outline: electionNightKeyOutline({ properties: keyCalled.properties }) };
        }""")
        assert out["called"] == "#2166ac" and out["live"] != out["called"] and out["live"].startswith("#")
        assert out["keyCalled"] == "#b2182b"                                                   # the key-race gold no longer masks a real result
        assert out["tie"] == "#06d6a0"                                                         # a tie is not given a party colour: the existing treatment
        assert "not yet called" in out["liveLabel"] and "Democratic" in out["calledLabel"] and out["outline"] is True
        assert errors == []
        browser.close()


def test_live_updates_are_coalesced_matched_to_the_view_and_a_failed_refresh_keeps_the_screen(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("""() => {
          window.__calls = [];
          const real = window.fetch.bind(window);
          window.fetch = (url, init) => {
            const u = String(url);
            if (u.includes('/api/states/statuses.json') || u.includes('/api/us/chamber-call-counts/')) { window.__calls.push(u); return Promise.reject(new Error('offline')); }
            return real(url, init);
          };
          showingWorld = false; mode = 'national'; currentNationalOfficeType = 'SENATE';
          for (let i = 0; i < 12; i++) handleLiveMessage({ type: 'race_update', race_id: i, office_type: 'SENATE', election_type: 'GENERAL', state_fips: '42' });
          handleLiveMessage({ type: 'race_update', race_id: 99, office_type: 'GOVERNOR', election_type: 'GENERAL', state_fips: '42' });
          handleLiveMessage({ type: 'race_update', race_id: 98, office_type: 'SENATE', election_type: 'PRIMARY', state_fips: '42' });
        }""")
        page.wait_for_timeout(900)
        calls = page.evaluate("() => window.__calls")
        assert len([c for c in calls if "statuses.json" in c]) == 1                             # twelve events, one request; the governor/primary events added none
        assert len([c for c in calls if "chamber-call-counts" in c]) == 1
        assert errors == []
        browser.close()


def test_a_flipped_seat_is_a_deeper_shade_and_carries_a_plus_flip_label(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        out = page.evaluate("""() => {
          currentNationalOfficeType = 'SENATE';
          const feature = (res) => ({ properties: { status: 'LIVE', is_key_race: false, election_result: res } });
          const flipped = feature({ election_type: 'GENERAL', phase: 'called', called_party: 'DEM', leading_party: 'DEM', flipped: true, previous_party: 'REP' });
          const held = feature({ election_type: 'GENERAL', phase: 'called', called_party: 'DEM', leading_party: 'DEM', flipped: false, previous_party: 'DEM' });
          currentRaceFlip = { from: 'REP' };
          const badges = candidateBadges({ name: 'A', party: 'DEM', winner: true, incumbent: false });
          currentRaceFlip = null;
          const plain = candidateBadges({ name: 'A', party: 'DEM', winner: true, incumbent: false });
          return { fill: statusColor(flipped), held: statusColor(held), label: nationalStatusLabel(flipped), heldLabel: nationalStatusLabel(held), badges, plain,
                   tooltip: ElectionNightDisplay.tooltipLine({ election_type: 'GENERAL', phase: 'called', called_party: 'DEM', flipped: true, previous_party: 'REP' }) };
        }""")
        assert out["held"] == "#2166ac" and out["fill"] != out["held"] and out["fill"] == "#053061"                    # a flip is a different shade of the same colour; a hold is the plain one
        assert out["label"] == "Democratic flip" and out["heldLabel"] == "Democratic hold" and "<strong>flip</strong>" in out["tooltip"]
        assert "+FLIP" in out["badges"] and "WINNER" in out["badges"] and "badge-flip" not in out["plain"]            # "+ FLIP" beside WINNER only for a flip
        assert errors == []
        browser.close()
