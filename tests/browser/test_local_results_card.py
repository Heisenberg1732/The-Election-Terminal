# ruff: noqa: F811
"""The smallest reporting area's card reflows without losing source data."""
import json
from pathlib import Path

import pytest

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/audits/local_result_cards_2026-11-13"

LOCAL_CARD_OVERFLOWS = '''() => [...document.querySelectorAll('#race-selector .local-results-card')]
  .filter(card=>card.getClientRects().length && card.clientWidth>0)
  .flatMap(card=>[card,...card.querySelectorAll('.candidate-row, .candidate-row > span')]
    .filter(el=>el.scrollWidth>el.clientWidth+1)
    .map(el=>({card:card.id,tag:el.tagName,classes:el.className,client:el.clientWidth,scroll:el.scrollWidth,text:el.textContent.slice(0,140)})))'''


@pytest.fixture(scope="module")
def cards_context(browser):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
    yield context
    context.close()


@pytest.mark.parametrize("sidebar_width", [220, 264, 340])
def test_all_left_card_containers_reflow_realistic_long_names_and_keep_figures(cards_context, readonly_server, sidebar_width):
    page = cards_context.new_page()
    try:
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function("typeof showCountyDetail==='function'")
        ids = page.evaluate('''width => {
          appLayout.classList.add('state-mode');
          appLayout.style.setProperty('--left-col-width',width+'px');
          const cards=[...document.querySelectorAll('#race-selector .county-detail-panel > div')];
          for(const card of cards) {
            card.parentElement.style.display='block';
            card.innerHTML=`<h4>Long subdivision name — Κοινοβουλευτική περιφέρεια</h4>
              <div class="candidate-list-scroll">
                <div class="candidate-row winner"><span><img class="candidate-photo" src="${NO_PHOTO_AVATAR_URL}" style="background:#b2182b">A Very Long Candidate Name Δημοκρατική παράταξη (REP) <span class="badge badge-incumbent">INC</span></span><span>66.1% — 4,267</span></div>
                <div class="candidate-row"><span><img class="candidate-photo" src="${NO_PHOTO_AVATAR_URL}" style="background:#42a66a">Another Very Long Candidate Name (IND)</span><span>2,187 — 33.9%</span></div>
                <div class="candidate-row"><span>Unknown figures (EX)</span><span>—</span></div>
                <div class="candidate-row"><span>A List Party With Seats Only</span><span>12 seats</span></div>
              </div>
              <div class="reporting-bar"><div class="reporting-bar-fill" style="width:99%"></div></div>
              <div class="reporting">99% of estimated vote counted</div>
              <div class="expected-votes-left">~65 expected votes left.</div>`;
          }
          return cards.map(card=>card.id);
        }''', sidebar_width)
        page.wait_for_function('ids=>ids.every(id=>document.querySelectorAll(`#${id} .candidate-row-bar`).length===2)', arg=ids)
        report = page.evaluate('''ids=>ids.map(id=>{
          const card=document.getElementById(id), rows=[...card.querySelectorAll('.candidate-row')];
          const list=card.querySelector('.candidate-list-scroll');
          return {id,overflow:card.scrollWidth-card.clientWidth,
            rowOverflows:rows.map(row=>row.scrollWidth-row.clientWidth),
            nameOverflows:rows.map(row=>row.firstElementChild.scrollWidth-row.firstElementChild.clientWidth),
            values:rows.map(row=>row.children[1].textContent.trim()),
            colors:rows.slice(0,2).map(row=>row.querySelector('.candidate-row-bar-fill').style.backgroundColor),
            widths:rows.slice(0,2).map(row=>row.querySelector('.candidate-row-bar-fill').style.width),
            background:getComputedStyle(rows[0]).backgroundColor,
            scroll:getComputedStyle(list).overflowY,maxHeight:getComputedStyle(list).maxHeight,
            reporting:card.querySelector('.reporting').textContent,
            remaining:card.querySelector('.expected-votes-left').textContent,
            incumbent:!!card.querySelector('.badge-incumbent')};
        })''', ids)
        assert len(report) >= 35
        for card in report:
            assert card["overflow"] <= 1, card
            assert max(card["rowOverflows"] + card["nameOverflows"]) <= 1, card
            assert card["values"] == ["4,267 — 66.1%", "2,187 — 33.9%", "—", "12 seats"], card
            assert card["widths"] == ["66.1%", "33.9%"], card
            assert card["colors"] == ["rgb(178, 24, 43)", "rgb(66, 166, 106)"], card
            assert card["background"] == "rgba(0, 0, 0, 0)", card
            assert card["scroll"] == "visible" and card["maxHeight"] == "none", card
            assert card["reporting"] == "99.0% Expected Vote In" and card["remaining"] == "65 Votes Estimated Remaining", card
            assert card["incumbent"]
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"all_containers_{sidebar_width}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    finally:
        page.close()


def test_fast_county_selection_cannot_show_a_previous_countys_result(cards_context, readonly_server):
    page = cards_context.new_page()
    requests = []
    try:
        page.route("**/api/state/48/race/999/county/*", lambda route: requests.append(route))
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function("typeof showCountyDetail==='function'")
        page.evaluate('''() => {
          appLayout.classList.add('state-mode'); mode='state'; currentStateFips='48';
          selectedRaceId=999; countyColorMode='MARGIN';
          showCountyDetail('48001','First County');
          showCountyDetail('48003','Second County');
        }''')
        page.wait_for_timeout(150)
        assert len(requests) == 2
        payload = {"available": True, "pct_reporting": .99, "is_final": False, "candidates": [
            {"name": "Candidate A", "party": "Republican", "votes": 4267, "vote_pct": .661},
            {"name": "Candidate B", "party": "Independent", "votes": 2187, "vote_pct": .339},
        ]}
        requests[1].fulfill(json=payload)
        page.wait_for_function('document.querySelector("#county-detail h4")?.textContent==="Second County"')
        requests[0].fulfill(json=payload)
        page.wait_for_timeout(150)
        assert page.locator("#county-detail h4").text_content() == "Second County"
        assert page.locator("#county-detail .candidate-row-bar").count() == 2
    finally:
        page.close()


def test_small_recorded_vote_counts_and_zero_are_preserved(cards_context, readonly_server):
    page = cards_context.new_page()
    try:
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function("typeof showCountyDetail==='function'")
        page.evaluate('''() => {
          appLayout.classList.add('state-mode');
          countyDetailEl.innerHTML='<h4>Small polling place</h4><div class="candidate-row"><span>Candidate A</span><span>33.3% — 5</span></div><div class="candidate-row"><span>Candidate B</span><span>0.0% — 0</span></div>';
        }''')
        page.wait_for_function('document.querySelector("#county-detail .candidate-row > span:nth-child(2)").textContent==="5 — 33.3%"')
        assert page.locator("#county-detail .candidate-row > span:nth-child(2)").all_text_contents() == ["5 — 33.3%", "0 — 0.0%"]
        assert page.locator("#county-detail .candidate-row-bar-fill").evaluate_all("nodes=>nodes.map(n=>n.style.width)") == ["33.3%", "0%"]
    finally:
        page.close()


def test_us_contest_types_and_ballot_measures_share_the_local_card(cards_context, readonly_server):
    page = cards_context.new_page()
    source = {"available": True, "pct_reporting": .99, "is_final": False, "candidates": []}
    try:
        page.route("**/api/state/48/race/999/county/*", lambda route: route.fulfill(json=source))
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function("typeof showCountyDetail==='function'")
        page.evaluate('''() => {
          appLayout.classList.add('state-mode'); mode='state'; currentStateFips='48';
          selectedRaceId=999; countyColorMode='MARGIN';
        }''')
        for office in ["SENATE", "HOUSE", "GOVERNOR", "LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "STATE_LEGISLATIVE", "BALLOT_MEASURE"]:
            measure = office == "BALLOT_MEASURE"
            source["candidates"] = [
                {"name": "Yes" if measure else "A Long Candidate Name", "party": "YES" if measure else "Republican", "votes": 4267, "vote_pct": .661},
                {"name": "No" if measure else "Another Candidate", "party": "NO" if measure else "Independent", "votes": 2187, "vote_pct": .339},
            ]
            page.evaluate('office=>{currentOfficeType=office;showCountyDetail("48001",office);}', office)
            page.wait_for_function('office=>document.querySelector("#county-detail h4")?.textContent===office', arg=office)
            page.wait_for_function('document.querySelectorAll("#county-detail .candidate-row-bar").length===2')
            assert page.locator("#county-detail .candidate-row-votes").all_text_contents() == ["4,267 — 66.10%", "2,187 — 33.90%"], office
            assert page.evaluate(LOCAL_CARD_OVERFLOWS) == [], office
            if measure:
                assert page.locator("#county-detail .referendum-icon").count() == 2
            else:
                assert page.locator("#county-detail img.candidate-photo").count() == 2
        OUT.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT / "US_ballot_measure.png"))
    finally:
        page.close()


PRESIDENTIAL = [
    ("Peru", "enterPeruFromWorld()", "#peru-office-toggle button", 2026),
    ("Colombia", "enterColombiaFromWorld()", "#colombia-office-toggle button", 2026),
    ("Brazil", "enterBrazilFromWorld()", "#brazil-office-toggle button", 2026),
    ("Portugal", "enterPortugalFromWorld()", "#portugal-office-toggle button", 2026),
    ("Costa Rica", "enterCostaRicaFromWorld()", "#costarica-office-toggle button", 2026),
    ("France", "enterFranceFromWorld()", "#france-office-toggle button", 2027),
    ("Bulgaria first round", "enterBulgariaFromWorld()", '#bulgaria-office-toggle button[data-office="PRESIDENT"]', 2026),
    ("Serbia president", "enterSerbiaFromWorld()", '#serbia-office-toggle button[data-office="PRESIDENT"]', 2027),
]


@pytest.mark.parametrize("name,entry,office,year", PRESIDENTIAL, ids=[c[0] for c in PRESIDENTIAL])
def test_presidential_local_cards_use_the_county_layout(cards_context, readonly_server, name, entry, office, year):
    from tests.browser.test_parliamentary_layout import CLICKABLE_PATHS

    page = cards_context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(readonly_server + f"/?year={year}", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate(entry)
        button = page.locator(office).first
        if button.is_visible() and "active" not in (button.get_attribute("class") or "").split():
            button.click()
        if name == "Serbia president":
            page.wait_for_function('serbiaResults?.office==="PRESIDENT"')
        page.wait_for_function("() => (" + CLICKABLE_PATHS + ")().length>0", timeout=45000)
        page.evaluate("() => (" + CLICKABLE_PATHS + ")()[0].dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        page.wait_for_function('''() => [...document.querySelectorAll('#race-selector .local-results-card')]
          .some(card=>card.getClientRects().length && card.querySelector('h3,h4'))''', timeout=45000)
        page.wait_for_timeout(250)
        assert page.evaluate(LOCAL_CARD_OVERFLOWS) == [], name
        assert not errors
        OUT.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT / (name.replace(" ", "_") + ".png")))
    finally:
        page.close()
