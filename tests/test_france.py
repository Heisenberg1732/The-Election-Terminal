"""France 2027 presidential election: poll parsing, candidates, department geometry, APIs and 2027-only wiring."""
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import france_polling_client as fp
from ingestion import build_france_candidates as bc
from ingestion import build_france_polls as bp

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
client = TestClient(app)

FIRST_ROUND = """
== First round ==
=== October 2026 ===
{| class="wikitable"
|-
! rowspan="2"| Polling<br />firm
! rowspan="2"|Fieldwork<br />date
! rowspan="2"| Sample<br />size
! {{vert header|mw=35px|stp=1|[[Jean-Luc Mélenchon]]}}
! {{vert header|mw=35px|stp=1|[[Édouard Philippe]]}}
! {{vert header|mw=35px|stp=1|[[Marine Le Pen]]}}
|-
! style="background:red;"|
! style="background:blue;"|
! style="background:navy;"|
|-
| rowspan="2" style="background:#CAD5F7;"|[https://example.org/elabe Elabe]
| rowspan="2" {{Opdrts|14|16|Oct|2026|year}}
| rowspan="2"|1,701
|15%
|16.5%
|style="background:#C1CCE1;" |'''32.5%'''
|-
|?
|'''18%'''
|30%
|-
| [https://example.org/ifop Ifop]
| {{Opdrts|5|8|October|2026|year}}
| 984
|14%
| ?
|31%
|}
=== September 2026 ===
{| class="wikitable"
|-
! rowspan="2"| Polling<br />firm
! rowspan="2"|Fieldwork<br />date
! rowspan="2"| Sample<br />size
! {{vert header|mw=35px|stp=1|[[Jean-Luc Mélenchon]]}}
! {{vert header|mw=35px|stp=1|[[Marine Le Pen]]}}
|-
! style="background:red;"|
! style="background:navy;"|
|-
| OpinionWay
| {{Opdrts|10|11|Sep|2026|year}}
| 1,000
|16%
|33%
|}
== Second round ==
===Philippe vs. Le Pen===
{| class="wikitable"
|-
! rowspan="3" | Polling<br />firm
! rowspan="3" |Fieldwork<br />date
! rowspan="3" | Sample<br />size
![[File:Edouard Philippe.jpg|80x80px]]
![[File:Marine Le Pen.jpg|80x80px]]
|-
!{{small|[[Édouard Philippe|Philippe]]<br/>{{small|[[Horizons (political party)|HOR]]}}}}
!{{small|[[Marine Le Pen|Le Pen]]<br/>{{small|[[National Rally|RN]]}}}}
|-
! style="background:x;" |
! style="background:y;" |
|-
| [https://example.org/e Elabe]
| {{Opdrts|14|16|Oct|2026|year}}
| 1,701
|47.5%
|style="background:#C1CCE1;" |'''52.5%'''
|-
| Ifop
| {{Opdrts|7|8|July|2026|year}}
| 984
|46%
|54%
|}
=== Declined to be candidates ===
===Attal vs. Bardella===
{| class="wikitable"
|-
! rowspan="2" | Polling<br />firm
! rowspan="2" |Fieldwork<br />date
! rowspan="2" | Sample<br />size
![[File:A.jpg|80x80px]]
![[File:B.jpg|80x80px]]
|-
!{{small|[[Gabriel Attal|Attal]]}}
!{{small|[[Jordan Bardella|Bardella]]}}
|-
| Ifop
| {{Opdrts|1|2|Jun|2026|year}}
| 900
|45%
|55%
|}
"""


def test_rowspan_scenarios_are_expanded_and_untested_candidates_are_absent():
    polls = fp.parse_first_round(FIRST_ROUND)
    elabe = [p for p in polls if p.pollster == "Elabe"]
    assert len(elabe) == 2 and all(p.field_date == date(2026, 10, 16) and p.sample_size == 1701 for p in elabe)
    assert elabe[0].candidate_pct == {"Jean-Luc Mélenchon": 15.0, "Édouard Philippe": 16.5, "Marine Le Pen": 32.5}
    # "?" = not tested in that scenario: absent, never zero
    assert elabe[1].candidate_pct == {"Édouard Philippe": 18.0, "Marine Le Pen": 30.0}
    assert (elabe[0].scenario, elabe[0].scenarios, elabe[1].scenario) == (1, 2, 2)
    ifop = next(p for p in polls if p.pollster == "Ifop")
    assert ifop.field_date == date(2026, 10, 8) and "Édouard Philippe" not in ifop.candidate_pct
    assert ifop.source_url == "https://example.org/ifop"
    assert {p.field_date.month for p in polls} == {9, 10}


def test_no_runoff_polling_is_collected():
    assert not hasattr(fp, "parse_second_round")
    data = bp.build(fp.parse_first_round(FIRST_ROUND))
    assert "secondRound" not in data and data["firstRound"]["polls"]


def test_opdrts_dates_and_samples():
    assert fp.parse_opdrts_date("{{Opdrts|12|15|Oct|2026|year}}") == date(2026, 10, 15)
    assert fp.parse_opdrts_date("{{Opdrts|5|8|October|2026|year}}") == date(2026, 10, 8)
    assert fp.parse_opdrts_date("nothing") is None
    assert fp._sample("1,701") == 1701 and fp._sample("1 094") == 1094 and fp._sample("n/a") is None


def test_averages_count_each_poll_once_and_only_declared_candidates():
    first = fp.parse_first_round(FIRST_ROUND)
    block = bp.block(first, only={"Marine Le Pen", "Jean-Luc Mélenchon"})
    avg = {a["candidate"]: a for a in block["averaged"]}
    assert set(avg) == {"Marine Le Pen", "Jean-Luc Mélenchon"}  # Philippe polled but not in `only`
    # window = 30 days before the newest poll (2026-10-16): the September poll (10 Sep) is outside it
    assert block["averageWindow"] == {"days": 30, "nPolls": 2}
    # Elabe's two scenarios average to one value before the poll counts once alongside Ifop
    assert avg["Marine Le Pen"]["avgPct"] == pytest.approx(((32.5 + 30) / 2 + 31) / 2, abs=0.01)
    assert avg["Marine Le Pen"]["pollCount"] == 2
    scenario_rows = [p["pollster"] for p in block["polls"] if p["pollster"].startswith("Elabe")]
    assert scenario_rows == ["Elabe (scenario 1)", "Elabe (scenario 2)"]


def test_candidate_parser_reads_declared_section_only():
    text = """
== Declared candidates ==
=== National Rally ===
* '''[[Marine Le Pen]]''', Deputy
=== Others ===
* '''[[Xavier Bertrand]]''', President of Hauts-de-France
== Potential candidates ==
=== Others ===
* '''[[Someone Else]]''', not declared
"""
    got = bc.parse_declared(text)
    assert [(c["name"], c["party"]) for c in got] == [("Marine Le Pen", "National Rally"), ("Xavier Bertrand", "Independent / other")]


def test_department_geometry_has_all_101_with_overseas_flagged():
    fc = json.loads((DATA / "france_departments.geojson").read_text(encoding="utf-8"))
    assert len(fc["features"]) == 101
    ids = {f["id"] for f in fc["features"]}
    assert {"2A", "2B", "75", "971", "972", "973", "974", "976"} <= ids
    assert {f["id"] for f in fc["features"] if f["properties"]["overseas"]} == {"971", "972", "973", "974", "976"}


def test_polling_api_matches_the_race_polling_contract():
    r = client.get("/api/france/polling/round1").json()
    assert r["available"] and r["election_date"] == "2027-04-18" and r["is_blanket_primary"] is True
    top = r["candidates"][0]
    assert 0 < top["avg_pct"] < 1 and top["n_polls"] >= 1 and {"name", "party", "photo_url"} <= set(top)
    poll = r["polls"][0]
    assert all(0 <= v <= 1 for v in poll["responses"].values())
    # round 1 only: the hypothetical runoff matchups have no endpoint and no page
    assert client.get("/api/france/polling/round2/edouard_philippe").status_code == 404
    assert client.get("/polls/france/round2/edouard_philippe").status_code == 404


def test_polls_pages_and_listing():
    assert client.get("/polls/france/round1").status_code == 200
    page = client.get("/polls?country=FRA").text
    assert "President — Round 1" in page and "Round 2" not in page


# ---- 2027-only wiring (world_year.js, evaluated in node with a stubbed window; no election data involved)

def _node(snippet: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    src = (ROOT / "app" / "static" / "js" / "world_year.js").read_text(encoding="utf-8")
    harness = f"""
    const document = {{ querySelectorAll: () => [], getElementById: () => null, querySelector: () => null }};
    let replaced = null;
    const window = {{ location: {{ search: "", pathname: "/", href: "http://x/", replace(u) {{ replaced = u; }} }},
                     history: {{ state: null, replaceState(s, t, u) {{ window.__url = u; }}, pushState() {{}} }}, addEventListener() {{}} }};
    const STATUS_COLORS = {{ NO_DATA: "#d9d9d9", UPCOMING: "#FF8C00" }};
    {src}
    registerWorldYearCountry(2027, "FRA", {{ featureIds: ["X21"], enter() {{}}, tooltipHtml: () => "" }});
    const out = (function () {{ {snippet} }})();
    console.log(JSON.stringify(out));
    """
    res = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_france_belongs_to_2027_only():
    out = _node('''
      const r = {};
      worldYear = 2026; r.in2026 = worldCountryEntryAllowed("FRA");
      worldYear = 2027; r.in2027 = worldCountryEntryAllowed("FRA");
      r.home = worldYearCountryHome("FRA");
      worldYear = 2026; r.brazil2026 = worldCountryEntryAllowed("BRA");
      worldYear = 2027; r.brazil2027 = worldCountryEntryAllowed("BRA");
      return r;''')
    assert out == {"in2026": False, "in2027": True, "home": 2027, "brazil2026": True, "brazil2027": False}


def test_country_link_without_year_implies_2027_and_explicit_2026_is_refused():
    out = _node('''
      const r = {};
      window.location.search = "?country=FRA"; window.location.href = "http://x/?country=FRA";
      r.status = worldYearNormalizeInitialUrl(); r.year = worldYear; r.url = window.__url;
      window.location.search = "?country=FRA&year=2026"; window.location.href = "http://x/?country=FRA&year=2026";
      window.__url = null; worldYearNormalizeInitialUrl(); r.year2 = worldYear; r.url2 = window.__url;
      window.location.search = "?country=BRA&year=2027"; window.location.href = "http://x/?country=BRA&year=2027";
      window.__url = null; worldYearNormalizeInitialUrl(); r.year3 = worldYear; r.url3 = window.__url;
      return r;''')
    assert out["status"] == "ok" and out["year"] == 2027 and "country=FRA" in out["url"] and "year=2027" in out["url"]
    assert out["year2"] == 2026 and "country" not in (out["url2"] or "")   # FRA is not a 2026 country
    assert out["year3"] == 2027 and "country" not in (out["url3"] or "")   # Brazil is not a 2027 country


def test_world_map_registers_france_under_its_geometry_id():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "FRA"' in js and 'featureIds: ["X21"]' in js
    ids = {f.get("id") for f in json.loads((DATA / "world_countries.geojson").read_text(encoding="utf-8"))["features"]}
    assert "X21" in ids  # the world geometry's own id for France


def test_top_ten_cities_are_ranked_by_population_with_paris_as_capital():
    from ingestion import build_france_cities as bcities

    communes = [{"nom": f"C{i}", "code": str(i), "population": 1000 + i, "centre": {"coordinates": [i, i]}} for i in range(30)]
    communes.append({"nom": "Paris", "code": "75056", "population": 5, "centre": {"coordinates": [2.3, 48.8]}})  # small: not top 10
    communes.append({"nom": "NoPop", "code": "x", "centre": {"coordinates": [0, 0]}})
    top = bcities.pick_top(communes)
    assert [c["name"] for c in top] == [f"C{i}" for i in range(29, 19, -1)] and not any(c["is_capital"] for c in top)
    top = bcities.pick_top([{"nom": "Paris", "code": "75056", "population": 9, "centre": {"coordinates": [2.3, 48.8]}}], 1)
    assert top[0]["is_capital"] is True and top[0]["lat"] == 48.8 and top[0]["lon"] == 2.3


def test_built_france_cities_file_has_ten_metropolitan_cities():
    cities = json.loads((DATA / "france_cities.json").read_text(encoding="utf-8"))["cities"]
    assert len(cities) == 10 and cities[0]["name"] == "Paris" and cities[0]["is_capital"]
    assert all(41 < c["lat"] < 52 and -5.5 < c["lon"] < 10 for c in cities)  # metropolitan France
