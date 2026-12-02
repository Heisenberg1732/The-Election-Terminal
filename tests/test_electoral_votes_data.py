"""The electoral-vote map's data: 538 electors, Maine's and Nebraska's splits, and the five district outlines."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"


def votes():
    return json.loads((DATA / "electoral_votes_2028.json").read_text(encoding="utf-8"))


def test_the_electors_total_538_and_name_a_source():
    data = votes()
    assert len(data["states"]) == 51 and sum(s["votes"] for s in data["states"].values()) == data["total"] == 538
    assert data["source"] and data["states"]["11"] == {"abbr": "DC", "name": "District of Columbia", "votes": 3}
    assert data["states"]["06"]["votes"] == 54 and data["states"]["48"]["votes"] == 40 and data["states"]["12"]["votes"] == 30


def test_maine_and_nebraska_split_their_electors_by_district():
    split = {u["id"]: u["votes"] for u in votes()["split"]}
    assert split == {"NE-AL": 2, "NE-01": 1, "NE-02": 1, "NE-03": 1, "ME-AL": 2, "ME-01": 1, "ME-02": 1}
    states = votes()["states"]
    assert sum(v for k, v in split.items() if k.startswith("NE")) == states["31"]["votes"] == 5
    assert sum(v for k, v in split.items() if k.startswith("ME")) == states["23"]["votes"] == 4


def test_the_five_split_districts_have_outlines():
    shapes = json.loads((DATA / "pres_split_districts.geojson").read_text(encoding="utf-8"))
    assert [f["id"] for f in shapes["features"]] == ["ME-01", "ME-02", "NE-01", "NE-02", "NE-03"]
    assert all(f["geometry"]["type"] in ("Polygon", "MultiPolygon") for f in shapes["features"])


def test_the_territory_outlines_cover_the_five_territories():
    shapes = json.loads((DATA / "us_territories.geojson").read_text(encoding="utf-8"))
    assert sorted(f["id"] for f in shapes["features"]) == ["ASM", "GUM", "MNP", "PRI", "VIR"]
