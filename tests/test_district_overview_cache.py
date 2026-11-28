import json

from app.services import district_overview as overview


def source(size=1):
    return json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {
        "type": "Polygon", "coordinates": [[[0, 0], [size, 0], [size, size], [0, size], [0, 0]]]}}]})


def test_disk_cache_survives_process_cache_reset_and_invalidates_source_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(overview, "CACHE_ROOT", tmp_path)
    original = overview.from_geojson
    first = overview.geometry_texts("99", False, [("9901", source())])
    monkeypatch.setattr(overview, "from_geojson", lambda *_: (_ for _ in ()).throw(AssertionError("cache should avoid parsing source")))
    assert overview.geometry_texts("99", False, [("9901", source())]) == first
    monkeypatch.setattr(overview, "from_geojson", original)
    changed = overview.geometry_texts("99", False, [("9901", source(2))])
    assert changed != first
    assert overview.geometry_texts("99", True, [("9901", source())]) == first
    assert len(list(tmp_path.glob("*.json"))) == 2  # old and current boundaries kept separate


def test_corrupt_cache_or_unwritable_cache_does_not_break_map(tmp_path, monkeypatch):
    monkeypatch.setattr(overview, "CACHE_ROOT", tmp_path)
    (tmp_path / "99-current.json").write_text("broken", encoding="utf-8")
    expected = overview.geometry_texts("99", False, [("9901", source())])
    blocked = tmp_path / "file-instead-of-directory"
    blocked.write_text("x", encoding="utf-8")
    monkeypatch.setattr(overview, "CACHE_ROOT", blocked)
    assert overview.geometry_texts("99", False, [("9901", source())]) == expected
