"""The Early Voting Map's data: civicAPI client, builder, EAVS 2022 base, matching and the county GeoJSON (fixtures only, no network)."""
from __future__ import annotations

import json

import pytest

from app.services import civicapi_early_vote as civic
from app.services import early_vote_service as svc

from ingestion import build_eavs_2022


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload = status, payload

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def test_client_reads_state_documents_and_treats_404_and_error_bodies_as_nothing():
    body = {"snapshot_date": "2026-10-26", "statewide_total": {"Democratic": {"votes": 5}}, "regions": {"Alachua": {"Republican": {"votes": 3, "color": "#fff"}}}}
    doc = civic.fetch_state("FL", "returned", get=lambda *a, **k: FakeResponse(payload=body), sleep=lambda s: None)
    assert doc == {"snapshot_date": "2026-10-26", "statewide": {"Democratic": 5}, "regions": {"Alachua": {"Republican": 3}}}
    assert civic.fetch_state("XX", "returned", get=lambda *a, **k: FakeResponse(404, {}), sleep=lambda s: None) is None
    assert civic.fetch_state("XX", "returned", get=lambda *a, **k: FakeResponse(payload={"error": "invalid parameters"}), sleep=lambda s: None) is None
    with pytest.raises(civic.EarlyVoteFetchError):
        civic.fetch_state("XX", "returned", get=lambda *a, **k: FakeResponse(500, {}), sleep=lambda s: None)


def test_buckets_and_party_reporting():
    b = svc.bucket({"Democratic": 6, "Republican": 3, "No Party Affiliation": 2, "Other": 1})
    assert (b["total"], b["dem"], b["rep"], b["ind"], b["party_reported"]) == (12, 6, 3, 3, True)
    assert svc.bucket({"Unspecified": 10})["party_reported"] is False
    mixed = svc._combine([svc.bucket({"Democratic": 5}), svc.bucket({"Unspecified": 4})])
    assert mixed["total"] == 9 and mixed["party_reported"] is False         # a count without party makes the combined split unknowable


def test_large_other_share_does_not_discard_observed_party_counts():
    arkansas = {"categories": {"inperson": {"statewide": {"Democratic": 19, "Republican": 24, "Other": 231}, "counties": {"Pulaski": {"Democratic": 7, "Republican": 2, "Other": 38}}}}}
    record = svc._record(arkansas, "Pulaski")
    assert record["cast"]["total"] == 47 and record["cast"]["party_reported"] is True
    assert (record["cast"]["dem"], record["cast"]["rep"], record["cast"]["ind"]) == (7, 2, 38)
    assert svc._leader(record)[0] == "ind"  # Other/no affiliation is not silently allocated to D/R
    colorado = {"categories": {"inperson": {"statewide": {"Democratic": 30, "Republican": 25, "Other": 45}, "counties": {}}}}
    assert svc._record(colorado, None)["cast"]["party_reported"] is True                       # a real 45% independent share is kept


def test_county_counts_partial_flag(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.models.election import County, State

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="24", name="Maryland", abbr="MD", timezone_ids="America/New_York"))
    db.add(County(fips="24001", state_fips="24", name="Allegany", geometry_geojson=json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]})))
    db.commit()
    (tmp_path / "early_vote.json").write_text(json.dumps({"snapshotDate": "d", "states": {"MD": {"categories": {"returned": {"statewide": {"Democratic": 60, "Republican": 40}, "counties": {"Allegany": {"Democratic": 6, "Republican": 4}}}}}}}), encoding="utf-8")
    (tmp_path / "early_vote_nbc.json").write_text(json.dumps({"states": {"MD": {"cast": 180}}}), encoding="utf-8")
    monkeypatch.setattr(svc, "STATIC", tmp_path)
    svc._cache.clear()
    summary = svc.state_geojson(db, "24", "lead")["summary"]
    assert summary["county_coverage"] == pytest.approx(100 / 180) and summary["county_counts_partial"] is True      # mail only: the state's in-person count is not in its county files


def test_county_matching_is_unambiguous_and_never_guesses():
    counties = [("24005", "Baltimore"), ("24510", "Baltimore City"), ("51510", "Alexandria"), ("40079", "Le Flore"), ("29189", "St. Louis")]
    got = svc.match_counties(["Baltimore County", "Baltimore City", "Alexandria City", "LeFlore", "Saint Louis", "Nowhere"], counties)
    assert got == {"Baltimore County": "24005", "Baltimore City": "24510", "Alexandria City": "51510", "LeFlore": "40079", "Saint Louis": "29189"}


def test_eavs_parse_accepts_consistent_rows_and_marks_unusable_ones():
    header = "FIPSCode,Jurisdiction_Name,State_Full,State_Abbr,F1a,F1b,F1c,F1d,F1e,F1f,F1g,F1h\n"
    rows = (
        "0100100000,A COUNTY,Alabama,AL,1000,400,10,300,20,250,-88,20\n"      # parts add to 1000: early = 10+300+250 = 560
        "0100300000,B COUNTY,Alabama,AL,500,-99,-99,-99,-99,-99,-88,-99\n"     # nothing usable
        "0200000000,STATE,Alaska,AK,100,60,0,20,0,20,-88,0\n"
    )
    out = build_eavs_2022.parse(header + rows)
    assert out["AL"]["jurisdictions"] == {"0100100000": [1000, 560], "0100300000": [500, None]}
    assert out["AL"]["early"] == 560 and out["AL"]["valid_total"] == 1000 and out["AL"]["total"] == 1500
    assert out["AK"]["early"] == 40


def test_base_for_aggregates_to_the_county_row_and_refuses_partial_sums():
    base = {"total": 2000, "valid_total": 1500, "early": 700, "jurisdictions": {
        "0100100000": [1000, 560], "0100300000": [500, None], "0100500000": [400, 100], "0100500001": [8, None],
        "0900104720": [300, 90]}}
    assert svc._base_for(base, "01001") == {"total": 1000, "early": 560}
    assert svc._base_for(base, "01003") is None                              # its only jurisdiction was unusable
    assert svc._base_for(base, "01005") == {"total": 400, "early": 100}      # 8 of 408 unusable (<5%) is left out of both numbers
    assert svc._base_for(base, "0914004720") == {"total": 300, "early": 90}  # town rows match on the 5-digit town code
    assert svc._base_for(base, None, statewide=True) is None                 # valid_total is 75% of the total


def test_state_geojson_for_a_covered_and_an_uncovered_state(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.models.election import County, State

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([State(fips="12", name="Florida", abbr="FL", timezone_ids="America/New_York"), State(fips="36", name="New York", abbr="NY", timezone_ids="America/New_York")])
    square = json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]})
    db.add_all([County(fips="12001", state_fips="12", name="Alachua", geometry_geojson=square), County(fips="12003", state_fips="12", name="Baker", geometry_geojson=square),
                County(fips="36001", state_fips="36", name="Albany", geometry_geojson=square)])
    db.commit()
    (tmp_path / "early_vote.json").write_text(json.dumps({"snapshotDate": "2026-10-26", "source": {"url": "https://civicapi.org/early-vote"}, "states": {"FL": {"categories": {
        "requested": {"statewide": {"Democratic": 30, "Republican": 20}, "counties": {"Alachua": {"Democratic": 20, "Republican": 5}, "Baker": {"Democratic": 10, "Republican": 15}}},
        "returned": {"statewide": {"Democratic": 12, "Republican": 8}, "counties": {"Alachua": {"Democratic": 9, "Republican": 3}, "Baker": {"Democratic": 3, "Republican": 5}}},
        "inperson": {"statewide": {"Democratic": 8, "Republican": 12}, "counties": {"Alachua": {"Democratic": 2, "Republican": 4}}}}}}}), encoding="utf-8")
    (tmp_path / "early_vote_2022_base.json").write_text(json.dumps({"states": {"FL": {"total": 200, "valid_total": 200, "early": 100, "jurisdictions": {"1200100000": [120, 60], "1200300000": [80, 40]}}}}), encoding="utf-8")
    monkeypatch.setattr(svc, "STATIC", tmp_path)
    svc._cache.clear()

    cast = svc.state_geojson(db, "12", "lead")
    by_name = {f["properties"]["name"]: f["properties"] for f in cast["features"]}
    assert by_name["Alachua"]["cast"]["total"] == 18 and by_name["Alachua"]["cast"]["dem"] == 11 and by_name["Alachua"]["early_share_2022"] == 0.5
    assert by_name["Baker"]["cast"]["total"] == 8 and by_name["Baker"]["inperson"] is None            # Baker published no in-person count: nothing invented
    summary = cast["summary"]
    assert summary["cast"]["total"] == 40 and summary["early_share_2022"] == 0.5 and summary["cast_pct_of_2022"] == 0.2
    assert summary["counties_with_data"] == 2 and summary["published"] == ["inperson", "requested", "returned"]

    assert by_name["Alachua"]["leader"] == "dem" and by_name["Alachua"]["margin"] == pytest.approx((11 - 7) / 18)
    assert by_name["Baker"]["leader"] == "rep" and by_name["Baker"]["margin"] == pytest.approx((5 - 3) / 8)

    nothing = svc.state_geojson(db, "36", "cast")
    assert nothing["summary"]["has_data"] is False and nothing["features"][0]["properties"]["has_data"] is False
    assert svc.national_properties("NY") == {"has_early_vote_data": False}
    assert cast["summary"]["county_coverage"] is None and cast["summary"]["county_counts_partial"] is False        # no NBC figure in this fixture
    assert svc.state_geojson(db, "36", "lead")["summary"]["nbc"] is None
    assert svc.national_properties("FL")["early_vote_cast"] == 40


def test_endpoint_rejects_unknown_modes_and_states():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    assert client.get("/api/state/12/early-vote.geojson?mode=bogus").status_code == 400
    assert client.get("/api/state/99/early-vote.geojson?mode=lead").status_code == 404


def test_nbc_client_reads_the_statewide_early_vote_block():
    from app.services import nbc_early_vote_client as nbc

    document = {"earlyVoteLastModified": "Mon, 26 Oct 2026 23:30:21 GMT", "earlyVoteData": {
        "votesCast": 2785114, "ballotRequests": 2493614, "absentee": 1403569, "early": 1381545, "registered": 16181542, "pctEarlyVotesOfRegistered": 17, "partyAffiliationSource": "state",
        "dem": {"votesCast": 1023200}, "rep": {"votesCast": 1016561}, "other": {"votesCast": 528258},
        "ballotRequestedData": [{"name": "Party registration", "values": [{"value": 43, "description": "Democrats"}, {"value": 34, "description": "Republicans"}, {"value": 23, "description": "Other"}]}, {"name": "Age", "values": []}]}}
    facts = nbc.parse(document)
    assert facts["cast"] == 2785114 and facts["party_cast"] == {"dem": 1023200, "rep": 1016561, "other": 528258} and facts["party_requested_pct"] == {"dem": 43, "rep": 34, "other": 23}
    assert facts["party_source"] == "state" and facts["last_modified"].startswith("Mon, 26 Oct 2026")
    assert nbc.parse({}) is None and nbc.parse({"earlyVoteData": {"votesCast": 0, "ballotRequests": 0}}) is None
    assert nbc.fetch_state("New York", get=lambda *a, **k: FakeResponse(404, {}), sleep=lambda s: None) is None
    with pytest.raises(nbc.NbcEarlyVoteError):
        nbc.fetch_state("New York", get=lambda *a, **k: FakeResponse(503, {}), sleep=lambda s: None)


def test_nbc_age_and_gender_blocks_are_kept_as_published():
    from app.services import nbc_early_vote_client as nbc

    document = {"earlyVoteData": {"votesCast": 100, "ballotCastData": [
        {"name": "Party registration", "values": [{"value": 55, "description": "Democrats", "votes": "55"}]},
        {"name": "Age", "values": [{"value": 8, "description": "18-29", "votes": "8K"}, {"value": 0, "description": "Unknown", "votes": "0"}]},
        {"name": "Gender", "values": [{"value": 56, "description": "Women", "votes": "1.1M"}, {"value": 44, "description": "Men", "votes": "0.9M"}]},
        {"name": "Vote history", "values": [{"value": 81, "description": "Voted in 2022 and 2024"}]}]}}
    facts = nbc.parse(document)
    assert facts["demographics_cast"] == {"age": [{"label": "18-29", "pct": 8, "votes": "8K"}, {"label": "Unknown", "pct": 0, "votes": "0"}],
                                          "gender": [{"label": "Women", "pct": 56, "votes": "1.1M"}, {"label": "Men", "pct": 44, "votes": "0.9M"}]}
    assert facts["demographics_requested"] is None                            # absent stays absent
