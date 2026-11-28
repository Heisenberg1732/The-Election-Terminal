"""The Polls dropdown (Election Polls / Poll Grading) is U.S.-only, in a real browser; every other country keeps the ORIGINAL single Polls button and its per-country href. Markup order,
visibility rules, keyboard and touch behavior, and the Poll Grading page inside the same topbar. (improvements.txt 2026-10-22 plan, sections 10 and 12, scoped to the U.S.)"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


@pytest.fixture()
def pages(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(server + "/")
        page.wait_for_function("typeof enterUnitedStatesFromWorld === 'function' && showingWorld === true", timeout=60000)
        page.wait_for_timeout(2500)
        yield page, browser, server
        browser.close()


def visible(page, selector):
    return page.evaluate("(s) => { const e = document.querySelector(s); return !!e && getComputedStyle(e).display !== 'none' && e.getClientRects().length > 0; }", selector)


def test_the_us_map_has_the_polls_dropdown_with_election_polls_first_and_no_single_button(pages):
    page, _browser, _server = pages
    page.evaluate("enterUnitedStatesFromWorld()")
    page.wait_for_timeout(4000)
    items = page.evaluate("[...document.querySelectorAll('#nav-dropdown-polls .nav-dropdown-menu a')].map((a) => [a.textContent.trim(), a.getAttribute('href'), a.tagName])")
    assert items == [["Election Polls", "/polls", "A"], ["Poll Grading", "/polls/grading", "A"]]
    assert page.evaluate("document.querySelector('#nav-dropdown-polls .nav-dropdown-trigger').textContent.trim().startsWith('Polls')")
    assert visible(page, "#nav-dropdown-polls") and not visible(page, "#polls-nav-link-country")
    assert page.evaluate("document.querySelector('#polls-nav-link-country').tagName") == "A"                 # the legacy button is an anchor; nothing assigns an href to a div/button
    assert page.errors == []


def test_other_countries_keep_the_original_single_polls_button_and_never_see_grading(pages):
    page, _browser, _server = pages
    assert not visible(page, "#nav-dropdown-polls") and not visible(page, "#polls-nav-link-country")             # world map: neither, as before
    for enter, iso in (("enterBrazilFromWorld()", "BRA"), ("enterSerbiaFromWorld()", "SRB")):
        page.evaluate(enter)
        page.wait_for_function(f"document.getElementById('polls-nav-link-country').getAttribute('href') === '/polls?country={iso}'", timeout=30000)
        assert visible(page, "#polls-nav-link-country")                                                          # the old pill button, pointing at that country's polling
        assert not visible(page, "#nav-dropdown-polls") and not visible(page, "a.poll-grading-nav-link")        # no dropdown, no Poll Grading, outside the U.S.
        assert page.inner_text("#polls-nav-link-country").strip() == "Polls"
        page.evaluate("backToWorldMap()")
        page.wait_for_function("showingWorld === true", timeout=30000)
        page.wait_for_timeout(1000)
        assert not visible(page, "#nav-dropdown-polls") and not visible(page, "#polls-nav-link-country")
    page.evaluate("enterUnitedStatesFromWorld()")                                                                # and the U.S. gets the dropdown again, with the old button gone
    page.wait_for_function("getComputedStyle(document.querySelector('#nav-dropdown-polls')).display !== 'none'", timeout=30000)
    assert not visible(page, "#polls-nav-link-country")
    assert page.errors == []


def test_the_menu_is_keyboard_operable_with_aria_escape_and_outside_close(pages):
    page, _browser, _server = pages
    page.evaluate("enterUnitedStatesFromWorld()")
    page.wait_for_timeout(4000)
    trigger = "#nav-dropdown-polls .nav-dropdown-trigger"
    assert page.get_attribute(trigger, "aria-haspopup") == "true" and page.get_attribute(trigger, "aria-expanded") == "false"
    page.focus(trigger)
    assert page.get_attribute(trigger, "aria-expanded") == "true" and visible(page, "#nav-dropdown-polls .nav-dropdown-menu")      # focus opens it, as the other menus do
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.textContent.trim()") == "Election Polls"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.textContent.trim()") == "Poll Grading"
    page.keyboard.press("Escape")
    assert not visible(page, "#nav-dropdown-polls .nav-dropdown-menu") and page.get_attribute(trigger, "aria-expanded") == "false"
    assert page.evaluate("document.activeElement === document.querySelector('#nav-dropdown-polls .nav-dropdown-trigger')")        # focus returned to the trigger
    page.click(trigger)
    assert page.evaluate("document.querySelector('#nav-dropdown-polls').classList.contains('open')")
    page.mouse.click(5, 400)                                                                      # outside click closes it
    page.wait_for_timeout(200)
    assert not page.evaluate("document.querySelector('#nav-dropdown-polls').classList.contains('open')")
    assert page.errors == []


def test_the_menu_works_by_touch_on_a_tablet_and_leads_to_both_pages(pages):
    _page, browser, server = pages
    ctx = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True, is_mobile=True)
    tablet = ctx.new_page()
    errors = []
    tablet.on("pageerror", lambda e: errors.append(str(e)))
    tablet.goto(server + "/polls")
    tablet.wait_for_selector("#nav-dropdown-polls .nav-dropdown-trigger")
    tablet.tap("#nav-dropdown-polls .nav-dropdown-trigger")
    assert tablet.evaluate("document.querySelector('#nav-dropdown-polls').classList.contains('open')")
    assert tablet.evaluate("document.querySelector('.polls-election-link').classList.contains('active')")             # on /polls the Election Polls item is the active one
    tablet.tap("#nav-dropdown-polls a.poll-grading-nav-link")
    tablet.wait_for_url("**/polls/grading")
    assert "Poll Grading" in tablet.inner_text("h1")
    assert tablet.evaluate("document.querySelector('.poll-grading-nav-link').classList.contains('active')") and tablet.evaluate("document.querySelector('#nav-dropdown-polls').classList.contains('active')")
    tablet.tap("#nav-dropdown-polls .nav-dropdown-trigger")
    tablet.tap("#nav-dropdown-polls a.polls-election-link")
    tablet.wait_for_url("**/polls")
    assert "Races With Polling Data" in tablet.inner_text("h1") and errors == []
    ctx.close()


def test_the_grading_page_renders_inside_the_normal_topbar_without_ratings(pages):
    page, _browser, server = pages
    response = page.goto(server + "/polls/grading")
    assert response.status == 200
    assert page.inner_text("h1") == "Poll Grading" and visible(page, "#nav-dropdown-polls") and visible(page, ".topbar")
    assert page.errors == []


def test_non_us_polling_pages_render_the_original_button_not_the_dropdown(pages):
    page, _browser, server = pages
    for path, iso in (("/polls?country=BRA", "BRA"), ("/polls/brazil/round1", "BRA"), ("/polls/israel", "ISR")):
        assert page.goto(server + path).status == 200
        assert visible(page, "#polls-nav-link-country") and page.get_attribute("#polls-nav-link-country", "href") == f"/polls?country={iso}", path
        assert not visible(page, "#nav-dropdown-polls"), path
    page.goto(server + "/polls")
    assert visible(page, "#nav-dropdown-polls") and not visible(page, "#polls-nav-link-country")                  # the U.S. polls page: the dropdown
    assert page.errors == []


def test_the_grading_tables_do_not_overflow_or_overlap_their_cells(pages):
    page, _browser, server = pages
    page.set_viewport_size({"width": 1440, "height": 1000})
    for path in ("/polls/grading", "/polls/grading/fte:391"):
        page.goto(server + path)
        page.wait_for_selector("table.poll-grading-table")
        bad = page.evaluate("""() => [...document.querySelectorAll('table.poll-grading-table td, table.poll-grading-table th')]
            .filter((c) => c.scrollWidth > c.clientWidth + 1).map((c) => c.textContent.trim().slice(0, 40))""")
        assert bad == [], (path, bad[:5])                                                    # no cell's text spills into its neighbour
        fits = page.evaluate("""() => [...document.querySelectorAll('.race-polling-table-wrap')].every((w) => w.scrollWidth <= w.clientWidth + 1)""")
        assert fits, path                                                                    # at desktop width the whole table fits without sideways scrolling
    assert page.errors == []


def test_the_grading_search_suggests_as_you_type_and_the_sort_dropdown_reorders(pages):
    page, _browser, server = pages
    page.goto(server + "/polls/grading")
    page.type("#pg-q", "mar", delay=60)
    page.wait_for_selector("#pg-suggest li", timeout=10000)
    names = page.evaluate("[...document.querySelectorAll('#pg-suggest li')].map((li) => li.textContent)")
    assert names and all("mar" in n.lower() for n in names) and names[0].lower().startswith("mar")      # matches contain the letters, starts-with first
    page.keyboard.press("ArrowDown")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    assert "/polls/grading/" in page.url and page.url != server + "/polls/grading"                    # choosing a suggestion opens that organization
    page.goto(server + "/polls/grading")
    with page.expect_navigation():
        page.select_option("#pg-sort", "grade_low")
    assert "sort=grade_low" in page.url
    first = page.evaluate("document.querySelector('#poll-grading-table tbody tr td:nth-child(2) strong').textContent")
    last_page = page.evaluate("[...document.querySelectorAll('#poll-grading-table tbody tr td:nth-child(2) strong')].map((s) => parseFloat(s.textContent))")
    assert last_page == sorted(last_page) and float(first) <= 2.0                                    # lowest grade first
    assert page.errors == []


def test_the_alaska_general_polls_table_has_a_column_for_every_ballot_candidate_with_dashes_for_the_unpolled(pages):
    page, _browser, server = pages
    race = page.evaluate("""async () => { const r = await fetch('/api/state/02/race/1924/polling'); return r.json(); }""")
    if not race.get("available") or not race.get("unpolled_candidates"):
        pytest.skip("local database has no Alaska Senate general polling")
    page.goto(server + "/polls/1924")
    page.wait_for_selector("table.race-polling-table tbody tr")
    headers = page.evaluate("[...document.querySelector('table.race-polling-table').querySelectorAll('thead th')].map((th) => th.textContent.trim())")       # the first table: the first-past-the-post polls
    for c in race["unpolled_candidates"]:
        assert c["name"] in headers, (c["name"], headers)
        col = headers.index(c["name"])
        cells = page.evaluate("(i) => [...document.querySelector('table.race-polling-table').querySelectorAll('tbody tr')].map((tr) => tr.children[i].textContent.trim())", col)
        assert cells and set(cells) == {"—"}, (c["name"], cells[:5])                             # a dash in every poll row, never a number
    assert page.errors == []


def test_a_polls_table_row_with_no_leader_reads_tie_and_highlights_nothing(pages):
    page, _browser, server = pages
    data = page.evaluate("async () => (await fetch('/api/state/02/race/1924/polling')).json()")
    ties = [p for p in data.get("polls", []) if len(set(round(v, 3) for v in sorted(p["responses"].values(), reverse=True)[:2])) == 1 and len(p["responses"]) >= 2]
    if not ties:
        pytest.skip("local database has no tied Alaska Senate poll")
    page.goto(server + "/polls/1924")
    page.wait_for_selector("table.race-polling-table tbody tr")
    cells = page.evaluate("""() => [...document.querySelectorAll('table.race-polling-table tbody tr')].map((tr) => {
        const last = tr.lastElementChild; return { text: last.textContent.trim(), cls: last.className, tinted: [...tr.children].filter((c) => /leader-/.test(c.className)).length }; })""")
    tie_rows = [c for c in cells if c["text"] == "Tie"]
    assert len(tie_rows) >= len(ties) and all(c["cls"] == "" and c["tinted"] == 0 for c in tie_rows)   # no leader tint anywhere in a tied row
    assert not any("+0.0" in c["text"] for c in cells)                                                    # never "Name +0.0"
    assert page.errors == []
