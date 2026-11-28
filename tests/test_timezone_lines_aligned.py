"""The time-zone lines must lie on the borders the maps draw (so they stay on them at every zoom level), not on a separate, differently simplified copy of the zone boundary."""
import json
from pathlib import Path

import pytest
from shapely import STRtree
from shapely.geometry import Point, shape

from ingestion.build_timezone_lines import UNIT_FILES

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
TOLERANCE = 0.003            # degrees (~300 m)
# Share of line vertices that must sit on a drawn border. The rest are the cut through a subdivision that is itself split between zones
# (Sakha in Russia, Amazonas in Brazil, a Quebec riding on the Lower North Shore), which no border of the map can carry.
MIN_ON_BORDER = {"russia": 0.6, "russia_districts": 0.6, "brazil": 0.5, "canada_bc": 0.5, "canada_quebec": 0.1}   # Quebec's only zone line is the cut through that one riding
MIN_PIECE_LENGTH = 0.5          # degrees: no line piece is a border speck between two sources' copies of the same border


def test_split_subdivisions_leave_no_border_specks():
    for name in ("brazil", "canada_quebec"):
        lines = json.loads((DATA / f"timezone_lines_{name}.geojson").read_text(encoding="utf-8"))
        for f in lines["features"]:
            parts = [shape(f["geometry"])] if f["geometry"]["type"] == "LineString" else list(shape(f["geometry"]).geoms)
            assert all(p.length >= MIN_PIECE_LENGTH for p in parts), (name, f["properties"])


def _vertices(geom):
    if isinstance(geom[0], (int, float)):
        return [geom]
    return [v for part in geom for v in _vertices(part)]


@pytest.mark.parametrize("name", sorted(UNIT_FILES))
def test_zone_lines_lie_on_the_borders_the_map_draws(name):
    lines = json.loads((DATA / f"timezone_lines_{name}.geojson").read_text(encoding="utf-8"))
    units = json.loads((DATA / UNIT_FILES[name]).read_text(encoding="utf-8"))
    assert lines["features"], f"{name}: no zone lines"
    tree = STRtree([shape(f["geometry"]).buffer(0).boundary for f in units["features"]])
    vertices = [v for f in lines["features"] for v in _vertices(f["geometry"]["coordinates"])]
    on_border = sum(len(tree.query(Point(v).buffer(TOLERANCE), predicate="intersects")) > 0 for v in vertices)
    assert on_border / len(vertices) >= MIN_ON_BORDER[name]
    if name.startswith("russia"):
        # Every vertex that is not on a drawn border is inside Sakha, the one Russian subdivision split between three zones.
        sakha = [shape(f["geometry"]).buffer(0.05) for f in units["features"] if "sakha" in str(f["properties"].get("id", f["properties"].get("regionId", "")))]
        assert sakha
        off = [v for v in vertices if not len(tree.query(Point(v).buffer(TOLERANCE), predicate="intersects"))]
        assert all(any(s.contains(Point(v)) for s in sakha) for v in off)


def test_russia_zone_lines_are_a_reasonable_size_for_the_web():
    assert (DATA / "timezone_lines_russia.geojson").stat().st_size < 400_000
    assert (DATA / "timezone_lines_russia_districts.geojson").stat().st_size < 400_000
