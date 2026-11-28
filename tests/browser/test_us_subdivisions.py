"""Only the established municipality states offer an alternate U.S. results layer."""
from tests.browser.test_subdivision_toggle import browser, open_page, race_id, TOGGLE, UNITS  # noqa: F401


def test_arkansas_keeps_municipalities_and_has_no_precinct_button(browser, server):
    page, errors = open_page(browser, f'{server}/state/05?race=159&year=2026', 75)
    try:
        assert page.locator('#subdivision-toggle [data-subdivision="PRECINCT"]').count() == 0
        assert page.evaluate(UNITS) == 75
        page.evaluate('svg.call(zoomBehavior.transform,d3.zoomIdentity.translate(120,70).scale(2))')
        camera = page.evaluate('String(d3.zoomTransform(svg.node()))')
        page.click('#subdivision-toggle [data-subdivision="MUNICIPALITY"]')
        page.wait_for_function('countyLayer.attr("data-subdivision")==="municipal"', timeout=120000)
        assert page.evaluate(UNITS) > 75
        assert page.evaluate('String(d3.zoomTransform(svg.node()))') == camera
        page.click('#subdivision-toggle [data-subdivision="COUNTY"]')
        page.wait_for_function(f'{UNITS}===75', timeout=120000)
        assert not errors
    finally:
        page.context.close()


def test_a_former_precinct_state_has_no_alternate_results_control(browser, server):
    rid = race_id(server, '48', 'SENATE')
    page, errors = open_page(browser, f'{server}/state/48?race={rid}&year=2026', 254)
    try:
        assert page.evaluate(TOGGLE) == 'none'
        page.evaluate('subdivisionMode="PRECINCT"')
        assert page.evaluate('subdivisionKind()') is None
        assert not errors
    finally:
        page.context.close()
