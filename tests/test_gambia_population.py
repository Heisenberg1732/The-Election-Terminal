"""The Gambia's 3D Population Map (owner, 2026-12-07): the switch is offered, and every shape has a figure -- one without would stand flat."""
import json
from pathlib import Path

from ingestion.collect_map_areas import key_of

ROOT = Path(__file__).resolve().parents[1]


def test_the_3d_population_map_is_offered_and_every_shape_has_a_figure():
    assert ".gambia-mode.gambia-election-selected #map-type-toggle" in (ROOT / "app/static/css/style.css").read_text(encoding="utf-8")
    figures = {}
    for path in (ROOT / "app/static/data/population").glob("pop_-2_*.json"):
        figures.update(json.loads(path.read_text(encoding="utf-8")))
    for name in ("gambia_areas.geojson", "gambia_constituencies.geojson"):
        for feature in json.loads((ROOT / "app/static/data" / name).read_text(encoding="utf-8"))["features"]:
            assert figures.get(key_of(feature["geometry"]), 0) > 0, (name, feature["properties"])
