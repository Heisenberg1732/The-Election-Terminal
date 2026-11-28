"""Latency repairs for House / state legislative maps: cacheable geometry, durable clip artifacts, no
request-path seeding, shared pending work."""
import json

import pytest
from fastapi.testclient import TestClient

from app.api import routes_map
from app.api import routes_state_legislative as sl
from app.geo import load_boundaries as lb
from app.main import app

client = TestClient(app)


def test_geometry_is_cacheable_and_revalidates_with_etag():
    r = client.get("/api/state/24/legislature/upper/geometry.geojson")
    assert r.status_code == 200
    assert "max-age" in r.headers["cache-control"] and r.headers["etag"]
    again = client.get("/api/state/24/legislature/upper/geometry.geojson", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    stale = client.get("/api/state/24/legislature/upper/geometry.geojson", headers={"If-None-Match": '"old"'})
    assert stale.status_code == 200
    # geometry carries no election data at all: selecting a race can never re-download it
    props = r.json()["features"][0]["properties"]
    assert set(props) == {"district_id", "name"}


def test_geometry_plus_statuses_equal_the_combined_endpoint():
    combined = client.get("/api/state/24/legislature/lower/districts.geojson").json()
    geom = client.get("/api/state/24/legislature/lower/geometry.geojson").json()
    st = client.get("/api/state/24/legislature/lower/statuses.json").json()
    assert [f["id"] for f in geom["features"]] == [f["id"] for f in combined["features"]]
    assert all(st["districts"][f["id"]] == f["properties"] for f in combined["features"])
    assert st["meta"] == combined["meta"]
    assert client.get("/api/state/24/legislature/lower/statuses.json").headers["cache-control"] == "no-cache"


def test_clip_artifact_is_written_reused_and_invalidated_by_version(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "CLIP_DIR", tmp_path)
    sl._CLIPPED_COUNTIES.clear()
    calls = []

    def fake_clip(fips, geometry):
        calls.append(fips)
        return [{"type": "Feature", "id": "24001", "geometry": geometry,
                 "properties": {"fips": "24001", "name": "Garrett", "has_results": False}}]

    monkeypatch.setattr(sl, "compute_county_clip", fake_clip)
    geom = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    first = sl._clipped_county_features("24", "upper", "001", geom)
    assert calls == ["24"] and sl._clip_path("24", "upper", "001").exists()
    sl._CLIPPED_COUNTIES.clear()  # a new process: the file answers, nothing is recomputed
    assert sl._clipped_county_features("24", "upper", "001", geom) == first and calls == ["24"]
    # a changed algorithm/boundary version makes the stored file stale
    sl._CLIPPED_COUNTIES.clear()
    monkeypatch.setattr(sl, "CLIP_VERSION", "clip-v-next")
    sl._clipped_county_features("24", "upper", "001", geom)
    assert len(calls) == 2


def test_failed_clip_is_not_cached_forever(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "CLIP_DIR", tmp_path)
    sl._CLIPPED_COUNTIES.clear()
    state = {"fail": True}

    def flaky(fips, geometry):
        if state["fail"]:
            raise RuntimeError("source unavailable")
        return [{"type": "Feature", "id": "x", "geometry": geometry, "properties": {"fips": "x", "name": "X", "has_results": False}}]

    monkeypatch.setattr(sl, "compute_county_clip", flaky)
    geom = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    with pytest.raises(RuntimeError):
        sl._clipped_county_features("24", "upper", "009", geom)
    assert not sl._clip_path("24", "upper", "009").exists()
    state["fail"] = False
    assert sl._clipped_county_features("24", "upper", "009", geom)[0]["id"] == "x"


def test_indexed_clip_matches_the_expected_counties():
    d = client.get("/api/state/24/legislature/upper/district/037/counties.geojson").json()
    assert {f["properties"]["name"] for f in d["features"]} >= {"Dorchester", "Talbot", "Wicomico", "Caroline"}
    assert all(f["geometry"]["type"] in ("Polygon", "MultiPolygon") for f in d["features"])


def test_house_district_geometry_is_rounded_cached_and_follows_reseeding():
    original = json.dumps({"type": "FeatureCollection", "features": [{"geometry": {"type": "Polygon", "coordinates": [[[-95.81525458497947, 30.036915758076397], [-95.8, 30.0], [-95.7, 30.1], [-95.81525458497947, 30.036915758076397]]]}}]})
    routes_map._DISTRICT_GEOMETRY_CACHE.clear()
    g = routes_map._district_geometry("4801", original, False)
    assert g["coordinates"][0][0] == [-95.81525, 30.03692]
    assert routes_map._district_geometry("4801", original, False) is g  # parsed once
    reseeded = original.replace("30.0]", "30.5]")
    assert routes_map._district_geometry("4801", reseeded, False) is not g  # a re-seeded boundary is picked up


def test_district_seed_stamp_skips_request_path_seeding(tmp_path, monkeypatch):
    monkeypatch.setattr(lb, "_DISTRICT_SEED_STAMP", tmp_path / "stamp.json")
    sig = lb._district_seed_signature("48")
    assert sig.startswith(lb.DISTRICT_SEED_CODE_VERSION)
    assert lb._read_seed_stamp() == {}
    lb._write_seed_stamp("48", sig)
    assert lb._read_seed_stamp()["48"] == sig
    monkeypatch.setattr(lb, "DISTRICT_SEED_CODE_VERSION", "seed-next")
    assert lb._district_seed_signature("48") != sig  # a code change invalidates the stamp
