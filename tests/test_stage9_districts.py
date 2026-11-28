"""Stage 9 of CODEBASE_AUDIT.md (A11): the House district list is split into immovable geometry (ETag, 304) and a small status document, and the original
combined response is assembled from cached geometry text instead of being re-encoded on every request. In-memory database, seeding patched out."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes_map
from app.db import Base, get_db
from app.main import app
from app.models.election import District, Office, OfficeType, State

SQUARE = [[[-100.123456789, 30.987654321], [-99.0, 30.987654321], [-99.0, 31.5], [-100.123456789, 31.5], [-100.123456789, 30.987654321]]]


def feature_collection(coords):
    return json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": coords}, "properties": {}}]})


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from app.services import district_overview
    monkeypatch.setattr(district_overview, "CACHE_ROOT", tmp_path)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        s.add(State(fips="99", name="Testland", abbr="TL", timezone_ids="America/Chicago"))
        s.add(District(fips="9901", state_fips="99", district_number="01", name="District 1", is_at_large=False, geometry_geojson=feature_collection(SQUARE), cook_pvi="R+5"))
        s.add(District(fips="9902", state_fips="99", district_number="02", name="District 2", is_at_large=False, geometry_geojson=feature_collection(SQUARE), cook_pvi="D+3"))
        s.add(Office(type=OfficeType.HOUSE, state_fips="99", district="01", is_key_race=True))
        s.commit()

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    monkeypatch.setattr(routes_map, "seed_districts_for_state", lambda db, fips: None)
    monkeypatch.setattr(routes_map, "seed_2024_districts_for_state", lambda db, fips: None)
    monkeypatch.setattr(routes_map, "_district_seed_token", lambda fips, use_2024: "seed-v2|1")
    routes_map._DISTRICT_PREPARED.clear()
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)
    routes_map._DISTRICT_PREPARED.clear()


def test_combined_response_keeps_its_shape_and_rounds_coordinates(client):
    body = client.get("/api/state/99/districts.geojson?office_type=HOUSE").json()
    assert body["type"] == "FeatureCollection" and [f["properties"]["fips"] for f in body["features"]] == ["9901", "9902"]
    props = body["features"][0]["properties"]
    assert set(props) == {"fips", "district_number", "name", "is_at_large", "cook_pvi", "status", "next_poll_close_et", "is_key_race", "poll_close_split"}
    assert props["is_key_race"] is True and body["features"][1]["properties"]["is_key_race"] is False
    assert body["features"][0]["geometry"]["coordinates"][0][0] != SQUARE[0][0]            # rounded, as before (_round_coords)


def test_split_endpoints_merge_to_exactly_the_combined_response(client):
    combined = client.get("/api/state/99/districts.geojson?office_type=HOUSE").json()
    geometry = client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE").json()
    statuses = client.get("/api/state/99/districts/statuses.json?office_type=HOUSE").json()["statuses"]
    for feature in geometry["features"]:
        feature["properties"].update(statuses[feature["properties"]["fips"]])
    assert geometry == combined


def test_geometry_revalidates_with_304_and_no_body(client):
    first = client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE")
    etag = first.headers["etag"]
    assert first.status_code == 200 and "max-age" in first.headers["cache-control"]
    second = client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE", headers={"If-None-Match": etag})
    assert second.status_code == 304 and second.content == b""
    changed = client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE", headers={"If-None-Match": '"something-else"'})
    assert changed.status_code == 200


def test_the_etag_changes_when_the_geometry_version_changes(client, monkeypatch):
    etag = client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE").headers["etag"]
    monkeypatch.setattr(routes_map, "_district_seed_token", lambda fips, use_2024: "seed-v2|2")
    assert client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE").headers["etag"] != etag


def test_statuses_are_small_uncached_and_geometry_free(client):
    r = client.get("/api/state/99/districts/statuses.json?office_type=HOUSE")
    assert r.headers["cache-control"] == "no-cache"
    assert set(r.json()["statuses"]) == {"9901", "9902"} and "coordinates" not in r.text
    assert set(r.json()["statuses"]["9901"]) == {"status", "next_poll_close_et", "is_key_race", "poll_close_split"}


def test_geometry_is_serialized_once_per_process_not_per_request(client, monkeypatch):
    client.get("/api/state/99/districts.geojson?office_type=HOUSE")
    calls = []
    real = routes_map._round_coords
    monkeypatch.setattr(routes_map, "_round_coords", lambda c: calls.append(1) or real(c))
    for _ in range(3):
        client.get("/api/state/99/districts.geojson?office_type=HOUSE")
        client.get("/api/state/99/districts/geometry.geojson?office_type=HOUSE")
    assert calls == []


def test_unknown_state_is_404_on_every_endpoint(client):
    for path in ("districts.geojson", "districts/geometry.geojson", "districts/statuses.json"):
        assert client.get(f"/api/state/98/{path}?office_type=HOUSE").status_code == 404


def test_overview_is_smaller_without_changing_stored_or_default_geometry(client):
    from contextlib import contextmanager
    import math
    from shapely.geometry import shape

    coords = [[-100 + math.cos(i * math.pi / 1000), 31 + math.sin(i * math.pi / 1000)] for i in range(2000)]
    coords.append(coords[0])
    original = feature_collection([coords])
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.get(District, "9901").geometry_geojson = original
        db.commit()
    full = client.get("/api/state/99/districts/geometry.geojson")
    overview = client.get("/api/state/99/districts/geometry.geojson?overview=true")
    a, b = full.json()["features"][0], overview.json()["features"][0]
    assert len(b["geometry"]["coordinates"][0]) < len(a["geometry"]["coordinates"][0])
    assert shape(b["geometry"]).is_valid
    assert abs(shape(b["geometry"]).area / shape(a["geometry"]).area - 1) < 0.001
    assert a["properties"] == b["properties"]
    assert full.headers["etag"] != overview.headers["etag"]
    assert client.get("/api/state/99/districts/geometry.geojson?overview=true", headers={"If-None-Match": overview.headers["etag"]}).status_code == 304
    assert client.get("/api/state/99/districts/geometry.geojson").json() == full.json()
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert db.get(District, "9901").geometry_geojson == original
