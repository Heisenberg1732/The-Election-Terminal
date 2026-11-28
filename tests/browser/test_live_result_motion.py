"""A live update of the results panel patches it in place: same nodes, bars/totals move to the new figures, a coloured percentage-point label appears and then goes, reduced motion jumps straight to
the final figures, and a different race is drawn as a baseline (no label, no counting). Synthetic old/new snapshots are fed to the renderer inside the test page only."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")

SETUP = """() => {
  window.__mk = (a, b, rep) => ({ available: true, timestamp: '2026-11-03T22:00:00Z', pct_reporting: rep, is_final: false, candidates: [
    { name: 'Alpha Test', party: 'Democratic', votes: a[0], vote_pct: a[1], incumbent: false },
    { name: 'Beta Test', party: 'Republican', votes: b[0], vote_pct: b[1], incumbent: false }] });
  currentStateFips = '48'; selectedRaceId = 987654; selectedRaceElectionType = 'GENERAL'; currentNationalOfficeType = 'SENATE';
  renderRaceSummary(window.__mk([60000, 0.6], [40000, 0.4], 0.5));
}"""

UPDATE = "() => { renderRaceSummary(window.__mk([63105, 0.601], [41895, 0.399], 0.55)); }"


def open_page(p, server, reduced=False):
    browser = p.chromium.launch(executable_path=CHROME)
    context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce" if reduced else "no-preference")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(server + "/", timeout=120000)
    page.wait_for_selector("#race-summary", state="attached")
    page.wait_for_timeout(1500)
    page.evaluate(SETUP)
    return browser, page, errors


def test_update_patches_in_place_and_labels_each_candidate(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("() => { window.__row = document.querySelector('#race-summary .candidate-row[data-lrm-key]'); }")
        page.evaluate(UPDATE)
        same = page.evaluate("() => window.__row === document.querySelector('#race-summary .candidate-row[data-lrm-key]') && document.contains(window.__row)")
        assert same                                                                         # the node survived: nothing was rebuilt
        labels = page.evaluate("() => [...document.querySelectorAll('#race-summary .lrm-badge')].map(b => b.textContent)")
        assert sorted(labels) == ["+0.10 pp", "-0.10 pp"]
        page.wait_for_timeout(1300)                                                         # counting is done well before the labels go
        text = page.evaluate("() => document.querySelector('#race-summary').innerText")
        assert "63,105" in text and "41,895" in text and "60.10%" in text and "39.90%" in text    # finished exactly on the new figures
        page.wait_for_timeout(1200)
        assert page.evaluate("() => document.querySelectorAll('#race-summary .lrm-badge').length") == 0
        assert errors == []
        browser.close()


def test_reduced_motion_shows_final_figures_immediately(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server, reduced=True)
        page.evaluate(UPDATE)
        text = page.evaluate("() => document.querySelector('#race-summary').innerText")
        assert "63,105" in text and "41,895" in text
        assert page.evaluate("() => document.querySelectorAll('#race-summary .lrm-badge').length") == 0
        assert errors == []
        browser.close()


def test_a_different_race_is_a_baseline_with_no_labels(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("() => { selectedRaceId = 987655; renderRaceSummary(window.__mk([63105, 0.601], [41895, 0.399], 0.55)); }")
        assert page.evaluate("() => document.querySelectorAll('#race-summary .lrm-badge').length") == 0
        assert "63,105" in page.evaluate("() => document.querySelector('#race-summary').innerText")
        assert errors == []
        browser.close()


def test_broadcast_markup_is_settled_and_has_no_labels(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate(UPDATE)
        page.wait_for_timeout(150)                                                          # mid-count, label showing
        assert page.evaluate("() => document.querySelectorAll('#race-summary .lrm-badge').length") == 2
        html = page.evaluate("() => LiveResultMotion.canonicalHtml(document.getElementById('race-summary'))")
        assert "lrm-badge" not in html and "63,105" in html and "41,895" in html and "60.10%" in html
        assert errors == []
        browser.close()


COUNTRY_ROWS = """(votes) => {
  const el = document.getElementById('peru-candidate-list');
  const row = (name, v, pct, color) => `<div class="candidate-row"><span>${name}</span><div class="candidate-row-votes">${v.toLocaleString('en-US')} votes — ${pct}%</div><div class="candidate-row-bar"><div class="candidate-row-bar-track"><div class="candidate-row-bar-fill" style="width:${pct}%; background:${color};"></div></div></div></div>`;
  el.innerHTML = '<h3>Presidential Results</h3>' + row('Person One', votes[0], votes[2], '#d00') + row('Person Two', votes[1], 100 - votes[2], '#00d');
}"""


def test_any_country_panel_is_patched_in_place_on_refresh_but_not_after_navigation(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate(COUNTRY_ROWS, [1000000, 500000, 60.0])
        page.evaluate("() => { window.__r = document.querySelector('#peru-candidate-list .candidate-row'); }")
        page.evaluate(COUNTRY_ROWS, [1100000, 520000, 62.5])                               # a refresh: nothing was clicked in between
        assert page.evaluate("() => window.__r === document.querySelector('#peru-candidate-list .candidate-row')")
        labels = page.evaluate("() => [...document.querySelectorAll('#peru-candidate-list .lrm-badge')].map(b => b.textContent)")
        assert sorted(labels) == ["+2.50 pp", "-2.50 pp"]
        page.wait_for_timeout(1200)
        text = page.evaluate("() => document.getElementById('peru-candidate-list').innerText")
        assert "1,100,000" in text and "62.5%" in text and "37.5%" in text                  # counted exactly to the new figures
        page.mouse.click(5, 5)                                                              # any click is navigation: the next draw is a baseline
        page.evaluate("() => { window.__r = document.querySelector('#peru-candidate-list .candidate-row'); }")
        page.evaluate(COUNTRY_ROWS, [1200000, 540000, 63.0])
        assert page.evaluate("() => window.__r !== document.querySelector('#peru-candidate-list .candidate-row')")
        assert page.evaluate("() => document.querySelectorAll('#peru-candidate-list .lrm-badge').length") == 0
        assert errors == []
        browser.close()


def test_figure_wrapping_leaves_names_years_and_decimals_alone(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        html = page.evaluate("""() => {
          const el = document.getElementById('peru-candidate-list');
          el.innerHTML = '<div class="candidate-row"><span>List 2026 Alliance</span><div>12 seats, since 2019, 3.5 million, 1,234 votes (45.6%)</div></div>';
          return [...el.querySelectorAll('[data-lrm-votes],[data-lrm-pct]')].map(e => e.textContent);
        }""")
        assert html == ["12", "1,234", "45.6%"]
        assert errors == []
        browser.close()


def test_hover_card_rows_show_the_same_picture_as_the_results_list(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        result = page.evaluate("""() => {
          document.getElementById('peru-candidate-list').innerHTML = '<div class="candidate-row"><span><img class="candidate-photo" src="/static/images/test_one.png" style="background: rgb(1, 2, 3);">Person One (P1)</span><div class="candidate-row-subtitle">Party Of One</div></div>';
          tooltip.innerHTML = '<strong>Region</strong><div class="tooltip-candidate">Leading: P1 (45.0%)</div><div class="tooltip-candidate">Someone Else (30%)</div><div class="tooltip-candidate"><img class="candidate-photo" src="/static/images/keep.png">Already Has (5%)</div>';
          return [...tooltip.querySelectorAll('.tooltip-candidate')].map(r => { const i = r.querySelector('img.candidate-photo'); return i ? [i.getAttribute('src'), i.getAttribute('style')] : null; });
        }""")
        assert result[0] == ["/static/images/test_one.png", "background: rgb(1, 2, 3);"]       # matched by abbreviation: the list's own picture and colour
        assert result[1] is None                                                            # no confident match: left as written
        assert result[2][0] == "/static/images/keep.png"                                    # a row that already has a picture is untouched
        assert errors == []
        browser.close()


def test_hover_card_swatch_rows_get_the_portrait_or_a_placeholder_on_the_party_colour_never_two_circles(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        result = page.evaluate("""() => {
          document.getElementById('peru-candidate-list').innerHTML = '<div class="candidate-row"><span><img class="candidate-photo" src="/static/images/leader.png" style="background: rgb(1, 2, 3);">Leader Name (SNS)</span></div>';
          tooltip.innerHTML = '<div class="tooltip-candidate"><span class="candidate-photo" style="background:rgb(9, 9, 9); display:inline-block;"></span>SNS: 10 — 5.0%</div><div class="tooltip-candidate"><span class="candidate-photo" style="background:rgb(200, 0, 0); display:inline-block;"></span>Student List: 20 — 9.0%</div>';
          return [...tooltip.querySelectorAll('.tooltip-candidate')].map(r => ({ imgs: r.querySelectorAll('img.candidate-photo').length, swatches: r.querySelectorAll('span.candidate-photo').length, src: r.querySelector('img').getAttribute('src'), style: r.querySelector('img').getAttribute('style') }));
        }""")
        assert result[0] == {"imgs": 1, "swatches": 0, "src": "/static/images/leader.png", "style": "background: rgb(9, 9, 9);"}
        assert result[1]["imgs"] == 1 and result[1]["swatches"] == 0 and "rgb(200, 0, 0)" in result[1]["style"] and result[1]["src"] == "/static/images/portraits/placeholder.svg"
        assert errors == []
        browser.close()


ISRAEL_SETUP = """async () => {
  const geo = await (await fetch('/static/data/israel_regions.geojson')).json();
  const id = geo.features[0].id;
  israelResults = {
    electionDate: '2026-10-27', pollsClose: '2026-10-01T22:00:00+02:00', totalSeats: 120, isFinal: false, isLive: true, electorate: 7000000,
    turnout: { eligibleVoters: 7000000, votesCast: 2000000, validVotes: 1980000, disqualified: 0, localitiesReporting: 100 },
    projection: { state: 'UNCALLED', remainingEstimate: 2020000 },
    parties: [
      { name: 'Likud', leader: 'A', color: '#0038B8', votes: 500000, pct: 25.3, seats: null },
      { name: 'Yashar', leader: 'B', color: '#4A4A4A', votes: 400000, pct: 20.2, seats: null }],
    districts: [{ id, leadingBloc: 'right', votesByBloc: { right: 600, center: 300 }, totalVotes: 1000 }],
    blocColors: { right: '#0038B8', center: '#FFB000' }, blocLabels: { right: 'Right', center: 'Center' } };
  renderIsraelNationalSummary();
  countyColorMode = 'RAW';
  return { id, text: document.getElementById('israel-candidate-list').innerText, color: israelDistrictColor(id), polls: israelPollsClosed() };
}"""


def test_israel_live_panel_shows_estimated_share_counted_and_shades_districts_after_polls_close(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        result = page.evaluate(ISRAEL_SETUP)
        assert result["polls"] is True
        assert "49.50% reporting" in result["text"]
        assert "LEADING" not in result["text"] and "LIVE" not in result["text"] and "registered voters" not in result["text"]      # no label before a projection, no LIVE line, no registered-voter count
        assert "votes left" in result["text"]
        figures = page.locator('#israel-candidate-list .candidate-row').first.evaluate('row=>[row.querySelector("[data-lrm-votes]").textContent,row.querySelector("[data-lrm-pct]").textContent]')
        assert figures == ["500,000", "25.30%"] and "official seats pending" not in result["text"]  # the same party's count and share, independent of national-summary line layout
        bar = page.evaluate("""() => { appLayout.classList.add('country-mode', 'israel-mode', 'israel-election-selected'); const f = document.querySelector('#israel-candidate-list .reporting-bar-fill'); const b = document.querySelector('#israel-candidate-list .reporting-bar'); return [b.getBoundingClientRect().height, getComputedStyle(f).backgroundColor, f.style.width]; }""")
        assert bar[0] > 0 and bar[1] == "rgb(6, 214, 160)" and bar[2].startswith("49")                                           # the green bar is visible and filled to the counted share
        assert result["color"].lower() == "#0038b8"                                         # the leading bloc's colour, not the pre-close orange
        assert errors == []
        browser.close()


EV_ENTER = """async () => {
  currentNationalOfficeType = 'EARLY_VOTE';
  enterEarlyVoteView('37', 'North Carolina');
  for (let i = 0; i < 60 && document.querySelectorAll('#map .county-path').length < 90; i++) await new Promise((r) => setTimeout(r, 500));   // wait for the counties, however slow the machine is
  return document.querySelectorAll('#map .county-path').length;
}"""


def test_early_vote_view_switch_party_age_gender(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        assert page.evaluate(EV_ENTER) > 90                                                  # North Carolina's counties are drawn
        fills = lambda: page.evaluate("() => [...document.querySelectorAll('#map .county-path')].map(p => p.getAttribute('fill'))")
        party_fills = fills()
        page.click("#early-vote-view-toggle button[data-ev-view='gender']")
        gender_fills = fills()
        assert gender_fills != party_fills and len(set(gender_fills)) > 5                      # counties re-shaded by which gender holds more of the early ballots
        assert any("0, 150, 136" in f or "230, 145, 0" in f or f.startswith("rgb") for f in gender_fills)
        panel = page.evaluate("() => document.getElementById('race-summary').innerText")
        assert "early ballots by gender" in panel.lower() and "%" in panel                            # statewide split in the right-hand panel
        page.evaluate("() => { const f = lastCountyFeatures[0]; renderEarlyVoteAccounting(f.properties); }")
        card = page.evaluate("() => document.getElementById('early-vote-accounting').innerText")
        assert "Women" in card and "Men" in card                                              # the clicked county's breakdown
        page.click("#early-vote-view-toggle button[data-ev-view='age']")
        age_fills = fills()
        assert len(set(age_fills)) > 5 and age_fills != gender_fills                           # no county-level age exists: the GREEN map (each county's share of the state's early vote), not an invented split
        assert all("rgb" in f and f != page.evaluate("() => NO_RESULT_COLOR") for f in age_fills if f)
        panel = page.evaluate("() => document.getElementById('race-summary').innerText")
        assert "early ballots by age" in panel.lower() and "65 or over" in panel
        assert "no age data by county" in page.evaluate("() => document.getElementById('early-vote-accounting').innerText").lower()
        order = page.evaluate("() => { const t = document.getElementById('race-summary').innerText.toLowerCase(); return [t.indexOf('early ballots cast'), t.indexOf('registered voters who have voted early'), t.indexOf('early ballots by age')]; }")
        assert 0 < order[0] < order[1] < order[2]                                              # the early-ballot total sits above the early / mail bar, the age split below it
        page.click("#early-vote-view-toggle button[data-ev-view='party']")
        assert fills() == party_fills
        assert errors == []
        browser.close()


def test_early_vote_gender_in_a_state_without_county_gender_uses_the_green_map(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("""async () => { currentNationalOfficeType = 'EARLY_VOTE'; enterEarlyVoteView('13', 'Georgia'); await new Promise((r) => setTimeout(r, 12000)); }""")
        fills = lambda: page.evaluate("() => [...document.querySelectorAll('#map .county-path')].map(p => p.getAttribute('fill'))")
        page.click("#early-vote-view-toggle button[data-ev-view='gender']")
        gender_fills = fills()
        assert len(set(gender_fills)) > 5 and page.evaluate("() => earlyVoteHasCountyGender") is False
        assert not any("0, 150, 136" in f or "230, 145, 0" in f for f in gender_fills if f)         # never the two-gender colours without county gender data
        page.click("#early-vote-view-toggle button[data-ev-view='party']")
        assert fills() == gender_fills                                                           # Georgia publishes no party by county either, so its party map is already this green map
        assert errors == []
        browser.close()


def test_israel_districts_shade_by_leading_list_when_votes_are_placed_by_geography(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        result = page.evaluate("""async () => {
          const geo = await (await fetch('/static/data/israel_regions.geojson')).json();
          const [a, b] = [geo.features[0].id, geo.features[1].id];
          israelResults = { electionDate: '2026-10-27', pollsClose: '2026-10-01T22:00:00+02:00', totalSeats: 120, isFinal: false, isLive: true, electorate: 7000000, turnout: null, parties: [
              { name: 'Likud', color: '#0038B8', votes: 60, pct: 60 }, { name: 'Yashar', color: '#C8102E', votes: 40, pct: 40 }],
            districts: [{ id: a, votesByParty: { Likud: 70, Yashar: 30 }, totalVotes: 100, leadingParty: 'Likud' }, { id: b, votesByParty: { Likud: 20, Yashar: 80 }, totalVotes: 100, leadingParty: 'Yashar' }],
            blocColors: {}, blocLabels: {} };
          countyColorMode = 'RAW';
          return [israelDistrictColor(a), israelDistrictColor(b), israelDistrictTooltipHtml({ id: b, properties: { name: 'X' } })];
        }""")
        assert result[0].lower() == "#0038b8" and result[1].lower() == "#c8102e"                  # each district takes the colour of the list leading it
        assert "Margin: 60.00 pts" in result[2] and "Yashar" in result[2]
        assert errors == []
        browser.close()


def test_a_new_israeli_count_animates_the_open_panel_even_after_a_click(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        page.evaluate("""() => {
          const make = (a, b) => ({ electionDate: '2026-10-27', pollsClose: '2026-10-01T22:00:00+02:00', totalSeats: 120, isFinal: false, isLive: true, electorate: 7000000,
            turnout: { eligibleVoters: 7000000, votesCast: a + b, validVotes: a + b, disqualified: 0, localitiesReporting: null }, projection: { state: 'UNCALLED', remainingEstimate: 4000000 },
            parties: [{ name: 'Likud', leader: 'A', color: '#0038B8', votes: a, pct: 100 * a / (a + b), seats: null }, { name: 'Yashar', leader: 'B', color: '#C8102E', votes: b, pct: 100 * b / (a + b), seats: null }],
            districts: [], blocColors: {}, blocLabels: {} });
          window.__mk = make;
          israelResults = make(1000, 800);
          appLayout.classList.add('country-mode', 'israel-mode', 'israel-election-selected');
          renderIsraelNationalSummary();
          window.__row = document.querySelector('#israel-candidate-list .candidate-row');
        }""")
        page.mouse.click(5, 5)                                                              # a click since the panel was drawn must not turn the next refresh into a plain redraw
        page.evaluate("() => { israelResults = window.__mk(1600, 900); refreshIsraelView(); }")
        assert page.evaluate("() => window.__row === document.querySelector('#israel-candidate-list .candidate-row')")      # patched in place, not rebuilt
        labels = page.evaluate("() => [...document.querySelectorAll('#israel-candidate-list .lrm-badge')].map(b => b.textContent)")
        assert len(labels) == 2 and any(t.startswith("+") for t in labels) and any(t.startswith("-") for t in labels)       # one party's share rose, the other's fell
        page.wait_for_timeout(1300)
        figures = page.locator('#israel-candidate-list .candidate-row').first.evaluate('row=>[row.querySelector("[data-lrm-votes]").textContent,row.querySelector("[data-lrm-pct]").textContent]')
        assert figures == ["1,600", "64.00%"]  # both displayed figures finish at the new targets
        assert errors == []
        browser.close()


def test_party_only_israeli_districts_work_through_click_hover_multiselect_ties_and_coverage(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        out = page.evaluate("""async () => {
          const geo = await (await fetch('/static/data/israel_regions.geojson')).json();
          const [a, b, c] = [geo.features[0], geo.features[1], geo.features[2]];
          israelResults = { electionDate: '2026-10-27', pollsClose: '2026-10-01T22:00:00+02:00', totalSeats: 120, isFinal: false, isLive: true, turnout: null,
            parties: [{ name: 'Likud', color: '#0038B8', votes: 60, pct: 60 }, { name: 'Yashar', color: '#C8102E', votes: 40, pct: 40 }],
            districts: [
              { id: a.id, votesByParty: { Likud: 70, Yashar: 30 }, totalVotes: 100, leadingParty: 'Likud' },
              { id: b.id, votesByParty: { Likud: 50, Yashar: 50 }, totalVotes: 100, leadingParty: null, tiedParties: ['Likud', 'Yashar'] },
              { id: c.id, votesByParty: {}, totalVotes: 0, leadingParty: null }],
            districtCoverage: { assignedShare: 0.86, source: 'official CEC export, manually imported', asOf: '2026-10-28T01:00:00Z' }, blocColors: {}, blocLabels: {} };
          countyColorMode = 'RAW';
          document.body.insertAdjacentHTML('beforeend', '<div id="israel-region-detail"></div>');
          const feature = israelDistrictAsCountyFeature(a);                              // the multiselect / treemap adapter: must not read votesByBloc
          showIsraelDistrictDetail({ fips: a.id, name: 'District A' });
          return { colors: [israelDistrictColor(a.id), israelDistrictColor(b.id), israelDistrictColor(c.id)], candidates: feature.properties.candidates.map((x) => x.name), has: feature.properties.has_results,
            tie: israelDistrictTooltipHtml({ id: b.id, properties: { name: 'B' } }), detail: document.getElementById('israel-region-detail').innerText, noResults: israelDistrictAsCountyFeature(c).properties.has_results };
        }""")
        assert out["colors"][0].lower() == "#0038b8"                                         # the leading list's colour
        assert out["colors"][1] == page.evaluate("() => NO_RESULT_COLOR")                    # a tie has no leader: neutral, never an arbitrary party's colour
        assert out["candidates"] == ["Likud", "Yashar"] and out["has"] is True and out["noResults"] is False
        assert "Tied among reported votes: 0.00 pts" in out["tie"] and "Likud" in out["tie"] and "Yashar" in out["tie"]
        assert "LEADING" not in out["detail"] and "Aggregated local returns" not in out["detail"] and "Likud" in out["detail"]
        assert errors == []
        browser.close()
