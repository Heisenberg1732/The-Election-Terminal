"""World-map year selector: 2026 stays the existing context, 2027 is an empty geography-only shell."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"
client = TestClient(app)


def run_node(snippet: str) -> dict:
    """Evaluates world_year.js's pure helpers with a stubbed window/document (no election data involved)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    src = (JS / "world_year.js").read_text(encoding="utf-8")
    harness = f"""
    const document = {{ querySelectorAll: () => [], getElementById: () => null, querySelector: () => null }};
    const window = {{ location: {{ search: "{{SEARCH}}", pathname: "/", href: "http://x/", replace() {{}} }},
                     history: {{ state: null, replaceState() {{}}, pushState() {{}} }}, addEventListener() {{}} }};
    const STATUS_COLORS = {{ NO_DATA: "#d9d9d9" }};
    {src}
    const out = (function () {{ {snippet} }})();
    console.log(JSON.stringify(out));
    """.replace("{SEARCH}", "")
    res = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_year_parsing_and_capabilities():
    out = run_node('''
      worldYearNow = () => new Date(2026, 9, 18);   // before 1 January 2027: the home default is 2026
      return {
        none: parseWorldYear(null), y26: parseWorldYear("2026"), y27: parseWorldYear("2027"),
        bad: parseWorldYear("2099"), junk: parseWorldYear("abc"), blank: parseWorldYear(""),
        ctx26: worldElectionContextAvailable(2026), ctx27: worldElectionContextAvailable(2027),
        ctx28: worldElectionContextAvailable(2028),
        p26: worldYearPath(2026), p27: worldYearPath(2027),
        reg27: WORLD_YEAR_COUNTRIES[2027] || null,
      };''')
    assert out["none"] == {"year": 2026, "valid": True} and out["blank"] == {"year": 2026, "valid": True}
    assert out["y26"]["year"] == 2026 and out["y27"] == {"year": 2027, "valid": True}
    assert out["bad"] == {"year": 2026, "valid": False} and out["junk"] == {"year": 2026, "valid": False}
    assert out["ctx26"] is True and out["ctx27"] is False and out["ctx28"] is False
    assert out["p26"] == "/" and out["p27"] == "/?year=2027"
    assert out["reg27"] is None  # no 2027 country is registered


def test_world_menu_is_hidden_by_default_and_offers_both_years():
    html = client.get("/").text
    assert 'class="nav-dropdown hidden" id="nav-dropdown-year"' in html
    assert 'data-world-year="2026"' in html and 'data-world-year="2027"' in html
    assert "/static/js/world_year.js" in html
    # the shared nav is on non-map pages too, where the menu stays hidden (nothing ever un-hides it there)
    polls = client.get("/polls").text
    assert 'class="nav-dropdown hidden" id="nav-dropdown-year"' in polls and "world_year.js" not in polls


def test_year_urls_are_served_and_no_2027_data_was_added():
    assert client.get("/?year=2027").status_code == 200
    assert client.get("/?year=2027&country=BRA").status_code == 200  # normalized client-side to the empty shell
    data = [p for p in (ROOT / "app" / "static" / "data").glob("*2027*") if not p.name.startswith("state_legislature_")]      # the 2027 U.S. legislatures' own seat files
    assert data == []  # the shell needs only world geometry


def test_neutral_helpers_only_open_registered_countries():
    src = (JS / "world_year.js").read_text(encoding="utf-8")
    shell = src[src.index("function worldYearNeutralize"):src.index("// ---- wiring")]
    assert ".on(\"click\", null)" in shell and "Results" not in shell
    # the only way a country opens is through an entry registered for the year showing; none for 2026
    assert shell.count(".enter()") == 1 and "entries[mapped[d.id]].enter()" in shell and "selection.filter((d) => mapped[d.id])" in shell
    assert "WORLD_YEAR_COUNTRIES = {}" in src or "const WORLD_YEAR_COUNTRIES = {}" in src


DEFAULT_CASES = """
  const at = (y, m, d, h = 0, mi = 0, sec = 0) => worldDefaultYear(new Date(y, m, d, h, mi, sec));
  return {
    before: at(2026, 11, 31, 23, 59, 59), midnight: at(2027, 0, 1), later: at(2027, 5, 1), farLater: at(2031, 3, 1),
    earlier: at(2025, 5, 1),
  };
"""


def test_home_default_becomes_2027_at_local_midnight_on_1_january_2027():
    out = run_node(DEFAULT_CASES)
    assert out == {"before": 2026, "midnight": 2027, "later": 2027, "farLater": 2028, "earlier": 2026}      # 2028 takes over on its own 1 January


def test_after_new_year_the_bare_home_url_is_2027_and_2026_stays_reachable():
    out = run_node("""
      worldYearNow = () => new Date(2027, 0, 1, 0, 0, 1);
      return {
        bare: parseWorldYear(null), y26: parseWorldYear("2026"), y27: parseWorldYear("2027"),
        path27: worldYearPath(2027), path26: worldYearPath(2026),
      };""")
    assert out["bare"]["year"] == 2027 and out["y26"]["year"] == 2026 and out["y27"]["year"] == 2027
    assert out["path27"] == "/" and out["path26"] == "/?year=2026"   # 2026 needs an explicit year once 2027 is the default


def test_after_new_year_view_links_keep_their_2026_context():
    out = run_node("""
      worldYearNow = () => new Date(2027, 2, 1);
      const r = {};
      const run = (search) => {
        window.location.search = search; window.location.href = "http://x/" + search; window.__url = null;
        worldYearNormalizeInitialUrl(); return { year: worldYear, url: window.__url };
      };
      r.office = run("?office=SENATE");
      r.bare = run("");
      r.explicit26 = run("?year=2026");
      r.explicit27office = run("?year=2027&office=SENATE");
      return r;""")
    assert out["office"]["year"] == 2026 and out["office"]["url"] is None          # US link: untouched, 2026 context
    assert out["bare"]["year"] == 2027                                              # home screen: the new default
    assert out["explicit26"]["year"] == 2026
    assert out["explicit27office"]["year"] == 2027 and "office" not in (out["explicit27office"]["url"] or "")
