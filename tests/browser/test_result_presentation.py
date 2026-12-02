"""Result summaries keep figures, portraits and outcomes consistent during updates."""
# ruff: noqa: F811
import pytest

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


@pytest.fixture
def result_page(browser, readonly_server):
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
    page.goto(readonly_server, wait_until="domcontentloaded")
    page.wait_for_function("typeof ResultPresentation !== 'undefined'")
    yield page
    page.close()


def test_russia_keeps_votes_and_total_seats_with_a_visible_placeholder_and_outcome(result_page):
    page = result_page
    page.evaluate("enterRussiaFromWorld()")
    page.locator("#russia-office-toggle button").first.click()
    panel = page.locator("#russia-candidate-list")
    page.wait_for_function('document.querySelector("#russia-candidate-list")?.dataset.parliamentProjection === "FINAL"')
    assert panel.locator(".parliament-outcome-badge").all_text_contents() == ["LARGEST PARTY"]
    assert panel.locator(".govt-type-badge").all_text_contents() == ["MAJORITY"]
    row = panel.locator(".candidate-row").first
    assert "349 seats" in row.inner_text()
    assert "39,118,497" in row.inner_text() and "58.21%" in row.inner_text()
    assert "turnout" not in panel.inner_text().lower()
    assert "registered" not in panel.inner_text().lower()
    assert "single-mandate" not in panel.inner_text().lower()
    image = row.locator("img.candidate-photo")
    assert image.get_attribute("src") == "/static/images/portraits/placeholder.svg"
    page.wait_for_function('document.querySelector("#russia-candidate-list img").naturalWidth > 0')


def test_outcome_badges_follow_corrections_ties_and_live_status(result_page):
    page = result_page
    page.evaluate('''() => {
      mode='country'; activeCountryMap='russia';
      appLayout.classList.add('country-mode','russia-mode','russia-election-selected');
      russiaResults={federalDistrictIsFinal:true};
      document.getElementById('russia-candidate-list').innerHTML=`<h3>Results</h3>
        <div class="candidate-row"><span>Party A</span><span class="hint">300 seats<span class="seat-change">+20 seats</span></span></div>
        <div class="candidate-row"><span>Party B</span><span class="hint">150 seats</span></div>`;
    }''')
    page.wait_for_function('document.querySelector("#russia-candidate-list")?.dataset.parliamentProjection === "FINAL"')
    panel = page.locator("#russia-candidate-list")
    assert panel.locator(".candidate-row").first.locator(".govt-type-badge").inner_text() == "MAJORITY"
    page.evaluate('''() => {
      const rows=document.querySelectorAll('#russia-candidate-list .candidate-row');
      rows[0].lastElementChild.textContent='100 seats'; rows[1].lastElementChild.textContent='350 seats';
    }''')
    page.wait_for_function('document.querySelector("#russia-candidate-list .candidate-row")?.textContent.includes("Party B") && document.querySelector("#russia-candidate-list .candidate-row .parliament-outcome-badge")')
    assert panel.locator(".candidate-row").last.locator(".badge-winner").count() == 0
    page.evaluate('''() => {
      for(const row of document.querySelectorAll('#russia-candidate-list .candidate-row')) row.lastElementChild.textContent='225 seats';
    }''')
    page.wait_for_function('document.querySelector("#russia-candidate-list").dataset.parliamentProjection === "TIED"')
    assert panel.locator(".parliament-outcome-badge").all_text_contents() == ["TIED LARGEST", "TIED LARGEST"]
    assert panel.locator(".govt-type-badge").count() == 0
    page.evaluate("russiaResults.federalDistrictIsFinal=false; ResultPresentation.updateParliamentaryPanels()")
    assert panel.locator(".badge-winner").count() == 0
    assert panel.get_attribute("data-parliament-projection") == "UPCOMING"
    page.evaluate('''() => {
      document.querySelector('#russia-candidate-list .candidate-row').insertAdjacentHTML('beforeend','<span>60.0% — 600</span>');
    }''')
    page.wait_for_function('document.querySelector("#russia-candidate-list").dataset.parliamentProjection === "PENDING"')
    assert panel.locator(".parliament-projection-status").count() == 0          # no "Projected" / "Projection pending" label
    assert panel.locator(".badge-winner").count() == 0
    page.evaluate('''() => {
      document.querySelector('#russia-candidate-list .candidate-row > span').insertAdjacentHTML('beforeend',
        '<span class="badge badge-winner">PROJECTED LARGEST PARTY</span><span class="badge badge-winner govt-type-badge">MAJORITY</span>');
    }''')
    page.wait_for_function('document.querySelector("#russia-candidate-list").dataset.parliamentProjection === "PROJECTED"')
    assert panel.locator(".govt-type-badge").all_text_contents() == ["MAJORITY"]


def test_metadata_cleanup_preserves_seat_changes_and_stops_mutating(result_page):
    page = result_page
    page.evaluate('''() => {
      document.getElementById('peru-candidate-list').innerHTML=`<h3>Results</h3>
        <div class="candidate-row"><span><span class="candidate-photo" style="background:#123456"></span>Leader</span>
          <span class="hint">42 seats <span class="hint">(36 district + 6 gender-corrective)</span><span class="seat-change">▼ 2 seats</span></span></div>
        <p class="hint">Turnout 59.8% of 112,789,817 registered voters</p>
        <div class="reporting">90% reporting</div>`;
    }''')
    page.wait_for_function('document.querySelector("#peru-candidate-list .candidate-photo")?.tagName === "IMG"')
    panel = page.locator("#peru-candidate-list")
    assert panel.locator(".hint").all_text_contents() == ["42 seats ▼ 2 seats"]
    assert panel.locator(".seat-change").inner_text() == "▼ 2 seats"
    assert "90% reporting" in panel.inner_text()
    assert panel.locator(".candidate-photo").evaluate("image=>image.style.backgroundColor") == "rgb(18, 52, 86)"
    # A failed real image also retains its party colour when replaced.
    panel.locator("img").evaluate("image=>{image.loading='eager';image.src='/static/images/nonexistent-audit-photo.png'}")
    page.wait_for_function('document.querySelector("#peru-candidate-list img").getAttribute("src") === NO_PHOTO_AVATAR_URL')
    assert panel.locator(".candidate-photo").evaluate("image=>image.style.backgroundColor") == "rgb(18, 52, 86)"
    page.evaluate('''() => {
      window.presentationChanges=0;
      new MutationObserver(records=>window.presentationChanges+=records.length)
        .observe(document.getElementById('peru-candidate-list'),{childList:true,subtree:true});
      ResultPresentation.updateParliamentaryPanels();
    }''')
    page.wait_for_timeout(300)
    assert page.evaluate("window.presentationChanges") == 0


def test_registration_remains_visible_in_voter_data_maps(result_page):
    page = result_page
    page.evaluate('''() => {
      appLayout.classList.add('voter-registration-mode');
      document.getElementById('race-summary').innerHTML='<p class="hint">1,000 registered voters</p>';
    }''')
    page.wait_for_timeout(100)
    assert page.locator("#race-summary .hint").inner_text() == "1,000 registered voters"


def test_nested_candidate_portraits_and_empty_tooltip_registries_get_placeholders(result_page):
    page = result_page
    page.evaluate('''() => {
      document.getElementById('morocco-candidate-list').innerHTML=`
        <div class="candidate-row"><span>Party leader</span><details>
          <div class="candidate-row"><span>${partyColorPhotoHtml(null,'#123456')}Member</span></div>
        </details></div>`;
      tooltipPhotoRegistry=new Map();
      tooltip.innerHTML='<div class="tooltip-candidate"><span class="candidate-photo" style="background:#123456"></span>Unknown party</div>';
    }''')
    page.wait_for_function('document.querySelector("#morocco-candidate-list .candidate-row > span img")')
    assert page.locator("#morocco-candidate-list .candidate-row > span > img").count() == 2
    assert page.locator(".map-tooltip img").get_attribute("src") == "/static/images/portraits/placeholder.svg"
    assert page.locator(".map-tooltip span.candidate-photo").count() == 0


def test_bc_popular_votes_include_parties_without_seats_and_update_with_results(result_page):
    page = result_page
    page.evaluate("enterCanadaFromWorld(); enterCanadaProvinceRidings('british_columbia')")
    page.wait_for_function('document.querySelectorAll("#canada-province-summary .candidate-row").length > 0')
    page.evaluate('''() => {
      bcResults={live:true,isFinal:true,seats:{'BC NDP':1,'Conservative Party':1},
        seatsWithChange:{'BC NDP':{seats:1,seatChange:0},'Conservative Party':{seats:1,seatChange:0}},
        ridings:{A:{totalValidVotes:500,candidates:[{party:'BC NDP',votes:300},{party:'Conservative Party',votes:100},{party:'Independent',votes:100}]},
          B:{totalValidVotes:500,candidates:[{party:'BC NDP',votes:100},{party:'Conservative Party',votes:400}]}}};
      renderCanadaProvinceSeatSummary();
    }''')
    page.wait_for_function('document.querySelectorAll("#canada-province-summary .parl-votes").length === 3')
    rows = page.locator("#canada-province-summary .candidate-row")
    assert rows.locator(".parl-votes").all_text_contents() == ["500 votes50.00%", "400 votes40.00%", "100 votes10.00%"]
    assert "0 seats" in rows.nth(2).inner_text()
    page.evaluate('''() => {
      bcResults.ridings.B.candidates[0].votes=200;
      bcResults.ridings.B.totalValidVotes=600;
      renderCanadaProvinceSeatSummary();
    }''')
    page.wait_for_function('document.querySelector("#canada-province-summary .parl-votes").textContent === "500 votes45.45%"')
    assert rows.locator(".parl-votes").all_text_contents() == ["500 votes45.45%", "500 votes45.45%", "100 votes9.09%"]
