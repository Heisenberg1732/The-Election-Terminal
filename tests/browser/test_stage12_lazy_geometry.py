"""Stage 12 of CODEBASE_AUDIT.md (A21): heavyweight country-detail geometry is not fetched until that country's election is opened, and the world map still gets the colour it
needs from the small results file. Real browser, request log."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


def test_australian_district_geometry_loads_only_when_an_election_is_opened(server):
    from playwright.sync_api import sync_playwright

    requests = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: requests.append(r.url))
        page.goto(server + "/")
        page.wait_for_function("typeof enterAustraliaFromWorld === 'function' && showingWorld === true", timeout=60000)
        page.wait_for_timeout(5000)

        districts = [u for u in requests if "australia_" in u and "_districts.geojson" in u]
        results = [u for u in requests if "australia_" in u and "_election_results.json" in u]
        assert districts == [], districts                                               # no district boundaries on the world map
        assert len(results) >= 2                                                         # the small results files that colour Australia are still loaded
        assert page.evaluate("typeof australiaWorldMapColor === 'function' && australiaWorldMapColor().length > 0")

        page.evaluate("enterAustraliaFromWorld()")
        page.wait_for_timeout(3000)
        assert [u for u in requests if "_districts.geojson" in u and "australia_" in u] == []        # the states map needs results only

        page.evaluate("enterAustraliaElection('SA')")
        page.wait_for_function("australiaView === 'election' && document.querySelectorAll('#map svg path').length > 20", timeout=30000)
        sa = [u for u in requests if "australia_sa_districts.geojson" in u]
        assert len(sa) == 1, sa                                                          # fetched once, when SA was opened
        assert page.evaluate("australiaElectionCache.SA.geojson.features.length") > 20
        assert [e for e in errors if "geojson" in e.lower()] == [], errors

        page.evaluate("enterAustraliaElection('SA')")                                    # re-entering reuses the cached geometry
        page.wait_for_timeout(1500)
        assert len([u for u in requests if "australia_sa_districts.geojson" in u]) == 1
        browser.close()


def test_bounded_caches_behave_like_plain_objects_and_stay_within_their_ceiling(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server + "/")
        page.wait_for_function("typeof boundedCache === 'function' && showingWorld === true", timeout=60000)
        result = page.evaluate("""() => {
            const c = boundedCache(3);
            c['12'] = 'a'; c['48'] = 'b'; c['06'] = 'c';                       // keys that look like integers must keep insertion order, not be re-sorted numerically
            const order1 = Object.keys(c);
            const hit = c['12'];                                               // reading makes 12 the most recently used
            c['99'] = 'd';                                                     // over the ceiling: the least recently used (48) goes
            const order2 = Object.keys(c);
            delete c['06'];
            return { order1, hit, order2, has48: '48' in c, has12: '12' in c, missing: c['nope'], afterDelete: Object.keys(c), truthy: !!c['12'], undefinedForEvicted: c['48'] === undefined };
        }""")
        assert result["order1"] == ["12", "48", "06"] and result["hit"] == "a"
        assert result["order2"] == ["06", "12", "99"] and result["has48"] is False and result["has12"] is True
        assert result["missing"] is None                                              # a missing key reads as undefined, like a plain object
        assert result["afterDelete"] == ["12", "99"] and result["undefinedForEvicted"] is True

        counts = page.evaluate("""async () => {
            for (const f of ['01','04','05','06','08','09','12','13','17','18']) await fetchAndCacheRaces(f);
            for (const f of ['06','48','12','36','42','39','17','26','37','13']) await fetchDistricts(f, 'HOUSE');
            return { districts: Object.keys(districtGeojsonCache).length, races: Object.keys(racesCache).length };
        }""")
        assert counts["districts"] <= 8 and counts["races"] == 10                    # the large district lists are capped; the small race lists were all kept
        again = page.evaluate("async () => { const g = await fetchDistricts('06', 'HOUSE'); return g.features.length; }")
        assert again > 40                                                             # an evicted entry is simply fetched again
        assert [e for e in errors] == [], errors
        browser.close()


def test_repeated_country_and_back_transitions_keep_dom_and_listener_counts_stable(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server + "/")
        page.wait_for_function("typeof enterUnitedStatesFromWorld === 'function' && typeof backToWorldMap === 'function' && showingWorld === true", timeout=60000)
        page.wait_for_timeout(4000)
        cdp = ctx.new_cdp_session(page)

        def counters():
            cdp.send("HeapProfiler.collectGarbage")
            c = cdp.send("Memory.getDOMCounters")
            return c["nodes"], c["jsEventListeners"], cdp.send("Runtime.getHeapUsage")["usedSize"]

        samples = []
        for cycle in range(6):
            for enter in ("enterUnitedStatesFromWorld()", "enterAustraliaFromWorld()"):
                page.evaluate(enter)
                page.wait_for_timeout(2500)
                page.evaluate("backToWorldMap()")
                page.wait_for_function("showingWorld === true", timeout=30000)
                page.wait_for_timeout(1500)
            for _ in range(40):                                                       # let the world map finish re-rendering: sample only once the node count has stopped changing
                before = cdp.send("Memory.getDOMCounters")["nodes"]
                page.wait_for_timeout(500)
                if cdp.send("Memory.getDOMCounters")["nodes"] == before:
                    break
            samples.append(counters())
        nodes = [s[0] for s in samples]
        listeners = [s[1] for s in samples]
        print("TRANSITION SOAK nodes:", nodes, "listeners:", listeners, "heap MB:", [round(s[2] / 1e6, 1) for s in samples])
        # after the first cycle has warmed everything, further identical cycles must not keep adding nodes or listeners
        assert max(nodes[1:]) - min(nodes[1:]) <= 50, nodes
        assert max(listeners[1:]) - min(listeners[1:]) <= 20, listeners
        assert errors == [], errors
        browser.close()
