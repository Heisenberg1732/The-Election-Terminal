"""Source identity, arithmetic, geography and repeat-import safeguards."""
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.election import Base, Candidate, ElectionType, Office, OfficeType, PrecinctSnapshot, Race, RaceStatus, State
from app.services.election_night_summary import displayed_general
from ingestion.build_arkansas_precinct_results import PrecinctCrosswalk, import_event


def feature(number, name, code=None):
    return {"type": "Feature", "properties": {"objectid": number, "county_fips": "067", "county_name": "Jackson", "precinct": name,
            "precinct_code_1": code or name, "edit_date": "20250707"},
            "geometry": {"type": "Polygon", "coordinates": [[[-92, 35], [-91.9, 35], [-91.9, 35.1], [-92, 35.1], [-92, 35]]]}}


@pytest.fixture()
def world():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    db.add(State(fips="05", name="Arkansas", abbr="AR", timezone_ids="America/Chicago"))
    office = Office(state_fips="05", type=OfficeType.SENATE)
    race = Race(office=office, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.CALLED)
    race.candidates = [Candidate(name="Ann Able", party="DEM"), Candidate(name="Bob Baker", party="REP")]
    db.add(race)
    db.commit()
    crosswalk = PrecinctCrosswalk({"features": [feature(1, "Precinct 001"), feature(2, "Precinct 002")]})
    yield db, race, crosswalk
    db.close()
    engine.dispose()


def rows(title="U.S. Senate", choices=("DEM Ann Able", "REP Bob Baker")):
    result = []
    for locid, location, values in [("05067", "Jackson", [35, 75]), ("1", "Jackson - Precinct 1", [30, 70]), ("2", "Jackson - Precinct 2", [5, 5])]:
        for candidate_id, name, votes in zip(["A", "B"], choices, values):
            result.append({"Contest ID": "contest", "Contest Name": title, "Location ID": locid, "Location Name": location,
                           "Candidate ID": candidate_id, "Candidate Name": name, "Candidate Votes": str(votes), "Total Votes": str(sum(values)),
                           "Total Precincts": "1", "Precincts Reporting": "1", "Precincts Partially Reporting": "0"})
    return result


def run(world, source=None, **kwargs):
    db, _, crosswalk = world
    return import_event(db, rows() if source is None else source, crosswalk, date(2026, 11, 3), "general", "https://example.test/official", **kwargs)


def test_county_aggregates_are_not_added_again_and_reimport_is_idempotent(world):
    db, race, _ = world
    result = run(world, apply=True)
    assert not result["rejected"] and result["snapshot_rows"] == 4
    stored = db.query(PrecinctSnapshot).all()
    assert sum(x.votes for x in stored) == 110
    assert sorted(x.vote_pct for x in stored) == [0.3, 0.5, 0.5, 0.7]
    assert not any(x.is_final or x.winner for x in stored)
    run(world, apply=True)
    assert db.query(PrecinctSnapshot).count() == 4
    assert race.status == RaceStatus.CALLED


def test_ambiguous_place_name_and_vote_center_are_never_guessed():
    crosswalk = PrecinctCrosswalk({"features": [feature(1, "01 - Mena"), feature(2, "02 - Mena")]})
    assert crosswalk.resolve("Jackson", "Mena")[0] is None
    assert crosswalk.resolve("Jackson", "7COC")[0] is None
    assert crosswalk.resolve("Jackson", "Precinct 1 - Mena")[0] == "05067AR1"
    assert crosswalk.resolve("Some other county", "01 - Mena")[0] is None


def test_native_numeric_codes_accept_descriptions_without_using_census_ordinal_codes():
    f = feature(1, "010")
    f["properties"]["vtdst20"] = "000099"
    crosswalk = PrecinctCrosswalk({"features": [f]})
    assert crosswalk.resolve("Jackson", "010 MAGNESS TWP")[0] == "05067AR1"
    assert crosswalk.resolve("Jackson", "Precinct 99")[0] is None


def test_inconsistent_source_county_total_refuses_the_contest(world):
    source = rows()
    source[0]["Candidate Votes"] = "999"
    result = run(world, source, apply=True)
    assert result["snapshot_rows"] == 0
    assert result["rejected"][0]["reason"] == "precinct totals do not reconcile with county totals"
    assert world[0].query(PrecinctSnapshot).count() == 0


def test_a_missing_candidate_does_not_make_a_one_sided_precinct(world):
    source = [r for r in rows() if " - " in r["Location Name"]]
    source = [r for r in source if not (r["Location ID"] == "2" and r["Candidate ID"] == "B")]
    result = run(world, source, apply=True)
    assert result["snapshot_rows"] == 2
    assert result["rejected"][0]["reason"] == "incomplete or duplicate candidate rows"


def test_primary_never_overwrites_general_and_unsupported_year_is_refused(world):
    result = run(world, rows(title="REP U.S. Senate"), apply=True)
    assert not result["snapshot_rows"]
    assert result["rejected"][0]["reason"] == "primary contest cannot populate general results"
    with pytest.raises(ValueError, match="stage/date"):
        import_event(world[0], rows(), world[2], date(2027, 11, 3), "general", "https://example.test")


def test_same_named_disconnected_polygon_parts_are_one_reporting_precinct():
    crosswalk = PrecinctCrosswalk({"features": [feature(1, "0205"), feature(2, "0205")]})
    assert len(crosswalk.features) == 1
    assert crosswalk.resolve("Jackson", "0205")[0] == "05067AR1"


def test_small_source_precinct_survives_display_precision_grid():
    f = feature(1, "Tiny precinct")
    f["geometry"] = {"type": "Polygon", "coordinates": [[[0, 0], [0.0000001, 0], [0.0000001, 0.0000001], [0, 0.0000001], [0, 0]]]}
    document = PrecinctCrosswalk({"features": [f]}).geometry()
    assert len(document["features"]) == 1
    assert document["meta"]["unsimplified_small_precincts"] == ["05067AR1"]


def test_regular_and_unexpired_term_have_separate_races_and_do_not_double_count(world):
    db, race, crosswalk = world
    race.office.type = OfficeType.STATE_LEG_LOWER
    race.office.district = "008"
    db.commit()
    special = rows("State Representative District 08 Special Election (Unexpired Term)")
    regular = rows("State Representative District 08", choices=("REP Chris Cole",))
    # One candidate's own source counts/denominator, including county aggregate.
    for r in regular:
        r["Contest ID"] = "regular"
        r["Total Votes"] = r["Candidate Votes"]
    result = run(world, special + regular, apply=True)
    assert not result["rejected"]
    db.flush()
    assert race.is_special
    new = db.get(Race, result["new_races"][0]["race_id"])
    assert not new.is_special and new.id != race.id
    assert [c.name for c in new.candidates] == ["Chris Cole"]
    assert [r.id for r in displayed_general([race, new])] == [new.id]
    # Existing special's candidate identities and call survive.
    assert {c.name for c in race.candidates} == {"Ann Able", "Bob Baker"}
    assert race.status == RaceStatus.CALLED


def test_dry_run_does_not_add_races_candidates_results_or_change_existing_flags(world):
    db, race, _ = world
    race.office.type = OfficeType.STATE_LEG_LOWER
    race.office.district = "008"
    db.commit()
    source = rows("State Representative District 08 Special Election (Unexpired Term)")
    regular = rows("State Representative District 08", choices=("REP Chris Cole",))
    for r in regular:
        r.update({"Contest ID": "regular", "Total Votes": r["Candidate Votes"]})
    result = run(world, source + regular)
    assert result["new_races"]
    assert not race.is_special
    assert db.query(Race).count() == 1 and db.query(Candidate).count() == 2
    assert db.query(PrecinctSnapshot).count() == 0


def test_federal_regular_and_special_seats_remain_separate(world):
    _, race, _ = world
    special = Race(id=987, office=race.office, office_id=race.office_id, election_type=ElectionType.GENERAL, is_special=True, is_runoff=False)
    assert set(r.id for r in displayed_general([race, special])) == {race.id, special.id}


def test_district_clipping_preserves_precinct_votes_without_area_allocation(world, tmp_path, monkeypatch):
    import json
    from shapely.geometry import box, mapping, shape
    from app.services import precinct_service
    from app.api.routes_precinct import precinct_collection

    db, race, crosswalk = world
    run(world, apply=True)
    document = crosswalk.geometry()
    # This district cuts both test precincts in half. Each contest's recorded
    # precinct votes stay intact; intersection area is never a vote estimator.
    path = tmp_path / 'precincts.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    monkeypatch.setattr(precinct_service, 'state_path', lambda *args, **kwargs: path)
    district = box(-92, 35, -91.95, 35.1)
    clipped = precinct_service.clipped_geometry('05', mapping(district), 2026)
    assert len(clipped['features']) == 2
    assert all(shape(f['geometry']).difference(district).area < 1e-12 for f in clipped['features'])
    response = precinct_collection(db, clipped, race)
    votes = [c['votes'] for f in response['features'] for c in f['properties']['candidates']]
    assert sum(votes) == 110
    assert response['precinct_coverage']['with_results'] == 2


def test_arkansas_current_geography_does_not_replace_historical_geography(tmp_path, monkeypatch):
    from app.geo import precinct_boundaries
    monkeypatch.setattr(precinct_boundaries, 'OUT_DIR', tmp_path)
    legacy = tmp_path / '05.json'
    official = tmp_path / '05_2026.json'
    official.write_text('{}', encoding='utf-8')
    assert precinct_boundaries.state_path('05', 2026) == official
    assert precinct_boundaries.state_path('05', 2024) == legacy
    assert precinct_boundaries.state_path('04', 2026) == tmp_path / '04.json'


def test_reported_zero_votes_do_not_invent_a_precinct_leader(world):
    from app.api.routes_precinct import precinct_collection
    source = rows()
    for row in source:
        row.update({'Candidate Votes': '0', 'Total Votes': '0'})
    run(world, source, apply=True)
    db, race, crosswalk = world
    response = precinct_collection(db, crosswalk.geometry(), race)
    for f in response['features']:
        assert f['properties']['leading_candidate'] is None
        assert f['properties']['leading_party'] is None
        assert all(c['votes'] == 0 for c in f['properties']['candidates'])


def test_prepared_congressional_clip_avoids_reopening_state_and_shapefiles(tmp_path, monkeypatch):
    import hashlib
    import json
    from app.services import precinct_service
    path = tmp_path / '05_2026.json'
    path.write_text('{}', encoding='utf-8')
    monkeypatch.setattr(precinct_service, 'state_path', lambda *args, **kwargs: path)
    signature = hashlib.sha256(f'native-congress-v1:{path}:{path.stat().st_mtime_ns}:0501'.encode()).hexdigest()
    artifact = tmp_path / 'clips' / f'congress-{signature}.json'
    artifact.parent.mkdir()
    expected = {'type': 'FeatureCollection', 'features': [feature(1, '001')]}
    artifact.write_text(json.dumps(expected), encoding='utf-8')
    def forbidden(*args, **kwargs):
        raise AssertionError('Cached congressional clip must not load statewide geometry')
    monkeypatch.setattr(precinct_service, 'geometry', forbidden)
    assert precinct_service.district_geometry('05', '0501', 2026) == expected
