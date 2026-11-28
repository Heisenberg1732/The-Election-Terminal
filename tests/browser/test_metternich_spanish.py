"""The user's exact request must open real Spain polling, with no paid AI call."""
from tests.browser.test_metternich import browser as browser,page as page,open_panel,command


def assert_spain_data(page):
    page.wait_for_url('**/polls/spain',timeout=45000)
    page.locator('#race-polling-table-wrap tbody tr').first.wait_for(state='visible',timeout=45000)
    assert 'Spain' in page.locator('h1').inner_text()
    assert page.locator('#race-polling-table-wrap tbody tr').count()>0


def test_exact_typed_spanish_request_replaces_us_state_context_with_poll_table(page):
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.evaluate('MetternichNavigation.navigate("/state/48?office=GOVERNOR&year=2026")')
    page.wait_for_function('currentStateFips === "48"')
    open_panel(page)
    page.locator('#metternich-spoken').uncheck()
    command(page,'Matter Nick, pull up the polling for the 2026 Spanish elections')
    assert_spain_data(page)
    assert not errors


def test_exact_voice_request_with_face_panel_closed_opens_real_spanish_polls(page):
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    open_panel(page)
    page.locator('#metternich-spoken').uncheck()
    page.locator('#metternich-listen').click()
    page.wait_for_function('window.micStarts>0')
    page.locator('#metternich-close').click()
    page.clock.install()
    page.evaluate('fakeRecognition.emit("Matter Nick, pull up the polling for the 2026 Spanish elections")')
    page.clock.fast_forward(4100)
    assert_spain_data(page)
    assert not errors


def test_spanish_polls_can_open_from_a_non_map_page(page,server):
    page.goto(server+'/faq',wait_until='domcontentloaded')
    open_panel(page)
    page.locator('#metternich-spoken').uncheck()
    command(page,'Assistant, show me the 2026 Spanish polls')
    assert_spain_data(page)
