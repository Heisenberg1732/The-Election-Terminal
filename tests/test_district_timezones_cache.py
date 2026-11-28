import json

import pytest
from shapely.geometry import box, mapping
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.geo import timezone_boundary as tz
from app.models.election import County, District, District2024, State
from app.services import district_timezones as cache


def geometry(bounds):
    return json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": mapping(box(*bounds))}]})


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path)
    cache._CACHE.clear()
    tz._DISTRICT_ZONES_CACHE.clear()
    tz._COUNTY_SHAPES_CACHE.clear()
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        db.add(State(fips="99", name="Texas test", abbr="TX", timezone_ids="America/Chicago,America/Denver"))
        db.add_all([
            County(fips="99001", state_fips="99", name="East", timezone="America/Chicago", geometry_geojson=geometry((0, 0, 1, 1))),
            County(fips="99003", state_fips="99", name="West", timezone="America/Denver", geometry_geojson=geometry((1, 0, 2, 1))),
        ])
        for number, bounds in enumerate(((.1, .1, .9, .9), (.5, 0, 1.5, 1), (1.1, .1, 1.9, .9), (.999, 0, 2, 1)), 1):
            db.add(District(fips=f"99{number:02}", state_fips="99", district_number=f"{number:02}", name=str(number), is_at_large=False, geometry_geojson=geometry(bounds)))
        db.add(District2024(fips="9901", state_fips="99", district_number="01", name="old", is_at_large=False, geometry_geojson=geometry((1.1, .1, 1.9, .9))))
        db.commit()
        yield db
    engine.dispose()
    cache._CACHE.clear()
    tz._DISTRICT_ZONES_CACHE.clear()
    tz._COUNTY_SHAPES_CACHE.clear()


def test_exact_zones_and_sliver_rule_match_legacy_calculation(db):
    actual = cache.zones_for_state(db, "99", ["9901", "9902", "9903", "9904"])
    assert actual == {"9901": {"America/Chicago"}, "9902": {"America/Chicago", "America/Denver"}, "9903": {"America/Denver"}, "9904": {"America/Denver"}}
    for district, expected in actual.items():
        assert tz._compute_district_timezone_zones(db, "99", district, False) == expected
    assert cache.zones_for_state(db, "99", ["9901"], True)["9901"] == {"America/Denver"}


def test_new_process_uses_disk_without_intersection_work(db, monkeypatch):
    expected = cache.zones_for_state(db, "99", ["9901"])
    cache._CACHE.clear()
    tz._DISTRICT_ZONES_CACHE.clear()
    monkeypatch.setattr(tz, "_zones_for_geometry", lambda *_: (_ for _ in ()).throw(AssertionError("cache missed")))
    assert cache.zones_for_state(db, "99", ["9901"]) == expected
    assert tz.district_timezone_zones(db, "99", "9901") == {"America/Chicago"}


def test_county_timezone_and_district_geometry_changes_invalidate_cache(db):
    assert cache.zones_for_state(db, "99", ["9901"])["9901"] == {"America/Chicago"}
    db.get(County, "99001").timezone = "America/Denver"
    db.commit()
    assert cache.zones_for_state(db, "99", ["9901"])["9901"] == {"America/Denver"}
    db.get(County, "99001").timezone = "America/Chicago"
    db.get(District, "9901").geometry_geojson = geometry((1.1, .1, 1.9, .9))
    db.commit()
    assert cache.zones_for_state(db, "99", ["9901"])["9901"] == {"America/Denver"}


def test_corrupt_cache_rebuilds_and_missing_timezone_data_stays_unknown(db):
    (cache.CACHE_ROOT / "99-current.json").write_text("corrupted", encoding="utf-8")
    assert cache.zones_for_state(db, "99", ["9901"])["9901"] == {"America/Chicago"}
    for county in db.query(County).all():
        county.timezone = None
    db.commit()
    assert not cache.zones_for_state(db, "99", ["9901"])["9901"]
