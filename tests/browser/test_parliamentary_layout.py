# ruff: noqa: F811
"""Election-wide summaries survive constituency selection in every UI family."""
import json
from pathlib import Path

import pytest

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "app/static/data"
OUT = ROOT / "output/audits/parliamentary_ui_2026-11-13"

# name, entry, office selector, summary, year
CASES = []
for country in ("Hungary", "Thailand", "Nepal", "Malta", "Denmark", "Faroe", "Japan",
                "Barbados", "Sweden", "Russia", "Morocco", "Antigua", "Kazakhstan", "Latvia", "Israel"):
    prefix = country.lower()
    CASES.append((country, f"enter{country}FromWorld()", f"#{prefix}-office-toggle button", f"#{prefix}-candidate-list", 2026))
CASES += [
    ("New Zealand", "enterNzFromWorld()", None, "#nz-party-vote-summary", 2026),
    ("Bulgaria assembly", "enterBulgariaFromWorld()", '#bulgaria-office-toggle button[data-office="ASSEMBLY"]', "#bulgaria-candidate-list", 2026),
    ("Serbia assembly", "enterSerbiaFromWorld()", '#serbia-office-toggle button[data-office="ASSEMBLY"]', "#serbia-candidate-list", 2026),
    ("UK by-elections", "enterUkFromWorld()", '#uk-office-toggle button[data-office="PARLIAMENTARY_BY_ELECTIONS"]', "#uk-candidate-list", 2026),
    ("Scotland", "enterUkFromWorld()", '#uk-office-toggle button[data-office="SCOTTISH_PARLIAMENT"]', "#scotland-candidate-list", 2026),
    ("Senedd", "enterUkFromWorld()", '#uk-office-toggle button[data-office="SENEDD"]', "#senedd-candidate-list", 2026),
    ("Spain Congress", "enterSpainFromWorld()", '#spain-office-toggle button[data-office="CONGRESS"]', "#spain-candidate-list", 2026),
    ("Spain Senate", "enterSpainFromWorld()", '#spain-office-toggle button[data-office="SENATE"]', "#spain-candidate-list", 2026),
    ("El Salvador assembly", "enterElsalvadorFromWorld()", '#elsalvador-office-toggle button[data-office="LEGISLATIVE"]', "#elsalvador-candidate-list", 2027),
]
CASES.append(("Angola", "enterAngolaFromWorld()", None, "#angola-candidate-list", 2027))
CASES += [(f"Nigeria {label}", "enterNigeriaFromWorld()", f'#nigeria-office-toggle button[data-office="{office}"]', "#nigeria-chamber-candidate-list", 2027)
          for label, office in (("Senate", "SENATE"), ("House", "HOUSE"))]
for country in ("Italy", "Poland", "Estonia", "Slovakia", "Andorra", "Switzerland"):
    prefix = country.lower()
    CASES.append((country, f"enter{country}FromWorld()", None, f"#{prefix}-candidate-list", 2027))
for code, name in (("SA", "South Australia"), ("VIC", "Victoria")):
    entry = f"enterAustraliaFromWorld();await fetchAustraliaStatesGeojson();enterAustraliaElection('{code}')"
    CASES.append((name, entry, None, "#australia-candidate-list", 2026))
for code, name in (("british_columbia", "British Columbia"), ("quebec", "Quebec")):
    entry = f"enterCanadaFromWorld();enterCanadaProvinceRidings('{code}')"
    CASES.append((name, entry, None, "#canada-province-summary", 2026))
for state in ("DE1", "DEE", "DEB", "DE8", "DE3"):
    entry = f"await fetchGermanyGeojson();enterGermanyFromWorld();enterGermanyStateConstituencies('{state}')"
    CASES.append((f"Germany {state}", entry, None, "#germany-candidate-list", 2026))
for event in json.loads((DATA / "legislative_manifest.json").read_bytes())["events"]:
    CASES.append((event["key"], f"enterLegislativeShell('{event['key']}')", None, "#legislative-candidate-list", event["worldYear"]))
for event in json.loads((DATA / "combined_manifest.json").read_bytes())["events"]:
    for office in event["offices"]:
        if office["kind"] == "legislative":
            CASES.append((f"{event['key']} {office['id'].lower()}", f"enterCombinedShell('{event['key']}')", f'#combined-office-toggle button[data-office="{office["id"]}"]', "#combined-candidate-list", 2027))

CLICKABLE_PATHS = '''() => [...document.querySelectorAll('#map svg.app-svg path')].filter(el=>
  el.__data__ && el.__on?.some(handler=>handler.type==='click') && el.getClientRects().length
  && el.getBoundingClientRect().width>2 && el.getBoundingClientRect().height>2)
  .sort((a,b)=>{const x=a.getBoundingClientRect(),y=b.getBoundingClientRect();return y.width*y.height-x.width*x.height;})'''

# Only these overview selections have a connected, meaningful child-result tier.
# The remaining audited views must keep their current map when opening a card.
CHILD_MAP_CASES = {"Hungary", "Denmark", "Sweden", "Morocco", "Latvia", "Bulgaria assembly"}
# A constituency whose smaller map opens puts its own results in the right sidebar in place of the national ones (a Hungarian seat with no usable child map keeps the left card).
CONSTITUENCY_RIGHT_CASES = {"Hungary", "Denmark", "Sweden", "Latvia", "Bulgaria assembly"}
MAP_GEOMETRY = '''() => ({
  zoom: [svg.node().__zoom?.x, svg.node().__zoom?.y, svg.node().__zoom?.k],
  paths: [...document.querySelectorAll('#map svg.app-svg path')]
    .filter(el=>el.__on?.some(h=>h.type==='click') && el.getClientRects().length && el.getBoundingClientRect().width>2 && el.getBoundingClientRect().height>2)
    .map(el=>[el.__data__?.id, el.getAttribute('d'), el.parentElement.getAttribute('transform')])
})'''


def angola_final_count():
    import tempfile
    from datetime import timedelta

    from tests import test_angola as angola

    data = angola._skeleton()
    with tempfile.TemporaryDirectory() as state:
        assert angola.build.apply_count(data, angola._count(), angola.SCHEDULE, angola.CLOSE + timedelta(hours=9), state_dir=Path(state))
    return json.dumps(data)


@pytest.fixture(scope="module")
def parliament_context(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    yield context
    context.close()


@pytest.mark.parametrize("name,entry,office,summary,year", CASES, ids=[case[0] for case in CASES])
def test_parliamentary_summary_stays_on_the_right_after_map_selection(parliament_context, readonly_server, name, entry, office, summary, year):
    report = {"name": name, "year": year, "entry": entry}
    try:
        page = parliament_context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        if name == "Angola":                          # no admitted ballot yet: a made-up final count, so there are rows to check
            body = angola_final_count()
            page.route("**/angola_election_results.json*", lambda route: route.fulfill(status=200, content_type="application/json", body=body))
        page.goto(readonly_server + f"/?year={year}", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("async()=>{" + entry + ";}")
        if office:
            button = page.locator(office).first
            button.wait_for(state="visible")
            if "active" not in (button.get_attribute("class") or "").split():
                button.click()
        page.wait_for_function('selector=>{const el=document.querySelector(selector);return el && el.querySelectorAll(".candidate-row").length>0;}', arg=summary, timeout=45000)
        if name == "Spain Senate":
            page.wait_for_function('spainLayer.selectAll("path.spain-province-path").size()>0 && spainLayer.selectAll("path.spain-province-path").data().every(d=>d.properties.provinceId)')
        page.wait_for_timeout(300)
        report["overview"] = page.locator(summary).inner_text()[:350]
        presentation = page.locator(summary).evaluate('''panel => ({
          projection: panel.dataset.parliamentProjection,
          emptyPortraits: [...panel.querySelectorAll('.candidate-row')].filter(row =>
            row.firstElementChild?.tagName === 'SPAN' && !row.firstElementChild.querySelector('img.candidate-photo, .referendum-icon')).length,
          metadata: [...panel.querySelectorAll('.hint')].filter(hint => hint.getClientRects().length)
            .map(hint => hint.textContent).filter(text => /turnout|registered voters|single.mandate|gender.corrective|fixed\\s*\\+|leveling/i.test(text))
        })''')
        assert presentation["projection"] in {"FINAL", "TIED", "PROJECTED", "PENDING", "UPCOMING", "BY_ELECTIONS"}, presentation
        assert presentation["emptyPortraits"] == 0, presentation
        assert presentation["metadata"] == [], presentation
        if presentation["projection"] in {"FINAL", "TIED", "PENDING", "PROJECTED"}:
            assert page.locator(summary).evaluate('''panel => [...panel.querySelectorAll('.candidate-row')]
              .filter(row => row.parentElement === panel || (row.parentElement.classList.contains('candidate-list-scroll') && row.parentElement.parentElement === panel))
              .every(row => row.querySelector('.parl-votes .parl-line'))'''), name
        report["presentation"] = presentation
        heading = page.locator(summary + " h3, " + summary + " h4").first.inner_text()
        report["heading"] = heading
        assert page.locator(summary + " [data-australia-district]").count() == 0
        assert "Timeline" not in page.locator(summary).inner_text()
        page.wait_for_function("() => (" + CLICKABLE_PATHS + ")().length>0", timeout=45000)
        before_geometry = page.evaluate(MAP_GEOMETRY)
        report["clicked"] = page.evaluate('''() => {
          const paths=(''' + CLICKABLE_PATHS + ''')();
          const path=paths[0],data=path.__data__,bounds=path.getBoundingClientRect();
          path.dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:bounds.left+bounds.width/2,clientY:bounds.top+bounds.height/2}));
          return data.properties?.name || data.id || null;
        }''')
        page.wait_for_timeout(900)
        report["after"] = page.locator(summary).inner_text()[:350]
        report["rows_after"] = page.locator(summary + " .candidate-row").count()
        report["errors"] = errors
        assert report["rows_after"] > 0, report
        if name not in CHILD_MAP_CASES:
            assert page.evaluate(MAP_GEOMETRY) == before_geometry, f"{name}: leaf selection changed the map"
        right_heading = page.locator(summary + " h3, " + summary + " h4").first.inner_text()
        assert right_heading == heading or (name in CONSTITUENCY_RIGHT_CASES and right_heading.upper().endswith(("RESULTS", "RESULTS (VOTES)", "CONSTITUENCY"))), report
        assert page.locator(summary + " .russia-constituency-card").count() == 0
        report["left_details"] = page.locator('#race-selector [id$="-detail"]:visible').all_inner_texts()
        from tests.browser.test_local_results_card import LOCAL_CARD_OVERFLOWS
        assert page.evaluate(LOCAL_CARD_OVERFLOWS) == [], report
        for selector in ('#map-type-toggle', '#color-mode-toggle'):
            control = page.locator(selector)
            if control.is_visible():
                assert control.evaluate('(el)=>Boolean(el.closest("#county-panel"))')
        assert not errors, report
        report["passed"] = True
    except Exception as error:
        report["passed"] = False
        report["failure"] = str(error)[:1000]
        raise
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        filename = "".join(char if char.isalnum() else "_" for char in name)
        (OUT / (filename + ".json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
        page.close()


@pytest.mark.parametrize("country,selector,territory", [
    ("Hungary", ".hungary-municipality-path", None),
    ("Denmark", ".denmark-opstillingskreds-path", None),
    ("Sweden", ".sweden-precinct-path", None),
    ("Denmark", ".denmark-greenland-kommune-path", "GRL"),
])
def test_constituency_results_stay_on_the_right_and_only_a_selected_child_opens_on_the_left(parliament_context, readonly_server, country, selector, territory):
    """A constituency that opens a smaller map keeps its own results in the right sidebar, laid out like the national results; its left card stays empty until a child is selected."""
    page = parliament_context.new_page()
    prefix = country.lower()
    summary = f"#{prefix}-candidate-list"
    detail = f"#{prefix}-" + {"hungary": "constituency", "denmark": "district", "sweden": "valkrets"}[prefix] + "-detail"
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate(f"enter{country}FromWorld()")
        page.locator(f"#{prefix}-office-toggle button").first.click()
        page.wait_for_function('selector=>document.querySelector(selector)?.querySelectorAll(".candidate-row").length>0', arg=summary)
        national_heading = page.locator(summary + " h3").first.inner_text()
        if territory:
            page.evaluate("enterDenmarkOverseasDetail('GRL')")
        elif country == "Hungary":
            # A reconciled seat whose child geometries do not cross seats.
            page.evaluate("enterHungaryConstituencyDetail('HU-02-03')")
        else:
            page.wait_for_function("() => (" + CLICKABLE_PATHS + ")().length>0")
            page.evaluate("() => (" + CLICKABLE_PATHS + ")()[0].dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        page.wait_for_function('args=>{const h=document.querySelector(args[0]+" h3");return !!h && h.innerText!==args[1] && !!document.querySelector(args[0]+" .candidate-row")}', arg=[summary, national_heading])
        constituency_heading = page.locator(summary + " h3").first.inner_text()
        assert page.locator(summary + " .candidate-row").count() > 0            # the constituency's own results, on the right
        assert page.locator(summary + " .parl-votes").count() > 0               # in the national results' row layout
        assert page.locator(detail).inner_text().strip() == ""                   # nothing on the left yet
        page.locator(selector).first.wait_for(state="attached", timeout=45000)
        page.locator(selector).first.dispatch_event("click")
        page.wait_for_function('selector=>document.querySelectorAll(selector+" .left-results-card .candidate-row").length>0', arg=detail)
        assert page.locator(summary + " h3").first.inner_text() == constituency_heading
        assert page.locator(summary + " .candidate-row").count() > 0
        if page.locator(selector).count() > 1:
            first_name = page.locator(detail + " h4").text_content()
            page.locator(selector).nth(1).dispatch_event("click")
            page.wait_for_function('args=>document.querySelector(args[0]+" h4").textContent!==args[1]', arg=[detail, first_name])
            assert page.locator(detail + " .left-results-card").count() == 1
            assert page.locator(summary + " h3").first.inner_text() == constituency_heading
    finally:
        page.close()


def test_uk_by_election_candidates_stay_in_the_constituency_card(parliament_context, readonly_server):
    page = parliament_context.new_page()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("enterUkFromWorld()")
        page.locator('#uk-office-toggle button[data-office="PARLIAMENTARY_BY_ELECTIONS"]').click()
        page.wait_for_function('ukLayer.selectAll("path").size()>600')
        page.evaluate('''() => {
          const path=ukLayer.selectAll('path').filter(d=>UK_BYELECTIONS[d.id] && (!UK_BYELECTIONS[d.id].pending || UK_BYELECTIONS[d.id].declared)).node();
          path.dispatchEvent(new MouseEvent('click',{bubbles:true}));
        }''')
        page.wait_for_function('document.querySelectorAll("#uk-constituency-detail .candidate-row").length>0')
        assert "UK PARTY LEADERS" in page.locator("#uk-candidate-list").inner_text()
        assert "100% reporting" in page.locator("#uk-constituency-detail").inner_text()
    finally:
        page.close()


def test_danish_faroe_constituency_keeps_the_national_summary(parliament_context, readonly_server):
    page = parliament_context.new_page()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("enterDenmarkFromWorld()")
        page.locator("#denmark-office-toggle button").click()
        page.wait_for_function('document.querySelectorAll("#denmark-candidate-list .candidate-row").length>0')
        page.evaluate("enterDenmarkOverseasDetail('FRO')")
        page.wait_for_function('document.querySelectorAll("#denmark-district-detail .candidate-row").length>0')
        assert "NATIONAL RESULTS" in page.locator("#denmark-candidate-list").inner_text()
        assert page.locator("#denmark-district-detail .left-results-card").count() == 1
    finally:
        page.close()


@pytest.mark.parametrize("entry,office,toggle,summary,ready", [
    ("enterJapanFromWorld()", "#japan-office-toggle button", '#japan-map-toggle button[data-granularity="CONSTITUENCIES"]',
     "#japan-candidate-list", 'japanGranularity==="CONSTITUENCIES" && japanLayer.selectAll("path").size()>200'),
    ("enterUkFromWorld()", '#uk-office-toggle button[data-office="SCOTTISH_PARLIAMENT"]', '#scotland-map-toggle button[data-granularity="REGIONS"]',
     "#scotland-candidate-list", 'scotlandGranularity==="REGIONS" && scotlandLayer.selectAll("path").size()>=8'),
    ("enterNzFromWorld()", None, '#nz-map-toggle button[data-granularity="MAORI"]',
     "#nz-party-vote-summary", 'nzGranularity==="MAORI" && nzLayer.selectAll("path").size()>=7'),
])
def test_alternative_electoral_geographies_keep_the_overview(parliament_context, readonly_server, entry, office, toggle, summary, ready):
    page = parliament_context.new_page()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate(entry)
        if office:
            page.locator(office).click()
        page.wait_for_function('selector=>document.querySelector(selector)?.querySelectorAll(".candidate-row").length>0', arg=summary)
        heading = page.locator(summary + " h3").first.inner_text()
        page.locator(toggle).click()
        page.wait_for_function(ready, timeout=45000)
        page.evaluate("() => (" + CLICKABLE_PATHS + ")()[0].dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        page.wait_for_timeout(600)
        assert page.locator(summary + " h3").first.inner_text() == heading
        assert page.locator(summary + " .candidate-row").count() > 0
    finally:
        page.close()


@pytest.mark.parametrize("leave_country", [False, True])
def test_kazakhstan_late_silhouette_preserves_the_current_view(parliament_context, readonly_server, leave_country):
    page = parliament_context.new_page()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("""async () => {
            const country = await fetchKazakhstanCountryGeojson();
            await fetchKazakhstanGeojson();
            fetchKazakhstanCountryGeojson = () => new Promise(resolve => {
                window.releaseKazakhstanSilhouette = () => resolve(country);
            });
            enterKazakhstanFromWorld();
        }""")
        page.locator('#kazakhstan-office-toggle button[data-office="KURULTAI"]').click()
        page.locator("path.kazakhstan-region-path").first.wait_for(state="visible")
        if leave_country:
            page.evaluate("backToWorldMap()")
            page.wait_for_function("showingWorld")
        page.evaluate("releaseKazakhstanSilhouette()")
        page.wait_for_timeout(200)
        assert page.locator("path.kazakhstan-country-silhouette").count() == 0
        if leave_country:
            assert page.evaluate('showingWorld && getComputedStyle(kazakhstanLayer.node()).display === "none"')
        else:
            assert page.locator("path.kazakhstan-region-path").count() >= 20
            assert page.locator("#kazakhstan-candidate-list .candidate-row").count() > 0
    finally:
        page.close()


def test_russia_unmapped_constituency_chooser_keeps_the_national_overview(parliament_context, readonly_server):
    page = parliament_context.new_page()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("enterRussiaFromWorld()")
        page.locator("#russia-office-toggle button").first.click()
        summary = page.locator("#russia-candidate-list")
        summary.locator(".candidate-row").first.wait_for()
        heading = summary.locator("h3").first.text_content()
        page.evaluate('renderRussiaDisputedTerritoryList("Crimea")')
        detail = page.locator("#russia-region-detail")
        count = detail.locator("[data-russia-disputed-district]").count()
        assert count > 0
        detail.locator("[data-russia-disputed-district]").first.click()
        assert detail.locator(".candidate-row").count() > 0
        assert summary.locator("h3").first.text_content() == heading
        detail.get_by_role("button", name="Back to constituency list", exact=True).click()
        assert detail.locator("[data-russia-disputed-district]").count() == count
        assert summary.locator("h3").first.text_content() == heading
    finally:
        page.close()


def test_unreconciled_hungarian_children_fall_back_to_constituency_card(parliament_context, readonly_server):
    page = parliament_context.new_page()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("enterHungaryFromWorld()")
        page.locator("#hungary-office-toggle button").click()
        page.wait_for_function('hungaryLayer.selectAll("path.hungary-constituency-path").size()===106')
        page.wait_for_timeout(250)
        before = page.evaluate(MAP_GEOMETRY)
        # This seat has no assigned child rows under the source's current join.
        page.evaluate("enterHungaryConstituencyDetail('HU-01-03')")
        page.wait_for_function('document.querySelectorAll("#hungary-constituency-detail .candidate-row").length>0')
        assert page.evaluate(MAP_GEOMETRY) == before
        assert page.locator("path.hungary-municipality-path").count() == 0
        assert page.evaluate('hungaryView === "constituencies"')
    finally:
        page.close()


@pytest.mark.parametrize("country", ["Uk", "Hungary", "Thailand", "Nepal", "Malta", "Denmark", "Faroe", "Japan", "Barbados", "Sweden", "Russia", "Morocco", "Antigua"])
def test_delayed_silhouette_cannot_replace_the_parliamentary_map(parliament_context, readonly_server, country):
    page = parliament_context.new_page()
    prefix = country.lower()
    try:
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate('''async country => {
          const world = await fetchWorldDetailedGeojson();
          window.delayedSilhouettes = [];
          fetchWorldDetailedGeojson = () => new Promise(resolve => delayedSilhouettes.push(() => resolve(world)));
          window['enter' + country + 'FromWorld']();
        }''', country)
        page.locator(f"#{prefix}-office-toggle button").first.click()
        page.wait_for_function("() => (" + CLICKABLE_PATHS + ")().length>1", timeout=45000)
        page.evaluate("delayedSilhouettes.forEach(release => release())")
        page.wait_for_timeout(250)
        assert page.locator(f"path.{prefix}-country-silhouette").count() == 0
        assert page.evaluate("() => (" + CLICKABLE_PATHS + ")().length") > 1
    finally:
        page.close()


def test_live_uk_leaf_refreshes_its_card_without_replacing_scotland(parliament_context, readonly_server):
    page = parliament_context.new_page()
    # Browser-only source fixture: production result files are untouched.
    source = {
        "declared": True, "sopnPublished": True, "candidatesLocked": True,
        "turnout": 100, "turnoutPct": 50, "totalElectorate": 200,
        "sourceUrl": "https://example.test/fixture",
        "candidates": [
            {"name": "Fixture A", "party": "Labour Party", "votes": 60, "elected": True},
            {"name": "Fixture B", "party": "Conservative and Unionist Party", "votes": 40, "elected": False},
        ],
    }
    try:
        page.route("**/static/data/uk_holborn_stpancras.json*", lambda route: route.fulfill(json=source))
        page.goto(readonly_server + "/?year=2026", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate("enterUkFromWorld()")
        page.locator('#uk-office-toggle button[data-office="PARLIAMENTARY_BY_ELECTIONS"]').click()
        page.wait_for_function('ukLayer.selectAll("path.uk-constituency-path").size()>600')
        page.evaluate("enterUkConstituencyDetail('E14001290')")
        page.wait_for_function('document.querySelector("#uk-constituency-detail").textContent.includes("Fixture A")')
        page.evaluate('svg.call(zoomBehavior.transform,d3.zoomIdentity.translate(-30,-20).scale(1.3))')
        before = page.evaluate(MAP_GEOMETRY)
        source["candidates"][0]["votes"] = 75
        page.evaluate("pollUkHolbornStPancrasResult()")
        page.wait_for_function('ukHolbornStPancrasResult.candidates[0].votes===75')
        page.wait_for_function('document.querySelector("#uk-constituency-detail").textContent.includes("75")')
        assert page.evaluate(MAP_GEOMETRY) == before
        page.locator('#uk-office-toggle button[data-office="SCOTTISH_PARLIAMENT"]').click()
        page.wait_for_function('scotlandLayer.selectAll("path").size()>=73')
        page.wait_for_timeout(250)
        scotland = page.evaluate(MAP_GEOMETRY)
        source["candidates"][0]["votes"] = 76
        page.evaluate("pollUkHolbornStPancrasResult()")
        page.wait_for_function('ukHolbornStPancrasResult.candidates[0].votes===76')
        assert page.evaluate(MAP_GEOMETRY) == scotland
        assert page.evaluate('getComputedStyle(ukLayer.node()).display==="none"')
        page.locator('#uk-office-toggle button[data-office="PARLIAMENTARY_BY_ELECTIONS"]').click()
        page.wait_for_function('ukLayer.selectAll("path.uk-constituency-path").size()>600')
        page.evaluate("enterUkConstituencyDetail('E14001290')")
        page.wait_for_function('document.querySelector("#uk-constituency-detail").textContent.includes("Fixture A")')
        page.evaluate('''() => {
          const path=ukLayer.selectAll("path").filter(d=>!UK_BYELECTIONS[d.id]).node();
          path.dispatchEvent(new MouseEvent("click",{bubbles:true}));
        }''')
        other_name = page.locator("#uk-constituency-detail h4").text_content()
        source["candidates"][0]["votes"] = 77
        page.evaluate("pollUkHolbornStPancrasResult()")
        page.wait_for_function('ukHolbornStPancrasResult.candidates[0].votes===77')
        page.wait_for_timeout(150)
        assert page.locator("#uk-constituency-detail h4").text_content() == other_name
    finally:
        page.close()
