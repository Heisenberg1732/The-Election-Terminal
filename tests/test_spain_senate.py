"""Spain's directly elected Senate: 60 constituencies, 209 seats, built from real IGN polygons (ingestion/build_spain_senate_boundaries.py)."""
import json
from pathlib import Path

from shapely.geometry import shape

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"


def _features():
    return json.loads((DATA / "spain_senate_constituencies.geojson").read_text(encoding="utf-8"))["features"]


def test_60_constituencies_elect_209_senators():
    features = _features()
    assert len(features) == 60
    assert sum(f["properties"]["seats"] for f in features) == 209


def test_seat_counts_follow_the_constitution():
    by_name = {f["properties"]["name"]: f["properties"] for f in _features()}
    for island in ("Mallorca", "Gran Canaria", "Tenerife"):
        assert by_name[island]["seats"] == 3
    for island in ("Menorca", "Eivissa", "Formentera", "Fuerteventura", "Lanzarote", "La Palma", "La Gomera", "El Hierro"):
        assert by_name[island]["seats"] == 1
    assert by_name["Ceuta"]["seats"] == 2 and by_name["Melilla"]["seats"] == 2
    provinces = [p for p in by_name.values() if p["kind"] == "province"]
    assert len(provinces) == 47 and all(p["seats"] == 4 for p in provinces)


def test_the_split_provinces_are_replaced_by_their_islands_not_drawn_twice():
    names = {f["properties"]["name"] for f in _features()}
    assert not any(n.startswith(("Illes Balears", "Las Palmas", "Santa Cruz de Tenerife")) for n in names)


def test_each_island_shape_sits_where_the_island_is():
    boxes = {f["properties"]["name"]: shape(f["geometry"]).bounds for f in _features() if f["properties"]["kind"] == "island"}
    min_x, min_y, max_x, max_y = boxes["Gran Canaria"]
    assert -16.0 < min_x < max_x < -15.2 and 27.6 < min_y < max_y < 28.3
    min_x, min_y, max_x, max_y = boxes["Mallorca"]
    assert 2.2 < min_x < max_x < 3.6 and 39.0 < min_y < max_y < 40.1


def test_the_results_shell_carries_the_senate_constituencies_with_no_votes():
    results = json.loads((DATA / "spain_election_results.json").read_text(encoding="utf-8"))
    constituencies = results["senate"]["constituencies"]
    assert len(constituencies) == 60
    assert all(c["votes"] is None and c["candidates"] == [] for c in constituencies.values())


def test_the_candidacy_list_has_the_main_parties_each_with_its_parts_and_no_invented_leader():
    data = json.loads((DATA / "spain_candidacies.json").read_text(encoding="utf-8"))
    by_abbrev = {c["abbrev"]: c for c in data["candidacies"]}
    assert len(data["candidacies"]) >= 15
    assert {"PP", "PSOE", "Vox"} <= set(by_abbrev)
    assert by_abbrev["SDP"]["leader"] is None                       # "to be determined" on the source: no leader is made up
    assert all(c["members"] for c in data["candidacies"])


# ---- municipalities under the constituencies ---------------------------------------------------------------------------------------------------------------------------
def _municipalities():
    out = {}
    for path in sorted((DATA / "spain_municipalities").glob("*.geojson")):
        out[path.stem] = json.loads(path.read_text(encoding="utf-8"))["features"]
    return out


def test_every_one_of_spains_8131_municipalities_is_in_its_province_file_under_its_ine_code():
    by_province = _municipalities()
    assert len(by_province) == 52
    assert sum(len(v) for v in by_province.values()) == 8131
    for prov, features in by_province.items():
        assert all(f["id"].startswith(prov) and len(f["id"]) == 5 for f in features)
    ids = [f["id"] for v in by_province.values() for f in v]
    assert len(ids) == len(set(ids))
    assert any(f["properties"]["name"] == "Madrid" and f["id"] == "28079" for f in by_province["28"])


def test_each_municipality_knows_its_senate_constituency_and_the_island_split_matches_the_senate_map():
    senate = {f["id"]: f["properties"] for f in _features()}
    by_province = _municipalities()
    for features in by_province.values():
        assert all(f["properties"]["senateId"] in senate for f in features)
    counts = {}
    for prov in ("07", "35", "38"):
        for f in by_province[prov]:
            name = senate[f["properties"]["senateId"]]["name"]
            counts[name] = counts.get(name, 0) + 1
    assert counts["Mallorca"] == 53 and counts["Menorca"] == 8 and counts["Tenerife"] == 31 and counts["Gran Canaria"] == 21 and counts["El Hierro"] == 3
    # every constituency has municipalities to open into
    covered = {f["properties"]["senateId"] for features in by_province.values() for f in features}
    assert covered == set(senate)
