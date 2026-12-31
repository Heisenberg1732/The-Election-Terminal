"""Read-only swing math, missing-data handling and compatible geographic units."""

from datetime import date, datetime
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.routes_swing_maps import router
from app.db import get_db
from app.models.election import (
    AlaskaHouseDistrict,
    AlaskaHouseDistrictHistoricalResult,
    Candidate,
    County,
    District,
    ElectionType,
    HistoricalCountyResult,
    HistoricalOfficeType,
    Office,
    OfficeType,
    Race,
    ResultSnapshot,
    State,
)
from app.services import metternich, swing_maps as swing
from tests.test_metternich import db as db


def box(x=0, width=1):
    return json.dumps({"type": "Polygon", "coordinates": [[[x, 0], [x + width, 0], [x + width, 1], [x, 1], [x, 0]]]})


def unit(db, key="45001", state="45", dem=40, rep=60):
    db.add(County(fips=key, state_fips=state, name=key, geometry_geojson=box()))
    db.add(
        HistoricalCountyResult(
            county_fips=key, source_county_fips=key, state_fips=state, year=2024, office_type=HistoricalOfficeType.PRESIDENT, dem_votes=dem, rep_votes=rep, source_url="https://example.test/certified"
        )
    )
    db.commit()


def votes(db, rid=1, key="45001", dem=60, rep=40, parties=("DEM", "REP"), round_number=None):
    candidates = []
    for party, count in zip(parties, (dem, rep)):
        candidate = Candidate(race_id=rid, name=party, party=party)
        db.add(candidate)
        db.flush()
        candidates.append(candidate)
        db.add(ResultSnapshot(race_id=rid, candidate_id=candidate.id, county_fips=key, votes=count, pct_reporting=0.8, timestamp=datetime(2026, 11, 4), round_number=round_number))
    db.commit()
    return candidates


@pytest.mark.parametrize("dem,rep,expected", [(60, 40, -40), (30, 70, 20), (40, 60, 0), (0, 100, 80)])
def test_two_party_margin_direction_and_real_zero(db, dem, rep, expected):
    unit(db)
    votes(db, dem=dem, rep=rep)
    before = db.query(ResultSnapshot).count()
    result = swing.comparison(db, "45", 1)
    assert result["units"][0]["swing_pp"] == expected
    assert db.query(ResultSnapshot).count() == before
    assert not db.new and not db.dirty and not db.deleted


def test_latest_snapshot_not_sum_batches_or_other_rounds(db):
    unit(db)
    candidates = votes(db)
    db.add_all(
        [
            ResultSnapshot(race_id=1, candidate_id=candidates[0].id, county_fips="45001", votes=65, pct_reporting=0.8, timestamp=datetime(2026, 11, 4, 1)),
            ResultSnapshot(race_id=1, candidate_id=candidates[0].id, county_fips="45001", votes=999, pct_reporting=0.8, timestamp=datetime(2026, 11, 4, 2), round_number=2),
            ResultSnapshot(race_id=1, candidate_id=candidates[1].id, county_fips=None, votes=9999, pct_reporting=0.8, timestamp=datetime(2026, 11, 4, 2)),
        ]
    )
    db.commit()
    row = swing.comparison(db, "45", 1)["units"][0]
    assert row["current"]["dem"] == 65 and row["current"]["rep"] == 40
    assert row["swing_pp"] == pytest.approx(100 * (40 - 65) / 105 - 20, abs=1e-6)


@pytest.mark.parametrize("dem,rep,parties", [(None, 40, ("DEM", "REP")), (0, 0, ("DEM", "REP")), (60, 40, ("IND", "REP"))])
def test_missing_unreported_and_independent_are_not_inferred(db, dem, rep, parties):
    unit(db)
    votes(db, dem=dem, rep=rep, parties=parties)
    row = swing.comparison(db, "45", 1)["units"][0]
    assert row["swing_pp"] is None and row["reason"]


def test_repeated_baselines_deduplicate_but_conflicts_stay_unavailable(db):
    unit(db)
    votes(db)
    duplicate = HistoricalCountyResult(
        county_fips="45001", source_county_fips="45001", state_fips="45", year=2024, office_type=HistoricalOfficeType.PRESIDENT, dem_votes=40, rep_votes=60, source_url="https://example.test/duplicate"
    )
    db.add(duplicate)
    db.commit()
    assert swing.comparison(db, "45", 1)["units"][0]["baseline"]["total"] == 100
    duplicate.dem_votes = 41
    db.commit()
    row = swing.comparison(db, "45", 1)["units"][0]
    assert row["swing_pp"] is None and "Conflicting" in row["reason"]


def test_house_split_county_not_compared_to_whole_county(db):
    unit(db, key="48001", state="48")
    votes(db, rid=4, key="48001")
    district = District(fips="4809", state_fips="48", district_number="09", name="District 9", geometry_geojson=box(width=0.5))
    db.add(district)
    db.commit()
    assert swing.comparison(db, "48", 4)["comparable_count"] == 0
    district.geometry_geojson = box(width=1)
    db.commit()
    assert swing.comparison(db, "48", 4)["comparable_count"] == 1


def test_township_matching_does_not_distribute_old_county_totals(db):
    db.add(State(fips="23", name="Maine", abbr="ME", timezone_ids="America/New_York"))
    db.commit()
    unit(db, key="2300100100", state="23")
    db.add(
        HistoricalCountyResult(
            county_fips=None, source_county_fips="23001", state_fips="23", year=2024, office_type=HistoricalOfficeType.PRESIDENT, dem_votes=999, rep_votes=999, source_url="https://example.test/county"
        )
    )
    db.commit()
    assert swing.baseline(db, "23", {"2300100100"})["2300100100"]["total"] == 100
    geo = swing.geography(db, "23")
    assert geo["unit_label"] == "Township" and geo["features"][0]["id"] == "2300100100"


def test_alaska_uses_house_districts_and_presidential_baseline(db):
    db.add(State(fips="02", name="Alaska", abbr="AK", timezone_ids="America/Anchorage"))
    db.add(AlaskaHouseDistrict(district_number="01", name="District 1", geometry_geojson=box()))
    db.add(AlaskaHouseDistrictHistoricalResult(district_number="01", year=2024, office_type=HistoricalOfficeType.PRESIDENT, dem_votes=60, rep_votes=40, source_url="https://example.test/ak"))
    db.commit()
    assert swing.geography(db, "02")["features"][0]["id"] == "01"
    assert swing.baseline(db, "02", {"01"})["01"]["margin"] == -20


def test_stored_feature_collection_and_bad_boundary_do_not_break_the_map(db):
    unit(db)
    county = db.get(County, "45001")
    county.geometry_geojson = json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": json.loads(box())}]})
    db.commit()
    assert swing.geography(db, "45")["features"][0]["geometry"]["type"] == "Polygon"
    county.geometry_geojson = '{"type":"not-a-geometry"}'
    db.commit()
    assert swing.geography(db, "45")["features"] == []


def test_api_rejects_wrong_year_state_and_primaries(db):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        assert client.get("/api/swing/45/race/2").status_code == 404
        assert client.get("/api/swing/48/race/1").status_code == 404
        assert client.get("/api/swing/99/races").status_code == 404
        db.get(Race, 1).election_date = date(2025, 11, 4)
        db.commit()
        assert client.get("/api/swing/45/race/1").status_code == 404
        assert not client.get("/api/swing/45/races").json()["races"]


def test_assistant_swing_baseline_is_fixed_2024_to_2026(db):
    result = metternich.resolve("show Texas swing maps", db, year=2027)
    assert result["action"]["path"] == "/?office=SWING_MAP&year=2026&state=48"
    assert metternich.resolve("show 2027 swing maps", db)["action"] is None
    assert metternich.resolve("show swing maps", db, country_iso3="JPN")["action"]["path"] == "/?office=SWING_MAP&year=2026"


def add_race(db, rid, kind=OfficeType.GOVERNOR, state="45", district=None, when=date(2026, 11, 3)):
    office = Office(type=kind, state_fips=state, district=district)
    db.add(office)
    db.flush()
    race = Race(id=rid, office_id=office.id, election_type=ElectionType.GENERAL, election_date=when)
    db.add(race)
    db.commit()
    return race


def test_general_trend_averages_contests_not_turnout_or_one_selected_race(db):
    unit(db)
    votes(db, dem=60, rep=40)  # margin -20
    add_race(db, 20)
    votes(db, rid=20, dem=3000, rep=7000)  # margin +40, much greater turnout
    result = swing.trend(db, "45")
    row = result["units"][0]
    assert row["current"]["margin"] == 10
    assert row["swing_pp"] == -10  # 2024 R+20 -> mean 2026 R+10
    assert row["current"]["dem_share"] == 45
    assert row["current"]["rep_share"] == 55
    assert row["current"]["contest_count"] == 2
    assert row["current"]["dem"] == 3060  # selections; not a unique-voter total
    assert "race_id" not in result
    assert not db.new and not db.dirty and not db.deleted


def test_general_trend_skips_missing_candidates_primary_old_year_and_independents(db):
    unit(db)
    votes(db)
    votes(db, rid=2, dem=1, rep=9999)  # primary
    add_race(db, 20, when=date(2025, 11, 4))
    votes(db, rid=20, dem=1, rep=9999)
    add_race(db, 21)
    votes(db, rid=21, dem=9999, rep=1, parties=("IND", "REP"))
    add_race(db, 22, kind=OfficeType.ATTORNEY_GENERAL)
    votes(db, rid=22, dem=500, rep=None)
    row = swing.trend(db, "45")["units"][0]
    assert row["current"]["contest_count"] == 1
    assert row["swing_pp"] == -40


def test_latest_reported_round_counts_once_and_is_not_selected_by_query(db):
    unit(db)
    votes(db, dem=60, rep=40)
    original = db.get(Race, 1)
    runoff = Race(id=20, office_id=original.office_id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 20), is_runoff=True)
    db.add(runoff)
    db.commit()
    votes(db, rid=20, dem=40, rep=60)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        first = client.get("/api/swing/45/trend?swingRace=1").json()
        second = client.get("/api/swing/45/trend?swingRace=20").json()
    assert first == second
    assert first["units"][0]["current"]["contest_count"] == 1
    assert first["units"][0]["swing_pp"] == 0


def test_house_parts_combine_only_with_whole_unit_coverage_and_count_once(db):
    unit(db, key="48001", state="48")
    votes(db, rid=4, key="48001", dem=60, rep=40)
    db.add(District(fips="4809", state_fips="48", district_number="09", name="District 9", geometry_geojson=box(width=0.5)))
    db.commit()
    initial = swing.trend(db, "48")
    assert initial["units"][0]["current"]["basis"] == "house_partial"
    assert initial["units"][0]["current"]["dem"] == 60
    add_race(db, 20, kind=OfficeType.HOUSE, state="48", district="10")
    votes(db, rid=20, key="48001", dem=20, rep=80)
    db.add(District(fips="4810", state_fips="48", district_number="10", name="District 10", geometry_geojson=box(x=0.5, width=0.5)))
    db.commit()
    row = swing.trend(db, "48")["units"][0]
    assert row["current"]["contest_count"] == 1
    assert row["current"]["dem"] == 80 and row["current"]["rep"] == 120
    assert row["swing_pp"] == 0
    add_race(db, 21, state="48")
    votes(db, rid=21, key="48001", dem=80, rep=20)
    row = swing.trend(db, "48")["units"][0]
    assert row["current"]["contest_count"] == 1
    assert row["current"]["basis"] == "local"
    assert row["swing_pp"] == -80


def test_general_trend_keeps_missing_baseline_gray(db):
    unit(db, dem=None)
    votes(db)
    row = swing.trend(db, "45")["units"][0]
    assert row["swing_pp"] is None and row["current"] is None


def test_house_district_totals_supply_an_indicator_without_inventing_county_votes(db):
    unit(db, key="48001", state="48")
    votes(db, rid=4, key=None, dem=60, rep=40)
    db.add(District(fips="4809", state_fips="48", district_number="09", name="District 9", geometry_geojson=box(width=0.5)))
    db.commit()
    data = swing.trend(db, "48")
    row = data["units"][0]
    assert row["swing_pp"] == -40
    assert row["current"]["basis"] == "house_district_proxy"
    assert row["current"]["dem"] is None and row["current"]["rep"] is None
    assert row["current"]["total"] is None
    assert row["current"]["district_count"] == 1
    assert data["house_indicator_count"] == 1


def test_district_indicators_synthesize_one_trend_but_never_replace_available_local_races(db):
    unit(db, key="48001", state="48")
    votes(db, rid=4, key=None, dem=80, rep=20)
    add_race(db, 20, kind=OfficeType.HOUSE, state="48", district="10")
    votes(db, rid=20, key=None, dem=20, rep=80)
    db.add_all(
        [
            District(fips="4809", state_fips="48", district_number="09", name="9", geometry_geojson=box(width=0.5)),
            District(fips="4810", state_fips="48", district_number="10", name="10", geometry_geojson=box(x=0.5, width=0.5)),
        ]
    )
    db.commit()
    row = swing.trend(db, "48")["units"][0]
    assert row["current"]["contest_count"] == 1 and row["current"]["district_count"] == 2
    assert row["swing_pp"] == -20
    add_race(db, 21, state="48")
    votes(db, rid=21, key="48001", dem=40, rep=60)
    row = swing.trend(db, "48")["units"][0]
    assert row["current"]["basis"] == "local" and row["current"]["contest_count"] == 1
    assert row["swing_pp"] == 0


def test_uncontested_house_district_is_not_a_two_party_indicator(db):
    unit(db, key="48001", state="48")
    votes(db, rid=4, key=None, dem=80, rep=20, parties=("IND", "REP"))
    db.add(District(fips="4809", state_fips="48", district_number="09", name="9", geometry_geojson=box()))
    db.commit()
    assert swing.trend(db, "48")["comparable_count"] == 0


def test_assistant_keeps_the_early_voting_map_on_2026_and_data_maps_on_the_year_shown(db):
    assert metternich.resolve("show early voting map", db, year=2027)["action"]["path"] == "/?office=EARLY_VOTE&year=2026"
    assert metternich.resolve("show 2027 early voting map", db)["action"] is None
    assert metternich.resolve("show voter registration map", db, year=2027)["action"]["path"] == "/?office=VOTER_REGISTRATION&year=2027"
