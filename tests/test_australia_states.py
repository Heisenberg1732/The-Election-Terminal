"""South Australian (ECSA) and Victorian (VEC) state election data and parsers."""
import json
from pathlib import Path

import pytest

from app.services import ecsa_client, vec_client

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_person_name_forms():
    assert ecsa_client.person_name("CASEY, Dan") == "Dan Casey"
    assert ecsa_client.person_name("Dan CASEY") == "Dan Casey"
    assert ecsa_client.person_name("DE WIT, Sophia Camille") == "Sophia Camille De Wit"
    assert ecsa_client.person_name("McCABE, Annemarie") == "Annemarie McCabe"


def test_parse_house_of_assembly_picks_elected_and_first_prefs():
    static = {"districts": [{"districtName": "Test", "districtEnrolled": 100, "candidates": [
        {"candidateId": 1, "candidateName": "AAA, Ann", "partyId": "ALP", "partyName": "Labor", "colourCode": "#f00"},
        {"candidateId": 2, "candidateName": "BBB, Bob", "partyId": "LIB", "partyName": "Liberal", "colourCode": "#00f"},
        {"candidateId": 3, "candidateName": "CCC, Cy", "partyId": "IND", "partyName": "Independent", "colourCode": "#888"}]}]}
    r = lambda n, v, e=False, x=False: {"candidateName": n, "progressiveTotal": v, "isElected": e, "isExcluded": x}
    change = {"electionStatus": "final", "districts": [{"districtId": "Test", "informalDeclarationVotes": 5, "finalDistribution": [
        {"roundNumber": 0, "candidateResults": [r("Ann AAA", 40), r("Bob BBB", 35), r("Cy CCC", 25)]},
        {"roundNumber": 1, "candidateResults": [r("Ann AAA", 55, True), r("Bob BBB", 45), r("Cy CCC", None, False, True)]}]}]}
    out = ecsa_client.parse_house_of_assembly(static, change)
    d = out["districts"]["Test"]
    assert d["winner"]["name"] == "Ann Aaa" and d["formal"] == 100 and d["decidedOn"] == "preferences"
    assert [c["votes"] for c in d["candidates"]] == [40, 35, 25]
    assert out["seats"] == {"ALP": 1}


def test_vec_district_page_tables():
    html = """<table><tr><th>Candidate</th><th>Party</th><th>1st pref. votes</th><th>% votes</th></tr>
    <tr><td>TAYLOR, Nina</td><td>Australian Labor Party - Victorian Branch</td><td>14254</td><td>36.45%</td></tr>
    <tr><td>SMART, Lance</td><td></td><td>534</td><td>1.37%</td></tr></table>
    <table><tr><th>Candidate</th><th>Party</th><th>Votes after distribution</th><th>% votes</th></tr>
    <tr><td>TAYLOR, Nina</td><td>Australian Labor Party - Victorian Branch</td><td>23916</td><td>61.15%</td></tr></table>"""
    page = vec_client.parse_district_page(html)
    assert page["candidates"][0] == {"name": "Nina Taylor", "party": "Australian Labor Party - Victorian Branch", "votes": 14254, "pct": 36.45}
    assert page["candidates"][1]["party"] == "Independent"
    assert page["final"][0]["votes"] == 23916


def test_vec_district_list_strips_suffix():
    html = '<a href="/electoral-boundaries/state-districts/albert-park-district">Albert Park District</a>'
    assert vec_client.parse_district_list(html) == ["Albert Park"]


@pytest.mark.parametrize("res,districts,seats", [
    ("australia_sa_election_results.json", "australia_sa_districts.geojson", 47),
])
def test_sa_results_match_boundaries(res, districts, seats):
    r, g = load(res), load(districts)
    assert r["election"]["final"] and r["election"]["date"] == "2026-03-21"
    assert sum(r["seats"].values()) == seats == len(r["districts"]) == len(g["features"])
    assert set(r["districts"]) == {f["id"] for f in g["features"]}
    for d in r["districts"].values():
        assert sum(c["elected"] for c in d["candidates"]) == 1
        assert sum(c["votes"] for c in d["candidates"]) == d["formal"]


def test_vic_current_results_keep_2022_baseline_and_match_boundaries():
    r, g = load("australia_vic_election_results.json"), load("australia_vic_districts.geojson")
    assert r["election"]["date"] == "2026-11-28"
    assert r["election"]["status"] in {"SCHEDULED", "COUNTING", "FINAL"}
    assert set(r["districts"]).issubset({f["id"] for f in g["features"]})
    for district in r["districts"].values():
        assert sum(c["votes"] for c in district["candidates"]) == district["formal"]
    assert len(g["features"]) == 88 == len(r["previous"]["districts"]) == sum(r["previous"]["seats"].values())
    assert set(r["previous"]["districts"]) == {f["id"] for f in g["features"]}
