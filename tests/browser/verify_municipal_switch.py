"""Live Chrome acceptance check; reads results, never modifies the database.

Run manually: .venv/Scripts/python.exe -B tests/browser/verify_municipal_switch.py
Optional --base-url selects an already running isolated server.
"""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8000')
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[2] / 'output/audits/municipal_all_races_latency_20261118'
    output.mkdir(parents=True, exist_ok=True)
    cases = [
        ('Pennsylvania', '/state/42?office=GOVERNOR&race=1092', 1092),
        ('Michigan', '/state/26?office=SENATE&race=1887', 1887),
        ('Illinois', '/state/17?office=SENATE&race=161', 161),
        ('New Jersey', '/state/34?office=SENATE&race=167', 167),
        ('House', '/state/26/district/2606?office=HOUSE&race=606', 606),
        ('State Senate', '/?office=STATE_LEGISLATIVE&state=26&chamber=upper&district=014&election=GENERAL&race=3767', 3767),
        ('State House', '/?office=STATE_LEGISLATIVE&state=26&chamber=lower&district=023&election=GENERAL&race=3908', 3908),
        ('Ballot measure', '/state/26?office=BALLOT_MEASURE&race=7451', 7451),
    ]
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True)
        try:
            for name, path, race in cases:
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                try:
                    page.goto(args.base_url + path, wait_until='domcontentloaded', timeout=90000)
                    page.wait_for_function("r => typeof selectedRaceId !== 'undefined' && String(selectedRaceId) === String(r) && countyLayer.attr('data-result-race') === String(r)", arg=race, timeout=90000)
                    page.evaluate('svg.call(zoomBehavior.transform,d3.zoomIdentity.translate(-80,-60).scale(1.4))')
                    for target in ['MUNICIPALITY', 'COUNTY', 'MUNICIPALITY']:
                        result = page.evaluate('''target => new Promise((resolve, reject) => {
                          const start = performance.now(), camera = JSON.stringify(d3.zoomTransform(svg.node()));
                          document.querySelector(`#subdivision-toggle button[data-subdivision="${target}"]`).click();
                          const expected = target === 'COUNTY' ? 'county' : 'municipal';
                          function frame() {
                            if (countyLayer.attr('data-subdivision') === expected) {
                              requestAnimationFrame(() => requestAnimationFrame(() => resolve({target, ms: performance.now()-start,
                                cameraUnchanged: JSON.stringify(d3.zoomTransform(svg.node())) === camera,
                                features: lastCountyFeatures.length,
                                withResults: lastCountyFeatures.filter(f => f.properties.has_results).length,
                                temporaryPathsInBroadcast: document.querySelectorAll('#map .subdivision-transition-ghost').length})));
                            } else if (performance.now()-start > 30000) reject(new Error('Subdivision did not paint'));
                            else requestAnimationFrame(frame);
                          }
                          frame();
                        })''', target)
                        results.append({'case': name, **result})
                        print(json.dumps(results[-1]), flush=True)
                        assert result['cameraUnchanged'] and result['temporaryPathsInBroadcast'] == 0
                        assert result['features'] > 0
                        if target == 'MUNICIPALITY':
                            assert result['withResults'] > 0
                        page.wait_for_timeout(200)
                    # Interrupt repeated transitions: only the final requested
                    # layer and result race may remain, with no orphan copies.
                    page.evaluate('''() => {
                      for (const kind of ['COUNTY','MUNICIPALITY','COUNTY','MUNICIPALITY'])
                        document.querySelector(`#subdivision-toggle button[data-subdivision="${kind}"]`).click();
                    }''')
                    page.wait_for_function("countyLayer.attr('data-subdivision') === 'municipal' && !document.querySelector('.subdivision-transition-ghost')", timeout=30000)
                    assert page.locator('[data-subdivision="PRECINCT"]').count() == 0
                    assert not errors, errors
                    if name == 'Michigan':
                        page.emulate_media(reduced_motion='reduce')
                        page.locator('#subdivision-toggle button[data-subdivision="COUNTY"]').click()
                        page.wait_for_function("countyLayer.attr('data-subdivision') === 'county'")
                        assert page.locator('.subdivision-transition-ghost').count() == 0
                finally:
                    page.close()
                    (output / 'acceptance.json').write_text(json.dumps(results, indent=2))
        finally:
            browser.close()
    slow = [r for r in results if r['ms'] > 1000]
    print(json.dumps({'checks': len(results), 'maximum_ms': max(r['ms'] for r in results), 'over_target': slow}))
    assert not slow, slow


if __name__ == '__main__':
    main()
