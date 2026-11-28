"""Stage 12 of CODEBASE_AUDIT.md (A23/A31): the shared country data interface (country_data.js). Files loaded together must come from one data generation; a publish that
lands between the requests is retried, never mixed. Real browser."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")

FAKE_FETCH = """
(plan) => {
  // plan: array of attempts; each attempt is { fileName: generationOrNull }. Answers each request from the current attempt, in request order per round.
  const calls = [];
  let round = 0, inRound = 0;
  const names = Object.keys(plan[0]);
  const fetchImpl = (url) => {
    const name = names.find((n) => url.includes(n));
    calls.push(name);
    const attempt = plan[Math.min(round, plan.length - 1)];
    inRound += 1;
    if (inRound === names.length) { inRound = 0; round += 1; }
    const generation = attempt[name];
    return Promise.resolve({ ok: true, status: 200, headers: { get: (h) => (h === 'X-Data-Generation' ? generation : null) }, json: () => Promise.resolve({ name, generation }) });
  };
  return CountryData.fetchCoherentJsonSet(names, { fetchImpl }).then((data) => ({ ok: true, data, calls }), (error) => ({ ok: false, error: String(error), calls }));
}
"""


@pytest.fixture()
def page(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        pg = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto(server + "/")
        pg.wait_for_function("typeof CountryData === 'object' && showingWorld === true", timeout=60000)
        yield pg
        browser.close()


def test_a_set_from_one_generation_is_accepted_at_once(page):
    result = page.evaluate(FAKE_FETCH, [{"a.json": "G1", "b.json": "G1"}])
    assert result["ok"] and len(result["calls"]) == 2 and [d["generation"] for d in result["data"]] == ["G1", "G1"]


def test_a_publish_between_requests_is_retried_and_the_settled_set_is_returned(page):
    result = page.evaluate(FAKE_FETCH, [{"a.json": "G1", "b.json": "G2"}, {"a.json": "G2", "b.json": "G2"}])
    assert result["ok"] and len(result["calls"]) == 4                      # the mismatched pair was fetched again as a whole
    assert [d["generation"] for d in result["data"]] == ["G2", "G2"]


def test_a_set_that_never_settles_is_rejected_not_mixed(page):
    result = page.evaluate(FAKE_FETCH, [{"a.json": "G1", "b.json": "G2"}])
    assert not result["ok"] and "data generation changed" in result["error"] and len(result["calls"]) == 6          # three attempts of two files


def test_files_that_are_not_part_of_a_generation_are_accepted_as_they_are(page):
    result = page.evaluate(FAKE_FETCH, [{"a.json": None, "b.json": "G7"}])
    assert result["ok"] and len(result["calls"]) == 2
    assert page.evaluate(FAKE_FETCH, [{"a.json": None, "b.json": None}])["ok"]
