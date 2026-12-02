"""The territories on the Governor maps, in a real browser: only the territories that elect a governor that cycle, treated like states (coloured, hoverable, clickable into their subdivisions)."""
from tests.browser.test_metternich import browser as browser  # noqa: F401

INSETS = "[...document.querySelectorAll('g.territory-insets path')].map((p) => p.__data__.properties.name)"
NATIONAL = "document.querySelectorAll('#map svg path.state-path').length > 40"


def open_map(browser, server, url):
    context = browser.new_context(viewport={"width": 1440, "height": 860})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(server + url, wait_until="domcontentloaded", timeout=120000)
    page.wait_for_function(NATIONAL, timeout=120000)
    return context, page, errors


def test_the_2026_governor_map_has_guam_the_virgin_islands_and_the_northern_marianas(browser, server):
    context, page, errors = open_map(browser, server, "/?year=2026&office=GOVERNOR")
    try:
        page.wait_for_function("document.querySelectorAll('g.territory-insets path').length === 3", timeout=60000)
        assert page.evaluate(INSETS) == ["Guam", "U.S. Virgin Islands", "Northern Mariana Islands"]      # Puerto Rico and American Samoa have no governor election in 2026
        fills = page.evaluate("[...document.querySelectorAll('g.territory-insets path')].map((p) => p.getAttribute('fill'))")
        assert len(set(fills)) == 3 and "#FF8C00" not in fills                                          # coloured by the states' own rules (a called flip, a called hold, a live count), not the "upcoming" orange
        page.evaluate("document.querySelector('g.territory-insets path').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
        page.wait_for_function("mode === 'state' && currentStateFips === '66' && document.querySelectorAll('#map path.county-path').length === 19", timeout=60000)
        assert "Guam" in page.evaluate("document.getElementById('topbar-state-name').textContent")
        assert not errors
    finally:
        context.close()


def test_the_2028_governor_map_has_puerto_rico_and_american_samoa(browser, server):
    context, page, errors = open_map(browser, server, "/?country=USA&year=2028&view=GOVERNOR")
    try:
        page.wait_for_function("document.querySelectorAll('g.territory-insets path').length === 2", timeout=60000)
        assert page.evaluate(INSETS) == ["Puerto Rico", "American Samoa"]
        assert not errors
    finally:
        context.close()


def test_the_other_2026_maps_have_no_territory_boxes(browser, server):
    context, page, errors = open_map(browser, server, "/?year=2026&office=SENATE")
    try:
        page.wait_for_timeout(3000)
        assert page.evaluate("document.querySelector('g.territory-insets') ? getComputedStyle(document.querySelector('g.territory-insets')).display : 'none'") == "none"
        assert not errors
    finally:
        context.close()
