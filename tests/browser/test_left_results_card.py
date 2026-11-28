"""Clicking into a constituency puts its results in a card on the LEFT (heading, rows, reporting bar) and sends the right-hand list back to the national summary, whichever country drew it."""
from pathlib import Path

import pytest

from tests.browser.test_live_result_motion import CHROME, open_page

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


def test_results_written_to_the_right_list_are_moved_into_the_left_card(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page, errors = open_page(p, server)
        out = page.evaluate("""async () => {
          window.renderDenmarkNationalSummary = () => { document.getElementById('denmark-candidate-list').innerHTML = '<h3>National Results</h3><div class="candidate-row"><span>Nation</span><span>1 — 100%</span></div>'; };
          appLayout.classList.add('country-mode', 'denmark-mode', 'denmark-election-selected', 'denmark-district-selected');
          document.getElementById('denmark-district-detail').innerHTML = '<h4>Sydjylland</h4><p class="hint">Election</p>';
          document.getElementById('denmark-candidate-list').innerHTML = '<h3>Constituency Results</h3><div class="candidate-list-scroll"><div class="candidate-row"><span>Party A <span class="badge badge-winner">LEADING</span></span><span>10 — 60%</span><div class="lead-margin">Leads by 4 votes</div></div><div class="candidate-row"><span>Party B</span><span>6 — 40%</span></div></div><div class="reporting-bar"><div class="reporting-bar-fill" style="width:100%"></div></div><div class="reporting">100% reporting</div>';
          await new Promise((r) => setTimeout(r, 400));
          const left = document.getElementById('denmark-district-detail'), right = document.getElementById('denmark-candidate-list');
          return { leftRows: left.querySelectorAll('.candidate-row').length, card: !!left.querySelector('.left-results-card'), reporting: left.textContent.includes('100% Expected Vote In'), leading: left.textContent.includes('LEADING'), leads: left.textContent.includes('Leads by'), rightHeading: right.querySelector('h3').textContent, rightRows: right.querySelectorAll('.candidate-row').length };
        }""")
        assert out["leftRows"] == 2 and out["card"] and out["reporting"] and not out["leading"] and not out["leads"]
        assert out["rightHeading"] == "National Results" and out["rightRows"] == 1
        assert errors == []
        browser.close()
