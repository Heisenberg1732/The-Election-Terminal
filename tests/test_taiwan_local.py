"""Taiwan's 2026 mayor and magistrate races (ingestion/build_taiwan_local_results.py, build_taiwan_boundaries.py)."""
import json
from pathlib import Path

from ingestion import build_taiwan_local_results as builder

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_every_county_and_city_has_a_result_a_shape_and_one_winner():
    results = load("taiwan_local_results.json")
    shapes = {f["id"] for f in load("taiwan_counties.geojson")["features"]}
    assert len(results["counties"]) == 22 and set(results["counties"]) == shapes
    for county in results["counties"].values():
        candidates = county["candidates"]
        assert sum(c["votes"] for c in candidates) == county["votes"], county["name"]
        assert [c["winner"] for c in candidates] == [True] + [False] * (len(candidates) - 1)
        assert candidates[0]["votes"] == max(c["votes"] for c in candidates)


def test_party_totals_are_the_counties_added_up_and_both_elections_fill_22_offices():
    results = load("taiwan_local_results.json")
    parties = {p["code"]: p for p in results["parties"]}
    assert sum(p["seats"] for p in parties.values()) == 22 and sum(p["previousSeats"] for p in parties.values()) == 22
    for code, party in parties.items():
        rows = [c for county in results["counties"].values() for c in county["candidates"] if c["party"] == code]
        assert party["votes"] == sum(c["votes"] for c in rows) and party["seats"] == sum(c["winner"] for c in rows), code


def test_townships_cover_every_county_and_add_up_to_it():
    results = load("taiwan_local_results.json")["counties"]
    townships = load("taiwan_township_results.json")["counties"]
    shapes = {f["id"]: f["properties"]["county"] for f in load("taiwan_townships.geojson")["features"]}
    assert set(townships) == set(results) and sum(len(rows) for rows in townships.values()) == len(shapes) == 368
    for code, rows in townships.items():
        assert all(shapes[row["id"]] == code for row in rows)
        for candidate in results[code]["candidates"]:
            assert candidate["votes"] == sum(c["votes"] for row in rows for c in row["candidates"] if c["name"] == candidate["name"]), (code, candidate["name"])
        assert results[code]["votes"] == sum(row["votes"] for row in rows)


def test_english_names_match_by_votes_and_by_party_only_when_unambiguous():
    sheet = {"candidates": [{"partyZh": "民主進步黨", "votes": 10}, {"partyZh": "中國國民黨", "votes": 7}]}
    tables = {"Somewhere County": [("A", "Democratic Progressive Party", 10), ("B", "Kuomintang", 7)]}
    assert builder.english_for(sheet, tables, "Somewhere County") == ([("A", "Democratic Progressive Party"), ("B", "Kuomintang")], False)
    stale = {"Somewhere County": [("A", "Democratic Progressive Party", 9), ("B", "Kuomintang", 99)]}
    assert builder.english_for(sheet, stale, "Somewhere County") == ([("A", "Democratic Progressive Party"), ("B", "Kuomintang")], True)
    twins = {"candidates": [{"partyZh": "無", "votes": 5}, {"partyZh": "無", "votes": 4}]}
    try:
        builder.english_for(twins, {"Somewhere County": [("C", "Independent", 1), ("D", "Independent", 2)]}, "Somewhere County")
    except ValueError:
        return
    raise AssertionError("two independents with disagreeing figures cannot be told apart")
