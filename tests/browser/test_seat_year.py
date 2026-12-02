"""The 2028 presidential maps and the sidebar Year buttons in a real browser."""
from tests.browser.test_metternich import browser as browser  # noqa: F401

YEARS = "[...document.querySelectorAll('#seat-year-buttons a')].map((b) => b.textContent.trim() + (b.classList.contains('active') ? '*' : ''))"
NATIONAL = "document.querySelectorAll('#map svg path.state-path').length > 40"


def open_map(browser, server, url, width=1440, height=860):
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(server + url, wait_until="domcontentloaded", timeout=120000)
    page.wait_for_function(NATIONAL, timeout=120000)
    page.wait_for_timeout(2500)
    return context, page, errors


def pick(page, label):
    page.evaluate("(label) => [...document.querySelectorAll('#seat-year-buttons a')].find((b) => b.textContent === label).click()", label)
    page.wait_for_timeout(8000)


def test_presidential_maps_are_plain_maps_with_a_dc_box_and_territories_in_the_primaries(browser, server):
    context, page, errors = open_map(browser, server, "/?country=USA&year=2028")
    try:
        page.wait_for_function("usElectionYear === 2028")
        assert page.evaluate("[...document.querySelectorAll('#national-office-toggle > .nav-dropdown')].filter((d) => d.getClientRects().length).map((d) => d.querySelector('.nav-dropdown-trigger').innerText.trim().replace(/\s+/g, ' '))") \
            == ["Other Election Maps ▾", "Presidential Election Maps ▾"]
        assert page.evaluate("[...document.querySelectorAll('#nav-dropdown-presidential .nav-dropdown-menu a')].map((a) => a.textContent.trim())") == ["General Election", "Democratic Primary", "Republican Primary"]
        for office, territories in (("PRES_GENERAL", 0), ("PRES_DEM_PRIMARY", 5), ("PRES_REP_PRIMARY", 5)):
            page.evaluate(f"document.querySelector('#nav-dropdown-presidential [data-office={office}]').click()")
            page.wait_for_timeout(2500)
            assert page.evaluate("document.querySelectorAll('#map path.state-path:not(.dc-inset-path):not(.territory-inset-path)').length") == 51
            if office == "PRES_GENERAL":
                page.wait_for_function("document.querySelectorAll('g.ev-map .ev-box').length === 10", timeout=30000)
                assert page.evaluate("document.querySelector('g.dc-inset') ? getComputedStyle(document.querySelector('g.dc-inset')).display : 'none'") == "none"           # the District has a box in the electoral-vote column
                assert page.evaluate("[...document.querySelectorAll('g.ev-map .ev-box')].map((b) => b.textContent.replace(/\s+/g, ' ').trim())") == ["VT3", "NH4", "MA11", "RI4", "CT7", "NJ14", "DE3", "MD10", "DC3", "HI4"]
                assert page.evaluate("document.querySelectorAll('g.ev-map .ev-row').length") == 7 and page.evaluate("document.querySelectorAll('g.ev-map .ev-district').length") == 5
                assert page.evaluate("document.querySelectorAll('g.ev-map .ev-labels text').length") == 41
            else:
                assert page.evaluate("getComputedStyle(document.querySelector('g.dc-inset')).display") != "none"
                assert page.evaluate("document.querySelectorAll('g.ev-map').length") == 0
            shown = page.evaluate("document.querySelector('g.territory-insets') && getComputedStyle(document.querySelector('g.territory-insets')).display !== 'none' ? document.querySelectorAll('g.territory-insets path').length : 0")
            assert shown == territories
            page.evaluate("document.querySelector('#map path.state-path').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
            page.wait_for_timeout(800)
            assert page.evaluate("mode") == "national" and page.evaluate("currentNationalOfficeType") == office       # nothing opens
        assert not errors
    finally:
        context.close()


def test_the_2026_menu_is_unchanged(browser, server):
    context, page, errors = open_map(browser, server, "/?year=2026&office=SENATE")
    try:
        assert page.evaluate("[...document.querySelectorAll('#national-office-toggle > .nav-dropdown')].filter((d) => d.getClientRects().length).map((d) => d.querySelector('.nav-dropdown-trigger').innerText.trim().replace(/\s+/g, ' '))")[0] == "Election Maps ▾"
        assert page.evaluate("getComputedStyle(document.getElementById('nav-dropdown-presidential')).display") == "none"
        assert not errors
    finally:
        context.close()


def test_the_senate_seats_that_were_special_in_2026_switch_between_2026_and_2028(browser, server):
    context, page, errors = open_map(browser, server, "/?year=2026&office=SENATE")
    try:
        page.evaluate("enterStateView('39', 'Ohio', 'SENATE')")
        page.wait_for_timeout(5000)
        assert page.evaluate(YEARS) == ["2026 Special*", "2028"]
        assert page.evaluate("document.getElementById('seat-year-label').textContent") == "Year: 2026 Special"
        assert page.evaluate("document.getElementById('nav-dropdown-seat-year').parentElement.id") == "topbar"      # in the top bar, beside the title
        pick(page, "2028")
        assert page.evaluate("usElectionYear") == 2028 and page.evaluate(YEARS) == ["2026 Special", "2028*"]
        assert "2028 Ohio Class III Senate Election" in page.evaluate("document.getElementById('topbar-state-name').textContent")
        pick(page, "2026 Special")
        assert page.evaluate("usElectionYear") == 2026 and "2026 Ohio Class III Special Senate Election" in page.evaluate("document.getElementById('topbar-state-name').textContent")
        page.evaluate("enterStateView('06', 'California', 'SENATE')")      # a state whose 2026 and 2028 Senate races are different seats has no Year buttons
        page.wait_for_timeout(4000)
        assert page.evaluate(YEARS) == []
        assert not errors
    finally:
        context.close()


def test_house_districts_switch_years_and_name_a_special_election_beside_the_regular_one(browser, server):
    context, page, errors = open_map(browser, server, "/?year=2026&office=HOUSE")
    try:
        page.evaluate("enterHouseView('48', 'Texas')")
        page.wait_for_timeout(6000)
        assert page.evaluate(YEARS) == ["2026*", "2028"]
        page.evaluate("document.querySelector('#district-list li')?.click()")
        page.wait_for_timeout(5000)
        assert page.evaluate(YEARS) == ["2026*", "2028"]                    # a district with only a regular election in 2026 is just "2026"
        page.evaluate("backToDistrictList()")
        page.wait_for_timeout(2500)
        page.evaluate("[...document.querySelectorAll('#district-list li')].find((l) => /District 18\\b/.test(l.textContent))?.click()")
        page.wait_for_timeout(5000)
        assert page.evaluate(YEARS) == ["2026 Regular*", "2026 Special", "2028"]
        pick(page, "2026 Special")
        assert page.evaluate("currentNationalOfficeType") == "HOUSE_SPECIAL" and page.evaluate(YEARS) == ["2026 Regular", "2026 Special*", "2028"]
        assert "Congressional District 18" in page.evaluate("document.getElementById('topbar-state-name').textContent")
        assert page.evaluate("countyLayer.selectAll('path').size() > 0 && Number(countyLayer.attr('opacity')) === 1")      # the district's map is on screen
        pick(page, "2028")
        assert page.evaluate("usElectionYear") == 2028 and page.evaluate("currentNationalOfficeType") == "HOUSE" and "2028 Texas U.S. House Election" in page.evaluate("document.getElementById('topbar-state-name').textContent")
        assert page.evaluate("countyLayer.selectAll('path').size() > 0 && Number(countyLayer.attr('opacity')) === 1")
        assert page.evaluate("selectedRaceId") is not None                                                  # its general election is open, as after a click on the district
        pick(page, "2026 Regular")
        assert page.evaluate("usElectionYear") == 2026 and page.evaluate("currentNationalOfficeType") == "HOUSE"
        page.evaluate("zoomOutToNational()")
        page.wait_for_timeout(2500)
        assert page.evaluate("document.getElementById('nav-dropdown-seat-year').classList.contains('hidden')")
        assert not errors
    finally:
        context.close()
