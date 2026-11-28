"""State legislative elections: NCSL coverage manifest, Census district boundaries and the API."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import routes_state_legislative as sl
from app.main import app

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "legislative"
client = TestClient(app)


def manifest():
    return json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))


def test_manifest_matches_ncsl_overview():
    states = manifest()["states"]
    assert len(states) == 50
    with_contests = [s for s in states if any(c["seats_up"] > 0 for c in s["chambers"])]
    assert len(with_contests) == 46
    assert {s["abbr"] for s in states} - {s["abbr"] for s in with_contests} == {"LA", "MS", "NJ", "VA"}
    # NCSL: 88 chambers hold regular elections in 2026
    assert sum(1 for s in states for c in s["chambers"] if c["seats_up"] > 0) == 88


def test_no_upper_house_election_states_are_not_invented():
    by = {s["abbr"]: s for s in manifest()["states"]}
    for abbr in ("KS", "NM", "SC"):
        upper = next(c for c in by[abbr]["chambers"] if c["key"] == "upper")
        lower = next(c for c in by[abbr]["chambers"] if c["key"] == "lower")
        assert upper["seats_up"] == 0 and lower["seats_up"] > 0


def test_nebraska_is_one_unicameral_chamber():
    ne = next(s for s in manifest()["states"] if s["abbr"] == "NE")
    assert [c["key"] for c in ne["chambers"]] == ["legislature"]
    assert not (DATA / "31_lower.geojson").exists()
    assert not (DATA / "31_upper.geojson").exists()
    assert len(json.loads((DATA / "31_legislature.geojson").read_text(encoding="utf-8"))["features"]) == 49


def test_every_chamber_has_boundaries_and_distinct_ids():
    for s in manifest()["states"]:
        for c in s["chambers"]:
            fc = json.loads((DATA / f"{s['fips']}_{c['key']}.geojson").read_text(encoding="utf-8"))
            ids = [f["id"] for f in fc["features"]]
            assert ids and len(ids) == len(set(ids)), (s["abbr"], c["key"])
            assert all(not str(i).upper().startswith("Z") for i in ids)
            # a chamber never has more districts than seats
            assert len(ids) <= c["seats_total"] + 2 or s["abbr"] in {"NH", "MD", "SD", "ND"}, (s["abbr"], c["key"], len(ids))


def test_official_codes_and_same_number_upper_lower_stay_distinct():
    upper = json.loads((DATA / "02_upper.geojson").read_text(encoding="utf-8"))
    lower = json.loads((DATA / "02_lower.geojson").read_text(encoding="utf-8"))
    assert upper["features"][0]["id"] == "00A"  # Alaska Senate seats are lettered; native id kept verbatim
    assert any(f["id"] == "001" for f in lower["features"])  # leading zeros preserved
    vt = json.loads((DATA / "50_upper.geojson").read_text(encoding="utf-8"))
    assert "ADD" in {f["id"] for f in vt["features"]}  # lettered native ids preserved
    vh = json.loads((DATA / "50_lower.geojson").read_text(encoding="utf-8"))
    assert "A-1" in {f["id"] for f in vh["features"]}  # Vermont's multi-member house codes preserved


def _ring_area(ring):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]))


def test_polygons_are_wound_for_d3():
    # d3 needs clockwise exterior rings (negative shoelace area in lon/lat); the opposite fills the globe.
    # Every file, every ring: a single zero-area or wrongly wound sliver fills the whole map (seen in Michigan).
    for path in DATA.glob("*_*.geojson"):
        fc = json.loads(path.read_text(encoding="utf-8"))
        for f in fc["features"]:
            g = f["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
            for poly in polys:
                assert _ring_area(poly[0]) < 0, (path.name, f["id"])
                assert all(_ring_area(h) > 0 for h in poly[1:]), (path.name, f["id"])


def test_districts_are_clipped_to_land():
    # Maryland's districts must leave the Chesapeake Bay open: their union is smaller than the bay-filling
    # TIGERweb extents (land only, not land plus water).
    from shapely.geometry import shape
    from shapely.ops import unary_union

    fc = json.loads((DATA / "24_upper.geojson").read_text(encoding="utf-8"))
    land_deg2 = unary_union([shape(f["geometry"]) for f in fc["features"]]).area
    assert land_deg2 < 2.95  # square degrees; MD land is ~2.7, with the bay and Atlantic water ~3.4


def test_norm_joins_numeric_by_value_and_letters_as_is():
    assert sl._norm("001") == sl._norm("01") == "1"
    assert sl._norm("add") == "ADD"


def test_states_endpoint_marks_inactive_states_visibly():
    r = client.get("/api/state-legislative/states?year=2026&election_type=GENERAL").json()
    assert len(r["states"]) == 50
    inactive = {s["abbr"]: s for s in r["states"] if s["status"] == "NONE"}
    assert set(inactive) == {"LA", "MS", "NJ", "VA"}
    assert inactive["VA"]["reason"].startswith("No legislative elections in Virginia")
    ne = next(s for s in r["states"] if s["abbr"] == "NE")
    assert [c["key"] for c in ne["chambers"]] == ["legislature"]
    assert next(s for s in r["states"] if s["abbr"] == "KS")["chambers"][0]["key"] == "lower"


def test_unsupported_year_is_not_silently_switched():
    r = client.get("/api/state-legislative/states?year=2028").json()
    assert r["supported"] is False and all(s["status"] == "NONE" for s in r["states"])


def test_bad_election_type_rejected():
    assert client.get("/api/state-legislative/states?election_type=RUNOFF").status_code == 400


def test_chambers_and_unknown_chamber():
    r = client.get("/api/state/31/legislature/chambers").json()
    assert [c["key"] for c in r["chambers"]] == ["legislature"]
    assert r["chambers"][0]["districts_up"] == "unknown"  # staggered: 24 of 49 up, which ones isn't sourced
    assert client.get("/api/state/31/legislature/lower/districts.geojson").status_code == 404
    nh = client.get("/api/state/33/legislature/chambers").json()["chambers"]
    assert next(c for c in nh if c["key"] == "lower")["multi_member"] is True


def test_districts_without_race_data_never_invent_results():
    # Idaho's Wikipedia article carries no district-level boxes: real districts, no invented contests.
    d = client.get("/api/state/16/legislature/upper/districts.geojson").json()
    assert d["meta"]["districts_up"] == "all"
    assert {f["properties"]["status"] for f in d["features"]} == {"SCHEDULED"}
    assert not any(f["properties"]["has_results_source"] for f in d["features"])
    first = d["features"][0]["id"]
    races = client.get(f"/api/state/16/legislature/upper/district/{first}/races").json()
    assert races["races"] == [] and "sourced" in races["note"]


def test_no_regular_seats_are_all_not_up():
    d = client.get("/api/state/20/legislature/upper/districts.geojson").json()
    assert {f["properties"]["status"] for f in d["features"]} == {"NOT_UP"}


def test_alaska_state_house_uses_real_database_races():
    d = client.get("/api/state/02/legislature/lower/districts.geojson?election=GENERAL").json()
    if not d["features"][0]["properties"]["has_results_source"]:
        pytest.skip("no Alaska State House races loaded in this database")
    assert len(d["features"]) == 40
    races = client.get("/api/state/02/legislature/lower/district/003/races?election=PRIMARY").json()
    assert races["results_source"] == "database"
    assert {r["election_type"] for r in races["races"]} == {"PRIMARY"}
    # Alaska's upper chamber has no database contests: stays honest
    up = client.get("/api/state/02/legislature/upper/district/00A/races").json()
    assert up["races"] == []


def test_district_county_breakdown_is_clipped_and_never_carries_results():
    d = client.get("/api/state/24/legislature/upper/district/001/counties.geojson").json()
    assert {f["properties"]["name"] for f in d["features"]} == {"Garrett", "Washington", "Allegany"}
    assert all(f["properties"]["has_results"] is False for f in d["features"])
    assert d["meta"]["county_results_available"] is False
    assert client.get("/api/state/24/legislature/upper/district/999/counties.geojson").status_code == 404


def test_county_breakdown_for_a_district_inside_one_county_is_only_that_part():
    # New York Assembly 65 covers parts of New York (Manhattan) and Kings (Brooklyn) counties only.
    d = client.get("/api/state/36/legislature/lower/district/065/counties.geojson").json()
    assert {f["properties"]["name"] for f in d["features"]} == {"Kings", "New York"}


def test_town_level_state_district_breaks_down_by_town():
    d = client.get("/api/state/50/legislature/upper/district/ADD/counties.geojson").json()
    assert len(d["features"]) > 5 and "Brandon" in {f["properties"]["name"] for f in d["features"]}


def test_loaded_legislative_races_come_from_the_database_for_any_state():
    from app.db import SessionLocal
    from app.models.election import Office, OfficeType

    db = SessionLocal()
    try:
        if not db.query(Office).filter(Office.type == OfficeType.STATE_LEG_UPPER, Office.state_fips == "24").first():
            pytest.skip("state legislative races not loaded in this database")
    finally:
        db.close()
    d = client.get("/api/state/24/legislature/upper/districts.geojson?election=PRIMARY").json()
    assert d["features"][0]["properties"]["has_results_source"] is True
    r = client.get("/api/state/24/legislature/upper/district/037/races").json()
    assert {(x["election_type"], x["party"]) for x in r["races"]} >= {("PRIMARY", "DEM"), ("PRIMARY", "REP"), ("GENERAL", None)}
    assert all(x["candidates"] for x in r["races"])
    # Maryland's Senate seat numbers repeat in the House of Delegates' subdistricts: chambers stay separate
    lower = client.get("/api/state/24/legislature/lower/district/37B/races").json()
    assert lower["chamber"] == "lower"


def test_election_night_feeds_exclude_state_legislative_seats():
    from app.models.election import STATE_LEGISLATIVE_OFFICE_TYPES, OfficeType

    assert set(STATE_LEGISLATIVE_OFFICE_TYPES) == {OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER}


def test_district_counties_carry_the_selected_races_district_wide_result():
    races = client.get("/api/state/24/legislature/upper/district/037/races").json()["races"]
    dem = next((r for r in races if r["party"] == "DEM" and r["election_type"] == "PRIMARY"), None)
    if dem is None:
        pytest.skip("state legislative races not loaded in this database")
    d = client.get(f"/api/state/24/legislature/upper/district/037/counties.geojson?race_id={dem['id']}").json()
    assert d["meta"]["district_wide_result"] is True and d["meta"]["county_results_available"] is False
    for f in d["features"]:
        p = f["properties"]
        assert p["has_results"] and p["district_wide_only"] is True and p["leading_candidate"] == "Katie Clendaniel"
    # a race from another district is refused, never silently shown here
    other = client.get("/api/state/24/legislature/upper/district/001/races").json()["races"][0]
    assert client.get(f"/api/state/24/legislature/upper/district/037/counties.geojson?race_id={other['id']}").status_code == 404


def test_staggered_chamber_shades_every_district_from_loaded_data():
    from app.db import SessionLocal
    from app.models.election import Office, OfficeType

    db = SessionLocal()
    try:
        if not db.query(Office).filter(Office.type == OfficeType.STATE_LEG_UPPER, Office.state_fips == "39").first():
            pytest.skip("state legislative races not loaded in this database")
    finally:
        db.close()
    # Ohio's Senate: 17 of 33 seats up and 17 districts have loaded contests, so the other 16 are not on the ballot
    d = client.get("/api/state/39/legislature/upper/districts.geojson").json()
    statuses = [f["properties"]["status"] for f in d["features"]]
    assert d["meta"]["districts_up"] == "inferred"
    assert statuses.count("UPCOMING") == 17 and statuses.count("NOT_UP") == 16 and "UNKNOWN" not in statuses


def test_statewide_shading_uses_results_then_uncontested_then_incumbent_party():
    from app.db import SessionLocal
    from app.models.election import Office, OfficeType

    db = SessionLocal()
    try:
        if not db.query(Office).filter(Office.type == OfficeType.STATE_LEG_LOWER, Office.state_fips == "24").first():
            pytest.skip("state legislative races not loaded in this database")
    finally:
        db.close()
    d = client.get("/api/state/24/legislature/lower/districts.geojson").json()
    by = {f["id"]: f["properties"] for f in d["features"]}
    p = by["003"]  # three Democratic incumbents (Fair, Simpson, Kerr) and a contested general
    assert p["incumbent_party"] == "DEM" and {i["name"] for i in p["incumbents"]} >= {"Kris Fair", "Karen Simpson"}
    assert not p.get("has_results")  # the general hasn't been held: never a made-up result
    # every district carries one of: a result, an uncontested party, an incumbent party, or nothing (orange)
    for props in by.values():
        if props.get("has_results"):
            assert props["leading_party"]
        assert props.get("incumbent_party", "x") in {"DEM", "REP", "MIXED", "x"} or props["incumbent_party"]
