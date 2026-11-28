"""Russia's single-mandate district shapes follow the composition in Federal Law 107-FZ (2026 scheme)."""
import collections
import json
from pathlib import Path

from shapely.geometry import shape
from shapely.ops import unary_union

from ingestion import russia_law_districts as law

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"

ROW = """<tr><td><p>{n}</p></td><td><p>{region} - {name} одномандатный избирательный округ</p></td>
<td>{items}</td><td><p>500 000</p></td></tr>"""


def _row(n, region, name, lines):
    return ROW.format(n=n, region=region, name=name, items="".join(f"<p>{x}</p>" for x in lines))


def test_law_parser_reads_whole_and_partial_municipalities():
    html = "2. Описание одномандатных избирательных округов<table>" + _row(
        49, "Краснодарский край", "Центральный", [
            "городской округ город Краснодар:", "Карасунский внутригородской округ", "Центральный внутригородской округ",
            "Тимашевский муниципальный район"]) + _row(
        10, "Республика Дагестан", "Махачкалинский", ["городской округ город Каспийск", "муниципальный район Кизлярский район"]
    ) + "</table>"
    d = {x.number: x for x in law.parse(html)}
    assert d[49].region == "Краснодарский край" and d[49].name == "Центральный" and d[49].voters == 500000
    assert d[49].parts == {"городской округ город Краснодар": ["Карасунский внутригородской округ", "Центральный внутригородской округ"]}
    assert d[49].items == ["городской округ город Краснодар", "Тимашевский муниципальный район"]
    assert d[10].whole_municipalities_only and len(d[10].items) == 2


def test_district_file_has_every_non_disputed_district_with_a_source_label():
    fc = json.loads((DATA / "russia_districts.geojson").read_text(encoding="utf-8"))
    feats = fc["features"]
    assert len(feats) == 213 and len({f["properties"]["number"] for f in feats}) == 213
    counts = collections.Counter(f["properties"]["boundary"] for f in feats)
    assert set(counts) <= {"law", "law-split", "2016", "fabricated"}
    assert counts["fabricated"] <= 1            # only St Petersburg's Vostochny district has no source for its shape
    assert all(f["properties"]["approximate"] == (f["properties"]["boundary"] in ("law-split", "fabricated")) or
               f["properties"]["boundary"] == "2016" for f in feats)


def test_caucasus_republics_follow_their_municipal_borders():
    fc = json.loads((DATA / "russia_districts.geojson").read_text(encoding="utf-8"))
    by = {f["properties"]["number"]: f for f in fc["features"]}
    assert all(by[n]["properties"]["boundary"] == "law" for n in (10, 11, 12))      # Dagestan: whole raions and cities only
    regions = {f["id"]: shape(f["geometry"]) for f in json.loads((DATA / "russia_regions.geojson").read_text(encoding="utf-8"))["features"]}
    dag = unary_union([shape(by[n]["geometry"]) for n in (10, 11, 12)])
    assert dag.intersection(regions["republic_of_dagestan"]).area / regions["republic_of_dagestan"].area > 0.95
    # the three shapes tile Dagestan without overlapping each other
    assert sum(shape(by[a]["geometry"]).intersection(shape(by[b]["geometry"])).area for a, b in ((10, 11), (10, 12), (11, 12))) < 0.01 * dag.area


def test_district_shapes_are_valid_and_wound_for_d3():
    """d3 reads a counter-clockwise exterior as 'everything outside the shape', which paints the whole map: every ring must be clockwise."""
    from shapely.geometry.polygon import LinearRing

    for name in ("russia_districts.geojson", "russia_annexed_regions.geojson"):
        fc = json.loads((DATA / name).read_text(encoding="utf-8"))
        for f in fc["features"]:
            g = shape(f["geometry"])
            assert g.is_valid, (name, f["properties"])
            polys = g.geoms if hasattr(g, "geoms") else [g]
            assert not any(LinearRing(p.exterior.coords).is_ccw for p in polys), (name, f["properties"])
