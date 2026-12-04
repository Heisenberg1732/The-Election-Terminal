"""New batches reach the displayed districts through the real freshness timer.

Only test-browser responses are substituted. Production results never change,
and the isolated server's lifespan is off so no live collectors are started.
"""
import copy
import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
pytestmark = pytest.mark.skipif(not CHROME.exists() or not (ROOT / "data/election.db").exists(), reason="needs Chrome and the local database")


@pytest.fixture(scope="module")
def readonly_server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--lifespan", "off", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen(url, timeout=2).close()
                break
            except OSError:
                if process.poll() is not None:
                    pytest.fail("isolated browser server exited")
                time.sleep(.2)
        else:
            pytest.fail("isolated browser server did not start")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def snapshot():
    ids = [f["id"] for f in json.loads((ROOT / "app/static/data/israel_regions.geojson").read_text(encoding="utf-8"))["features"]]
    total = 100 * len(ids)
    return {"electionDate": "2026-10-27", "pollsClose": "2026-10-01T22:00:00+02:00", "totalSeats": 120, "isFinal": False, "isLive": True,
        "electorate": 10000, "turnout": {"eligibleVoters": 10000, "votesCast": None, "disqualified": None, "validVotes": total, "localitiesReporting": None, "percentReporting": 20},
        "parties": [{"name": "Likud", "leader": "Leader A", "color": "#0038B8", "votes": total * 60 // 100, "pct": 60, "seats": None},
                    {"name": "Yashar", "leader": "Leader B", "color": "#C8102E", "votes": total * 40 // 100, "pct": 40, "seats": None}],
        "districts": [{"id": id_, "votesByParty": {"Likud": 60, "Yashar": 40}, "totalVotes": 100, "leadingParty": "Likud", "regionsReporting": 1} for id_ in ids],
        "districtCoverage": {"source": "civicAPI regional results", "asOf": "2026-10-28T03:00:00Z", "assignedShare": 1, "grain": "region"},
        "sources": {"civicapi": True, "cecSourceInfo": {"method": "civicapi"}}}


@pytest.mark.parametrize("view", ["GEOGRAPHIC", "POPULATION3D"])
def test_new_batch_updates_shading_stationary_hover_and_selected_details(readonly_server, view):
    from playwright.sync_api import sync_playwright

    state = {"data": snapshot(), "requests": 0}
    def respond(route):
        state["requests"] += 1
        route.fulfill(status=200, content_type="application/json", body=json.dumps(state["data"]))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/israel_election_results.json*", respond)
            page.goto(readonly_server)
            page.wait_for_function("typeof enterIsraelFromWorld==='function' && israelResults && israelResults.sources.civicapi")
            page.evaluate("() => { enterIsraelFromWorld(); countyColorMode='RAW'; }")
            page.locator("path.israel-region-path").first.wait_for(state="visible")
            page.locator("#zoom-in-btn").click()
            page.wait_for_timeout(300)
            if view == "POPULATION3D":                  # the flat shapes stay underneath and keep answering
                page.locator(f'#map-type-toggle button[data-map-type="{view}"]').click()
                page.wait_for_function("document.querySelector('#population3d')?.getAttribute('data-scene')", timeout=30000)
            target = page.locator("path.israel-region-path").first
            # Dispatching here leaves the pointer stationary across subsequent
            # fetches, catching tooltips that update only on another mouse move.
            target.dispatch_event("mousemove", {"pageX": 700, "pageY": 400})
            target.dispatch_event("click", {"pageX": 700, "pageY": 400})
            selected = page.evaluate("document.getElementById('israel-region-detail').dataset.israelDistrictId")
            transform = page.evaluate("zoomLayer.attr('transform')")
            assert page.evaluate("hoveredCountyFips") == selected
            updated = copy.deepcopy(state["data"])
            district = next(d for d in updated["districts"] if d["id"] == selected)
            district.update(votesByParty={"Likud": 60, "Yashar": 240}, totalVotes=300, leadingParty="Yashar", regionsReporting=2)
            updated["parties"][1]["votes"] += 200
            new_total = updated["turnout"]["validVotes"] + 200
            for party in updated["parties"]:
                party["pct"] = party["votes"] / new_total * 100
            updated["turnout"].update(validVotes=new_total, percentReporting=30)
            updated["districtCoverage"]["asOf"] = "2026-10-28T03:02:00Z"
            state["data"] = updated
            requests_before = state["requests"]
            # Exercise the same timer and fetch/cache path as production, with
            # only its waiting interval shortened; do not call the renderer.
            page.evaluate("() => { VOLATILE_JSON_TTL_MS=0; FRESHNESS_POLL_MS=100; freshnessLastCheck=0; }")
            page.wait_for_function("tooltip.textContent.includes('240') && tooltip.textContent.includes('2 reporting regions')", timeout=10000)
            page.wait_for_function("document.getElementById('israel-region-detail').textContent.includes('240')")
            page.wait_for_function("""({id,view}) => {
                const shape = israelLayer.selectChildren('path').filter(d=>d.id===id);
                let fill = shape.attr('fill');
                if (view==='POPULATION3D') {            // the pillar standing for that shape has taken the colour too
                  const unit = JSON.parse(document.querySelector('#population3d').getAttribute('data-scene')).units[shape.attr('data-p3d')];
                  if (!unit) return false;
                  fill = unit[0];
                }
                return d3.color(fill).formatHex().toLowerCase()==='#c8102e';
            }""", arg={"id": selected, "view": view})  # allow the existing 600ms colour transition
            assert page.evaluate("zoomLayer.attr('transform')") == transform
            assert page.evaluate("israelResults.turnout.validVotes") == new_total
            assert state["requests"] > requests_before
            # Other districts retain their own returns, irrespective of the
            # national leader/total; geographic placement is not inferred.
            assert page.evaluate("id => israelResults.districts.filter(d=>d.id!==id).every(d=>d.totalVotes===100 && d.leadingParty==='Likud')", selected)
            assert not errors
        finally:
            browser.close()


def test_reported_progress_uses_feed_percentage_and_rounds_without_restyling(readonly_server):
    from playwright.sync_api import sync_playwright

    data = snapshot()
    data["turnout"]["percentReporting"] = 93.16
    # A projection's rounded remaining-vote estimate must not replace the
    # source's explicitly reported progress on the results bar.
    data["projection"] = {"state": "UNCALLED", "remainingEstimate": 200}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, reduced_motion="reduce")
            page.route("**/israel_election_results.json*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(data)))
            page.goto(readonly_server)
            page.wait_for_function("typeof enterIsraelFromWorld==='function' && israelResults && israelResults.sources.civicapi")
            page.evaluate("enterIsraelFromWorld()")
            label = page.locator("#israel-candidate-list .reporting").first
            assert label.inner_text() == "93.16% reporting"
            fill = page.locator("#israel-candidate-list .reporting-bar-fill").first
            assert float(fill.evaluate("el => el.style.width").removesuffix("%")) == pytest.approx(93.16)
            assert page.evaluate("israelResults.turnout.validVotes") == data["turnout"]["validVotes"]
        finally:
            browser.close()
