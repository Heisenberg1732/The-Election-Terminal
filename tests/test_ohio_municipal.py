"""Ohio imports use real source structure; votes below are synthetic fixtures."""

import io
import json

import geopandas as gpd
import openpyxl
import pytest
from shapely.geometry import box

from app.geo.ohio_municipal_boundaries import reporting_units
from ingestion import ohio_municipal as ohio
from ingestion import municipal_expansion as expansion


SOURCE = dict(county_fips="39049", county_number=25, county="Franklin", stage="GENERAL", election_date="2026-11-03", url="https://county.example/2026.xlsx")


def workbook(*, bad_total=False, duplicate=False, negative=False, title="For Governor and Lieutenant Governor -"):
    w = openpyxl.Workbook()
    s = w.active
    s.append(["COUNTY NUMBER", "PRECINCT CODE", "PRECINCT NAME", "REGISTERED VOTERS", "TOTAL VOTERS", title, title])
    s.append([None] * 5 + ["Dem", "Rep"])
    s.append([None] * 5 + ["Dem Alex Alpha", "Rep Blair Beta"])
    s.append([25, "AAA", "COLUMBUS 01-A", 100, 75, -40 if negative else 40, 30])
    s.append([25, "AAA" if duplicate else "AAB", "COLUMBUS 01-B", 100, 50, 20, 25])
    s.append([25, "ZZZ", "COUNTY TOTALS", 200, 125, 61 if bad_total else 60, 55])
    output = io.BytesIO()
    w.save(output)
    return output.getvalue()


def test_precinct_columns_reconcile_before_town_aggregation():
    result = ohio.parse_export(workbook(), SOURCE)
    assert len(result) == 1
    assert result[0]["totals"] == [60, 55]
    assert result[0]["choices"][0]["name"] == "Alex Alpha"
    assert result[0]["precincts"] == [("COLUMBUS 01-A", [40, 30]), ("COLUMBUS 01-B", [20, 25])]


@pytest.mark.parametrize("kwargs", [{"bad_total": True}, {"duplicate": True}, {"negative": True}])
def test_bad_source_accounting_is_rejected(kwargs):
    with pytest.raises(ValueError):
        ohio.parse_export(workbook(**kwargs), SOURCE)


def test_wrong_county_cannot_be_imported():
    with pytest.raises(ValueError, match="county"):
        ohio.parse_export(workbook(), {**SOURCE, "county_number": 18})


def test_other_county_district_votes_reconcile_but_are_never_assigned_to_franklin():
    w = openpyxl.load_workbook(io.BytesIO(workbook()))
    s = w.active
    s.insert_rows(6)
    for i, v in enumerate([25, "other", "Madison County", None, None, 10, 15], 1):
        s.cell(6, i, v)
    s.cell(7, 6, 70)
    s.cell(7, 7, 70)
    b = io.BytesIO()
    w.save(b)
    source = {**SOURCE, "external_counties": ["Madison County"]}
    parsed = ohio.parse_export(b.getvalue(), source)[0]
    assert parsed["totals"] == [60, 55] and parsed["externalCountyVotes"] == [10, 15]
    assert parsed["sourceFooterTotals"] == [70, 70]
    assert all(not label.endswith(" County") for label, _ in parsed["precincts"])
    with pytest.raises(ValueError, match="external county"):
        ohio.parse_export(b.getvalue(), SOURCE)


def test_suffix_matching_is_exact_and_aliases_are_county_scoped(tmp_path, monkeypatch):
    from app.geo import municipal_boundaries

    f = tmp_path / "39.json"
    f.write_text(
        json.dumps(
            dict(
                features=[
                    dict(properties=dict(fips="3904918000", name="Columbus City", county_fips="39049", kind="city")),
                    dict(properties=dict(fips="3904931304", name="Grandview Heights City", county_fips="39049", kind="city")),
                ]
            )
        )
    )
    monkeypatch.setattr(municipal_boundaries, "state_path", lambda state: f)
    index = ohio.OhioMunicipalities("39")
    assert index.resolve("39049", "COLUMBUS 01-A") == "3904918000"
    assert index.resolve("39049", "GRANDVIEW-A") == "3904931304"
    assert index.resolve("39049", "COLUMBAS 01-A") is None
    assert index.resolve("39049", "COLUMBUS AND ANOTHER CITY 01-A") is None
    assert index.resolve("39035", "GRANDVIEW-A") is None


def test_city_and_separately_reporting_village_do_not_overlap_township():
    subs = gpd.GeoDataFrame([dict(STATEFP="39", COUNTYFP="049", COUSUBFP="00001", GEOID="3904900001", NAME="Example", NAMELSAD="Example township", ALAND=100, geometry=box(0, 0, 10, 10))], crs=4326)
    places = gpd.GeoDataFrame(
        [
            dict(STATEFP="39", PLACEFP="00002", NAME="Example City", NAMELSAD="Example City city", LSAD="25", ALAND=4, geometry=box(2, 2, 4, 4)),
            dict(STATEFP="39", PLACEFP="00003", NAME="Village", NAMELSAD="Village village", LSAD="47", ALAND=1, geometry=box(5, 5, 6, 6)),
        ],
        crs=4326,
    )
    counties = gpd.GeoDataFrame([dict(STATEFP="39", GEOID="39049", geometry=box(0, 0, 10, 10))], crs=4326)
    combined = reporting_units(subs, places, counties)
    assert len(combined) == 2  # unseparated village remains in township reporting area
    split = reporting_units(subs, places, counties, ["3904900003"])
    assert len(split) == 3
    shapes = list(split.geometry)
    assert sum(g.area for g in shapes) == pytest.approx(100)
    assert all(a.intersection(b).area == 0 for i, a in enumerate(shapes) for b in shapes[i + 1 :])


@pytest.mark.parametrize(
    "title,kind,district",
    [
        ("For U.S. Senator (UTE 1-3-29) -", "SENATE", None),
        ("Dem For State Senator (3rd District)", "STATE_LEG_UPPER", "3"),
        ("For State Representative (15th District)", "STATE_LEG_LOWER", "15"),
        ("For Representative to Congress (3rd District)", "HOUSE", "3"),
        ("State Issue 3 -", "BALLOT_MEASURE", "3"),
        ("For Secretary of State -", "SECRETARY_OF_STATE", None),
        ("For Auditor of State -", "OTHER_STATEWIDE", "auditor"),
        ("For Treasurer of State -", "OTHER_STATEWIDE", "treasurer"),
        ("For Justice of the Supreme Court (1-1-27) -", "OTHER_STATEWIDE", "supreme court"),
    ],
)
def test_ohio_race_types_and_district_identity(title, kind, district):
    actual = ohio.office_scope(title)
    assert actual[0].value == kind and actual[1] == district


def test_primary_party_cannot_match_a_general_race():
    from types import SimpleNamespace
    from app.models.election import OfficeType, ElectionType

    race = SimpleNamespace(office=SimpleNamespace(type=OfficeType.SENATE, district=None), election_type=ElectionType.GENERAL, party=None, candidates=[])
    matcher = expansion.RaceMatcher.__new__(expansion.RaceMatcher)
    matcher.races = [race]
    matcher.aliases = {}
    contest = dict(title="Dem For U.S. Senator", primary_party="DEM", choices=[dict(name="Alex Alpha", write_in=False)])
    assert ohio.match_contest(matcher, contest, "PRIMARY") == (None, {})


def test_publishing_ohio_geometry_preserves_other_navigation_assets(tmp_path, monkeypatch):
    from ingestion import prepare_navigation_geometry as nav

    source = tmp_path / "data/municipal_geo"
    target = tmp_path / "navigation"
    source.mkdir(parents=True)
    target.mkdir()
    feature = dict(type="Feature", geometry=box(0, 0, 1, 1).__geo_interface__, properties=dict(fips="3904918000", name="Columbus", county_fips="39049", votes=123))
    (source / "39.json").write_text(json.dumps(dict(type="FeatureCollection", features=[feature])))
    existing = dict(schema=1, assets={"municipal:26": {"url": "unchanged"}}, bundles={"counties": {"url": "keep"}})
    (target / "manifest.json").write_text(json.dumps(existing))
    monkeypatch.setattr(nav, "ROOT", tmp_path)
    monkeypatch.setattr(nav, "OUT", target)
    added = nav.publish_municipal_state("39")
    result = json.loads((target / "manifest.json").read_bytes())
    assert result["assets"]["municipal:26"] == existing["assets"]["municipal:26"]
    assert result["bundles"] == existing["bundles"] and "municipal:39" in result["assets"]
    geometry = json.loads((target / added["municipal:39"]["url"].rsplit("/", 1)[1]).read_bytes())
    assert "votes" not in geometry["features"][0]["properties"]


def test_ohio_api_uses_reported_votes_for_tiles_and_leaves_gaps_neutral(tmp_path, monkeypatch):
    from datetime import date, datetime, timezone
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db import Base, get_db
    from app.api import routes_municipal
    from app.models.election import Office, Race, Candidate, MunicipalSnapshot, OfficeType, ElectionType
    from app.services import municipal_service

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        session.add_all(
            [
                Office(id=1, state_fips="39", type=OfficeType.SENATE),
                Race(id=1, office_id=1, election_date=date(2026, 11, 3), election_type=ElectionType.GENERAL),
                Candidate(id=1, race_id=1, name="Alex Alpha", party="DEM"),
                Candidate(id=2, race_id=1, name="Blair Beta", party="REP"),
            ]
        )
        session.commit()
        for cid, votes in [(1, 60), (2, 40)]:
            session.add(
                MunicipalSnapshot(
                    race_id=1,
                    candidate_id=cid,
                    municipality_geoid="3904918000",
                    votes=votes,
                    vote_pct=votes / 100,
                    pct_reporting=1,
                    timestamp=datetime.now(timezone.utc),
                    is_final=False,
                    source_name="Fixture BOE",
                )
            )
        session.commit()
        features = [
            dict(type="Feature", geometry=box(i, 0, i + 1, 1).__geo_interface__, properties=dict(fips=gid, name=name, county_fips="39049", county_name="Franklin", kind="city"))
            for i, (gid, name) in enumerate([("3904918000", "Columbus City"), ("3904929106", "Gahanna City")])
        ]
        monkeypatch.setattr(municipal_service, "geometry", lambda *a: dict(type="FeatureCollection", features=features))
        monkeypatch.setattr(municipal_service, "population", lambda fips: dict(units={}))
        app = FastAPI()
        app.include_router(routes_municipal.router)
        app.dependency_overrides[get_db] = lambda: session
        with TestClient(app) as client:
            response = client.get("/api/state/39/municipalities.geojson?race_id=1")
        assert response.status_code == 200
        result = response.json()
        counted, gap = [f["properties"] for f in result["features"]]
        assert counted["treemap_weight"] == 100 and counted["treemap_weight_basis"] == "votes_reported"
        assert counted["has_results"] and not gap["has_results"]
        assert gap["treemap_weight"] is None and "candidates" not in gap
        assert result["municipal_coverage"]["with_results"] == 1
    finally:
        session.close()
        engine.dispose()
