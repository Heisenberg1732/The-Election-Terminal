"""Every one of Russia's 225 single-mandate districts has a declared winner (from the list of elected deputies), and the Russia map
loads its per-district subdivisions one small file at a time."""
import collections
import json
from pathlib import Path

from app.services import russia_duma_client as c

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"

LIST = """== Избранные по одномандатным округам ==
{| class="wikitable sortable"
!№
!Субъект федерации
!Название округа
!ФИО
! colspan="2" |Партия
! colspan="2" |Фракция
|-
|1
|{{Флагификация|Адыгея}}
|Адыгейский
|[[Резник, Владислав Матусович]]
| rowspan="2" |[[Единая Россия]]
| rowspan="2" bgcolor="x" |
| rowspan="2" |[[Единая Россия]]
| rowspan="2" bgcolor="x" |
|-
|2
|{{Флагификация|Республика Алтай}}
|Алтайский
|[[Воробьёв, Александр Николаевич (российский политик)|Воробьёв, Александр Николаевич]] <small>(''З'', <u>ПРОСВ</u>)</small>
|-
|3
|X
|Y
|[[Гартунг, Валерий Карлович|Гартун]]г
|Самовыдвижение
|
|[[Единая Россия]]
|
|}
"""


def test_elected_table_is_read_with_rowspans_names_and_self_nominated_winners():
    got = c.parse_elected_members(LIST)
    assert got[1] == c.ElectedMember(1, "Резник Владислав Матусович", "Единая Россия")
    assert got[2].party == "Единая Россия" and got[2].name == "Воробьёв Александр Николаевич"   # rowspan party; committee note dropped
    assert got[3].name == "Гартунг Валерий Карлович" and got[3].party == ""                          # a cut-short link text; self-nominated


def test_winner_is_marked_on_the_matching_candidate_and_a_disagreement_is_reported():
    def cand(name, votes=None):
        return c.Candidate("Единая Россия", name, "зарегистрирован", False, False, votes, None)

    cons = [c.Constituency(1, "A", "R", False, [cand("Резник Владислав Матусович"), cand("Иванов Иван Иванович")]),
            c.Constituency(2, "B", "R", False, [cand("Воробьев Александр Николаевич", 10), cand("Сидоров Пётр Петрович", 99)])]
    out, warnings = c.mark_elected(cons, c.parse_elected_members(LIST))
    assert [x.elected for x in out[0].candidates] == [True, False]
    assert not any(x.elected for x in out[1].candidates) and "most published votes" in warnings[0]   # winner contradicts the vote counts


def test_every_district_has_a_declared_winner_and_totals_match_the_cec():
    r = json.loads((DATA / "russia_duma_results.json").read_text(encoding="utf-8"))
    allc = [x for reg in r["regions"].values() for x in reg["constituencies"]] + r["disputedTerritoryConstituencies"]
    assert len(allc) == 225

    def winner(x):
        voted = [k for k in x["candidates"] if k.get("votes") is not None]
        return max(voted, key=lambda k: k["votes"]) if voted else next((k for k in x["candidates"] if k.get("elected")), None)

    wins = [winner(x) for x in allc]
    assert all(wins)
    parties = collections.Counter(w["party"] for w in wins)
    assert parties["United Russia"] == 209 and parties["CPRF"] == 5 and parties["LDPR"] == 2 and parties["Rodina"] == 1   # CEC, 25 Sept 2026
    assert parties["A Just Russia"] == 4 and parties["Independents"] == 4


def test_subdivisions_are_one_small_file_per_district():
    districts = json.loads((DATA / "russia_districts.geojson").read_text(encoding="utf-8"))["features"]
    folder = DATA / "russia_subdivisions"
    for f in districts:
        shard = json.loads((folder / f"{f['properties']['number']}.json").read_text(encoding="utf-8"))
        assert shard["type"] == "FeatureCollection"
        assert all(x["properties"]["districtNumber"] == f["properties"]["number"] for x in shard["features"])
    assert not (DATA / "russia_district_subdivisions.geojson").exists()          # the old ~8 MB single file is gone
    assert max(p.stat().st_size for p in folder.glob("*.json")) < 500_000


def test_a_refresh_that_decides_fewer_districts_is_recognised_as_a_regression():
    from ingestion.build_russia_duma_results import decided_districts_in_json

    good = {"regions": {"r": {"constituencies": [{"candidates": [{"votes": 10}]}, {"candidates": [{"elected": True, "votes": None}]}]}}, "disputedTerritoryConstituencies": [{"candidates": [{"votes": 5}]}]}
    degraded = {"regions": {"r": {"constituencies": [{"candidates": [{"votes": None, "elected": False}]}, {"candidates": [{"votes": None}]}]}}, "disputedTerritoryConstituencies": [{"candidates": [{"votes": 5}]}]}
    assert decided_districts_in_json(good) == 3 and decided_districts_in_json(degraded) == 1
