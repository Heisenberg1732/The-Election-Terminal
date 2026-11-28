"""The official North Carolina and Florida early-vote adapters, the one-source-per-state merge and the nonadditive rules (fixtures from the real sources saved 2026-10-26; no network)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import early_vote_service as svc
from ingestion import official_early_vote as common
from ingestion import official_fl_early_vote as fl
from ingestion import official_nc_early_vote as nc

FIXTURES = Path(__file__).parent / "fixtures" / "early_vote"
NC_PAGE = (
    '<a href="https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/absentee_counts_state_20261103.csv">Statewide</a>'
    '<a href="https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/absentee_counts_county_20261103.csv">County</a>'
)
FL_PAGE = (
    "Election Date - 11/03/2026 "
    '<a href="https://electionfiles.floridados.gov/countyballotreportfiles/Stats_49894_VbmProvided.txt">a</a>'
    '<a href="https://electionfiles.floridados.gov/countyballotreportfiles/Stats_49894_VbmVoted.txt">b</a>'
    '<a href="https://electionfiles.floridados.gov/countyballotreportfiles/Stats_49894_EarlyVoted.txt">c</a>'
)


def _lines(name):
    return (FIXTURES / name).read_text(encoding="utf-8").splitlines()


# ---- North Carolina ------------------------------------------------------------------------------------------------------------------------------------------
def test_nc_discovery_requires_the_live_links():
    assert set(nc.discover(NC_PAGE)) == {nc.STATE_FILE, nc.COUNTY_FILE}
    with pytest.raises(common.OfficialSourceError):
        nc.discover("<html>moved</html>")


def test_nc_statewide_file_parses_party_categories_and_demographics_that_add_up():
    statewide, _none, demographics = nc.parse_rows(_lines("nc_counts_state.csv"), county_column=False)
    assert sum(statewide["inperson"].values()) == 1_523_135 and sum(statewide["returned"].values()) == 60_046      # real 2026-10-26 figures
    assert statewide["inperson"]["Democratic"] + statewide["returned"]["Democratic"] == 658_506
    for split in demographics.values():
        assert sum(split.values()) == 1_583_181                                                                    # gender / race / ethnicity each cover every ballot once
    assert "UNDESIGNATED" in demographics["gender"]                                                                # published as such, not redistributed


def test_nc_county_file_aggregates_by_county_and_registers_zero_categories():
    _s, counties, _d = nc.parse_rows(_lines("nc_counts_county.csv"), county_column=True)
    assert set(counties) == {"ALAMANCE", "DURHAM", "WAKE"}
    assert sum(counties["DURHAM"]["inperson"].values()) == 67_960 and sum(counties["DURHAM"]["returned"].values()) == 2_324


def test_nc_validation_catches_a_truncated_county_file_and_a_bad_split():
    statewide = {"inperson": {"Democratic": 10}}
    with pytest.raises(common.OfficialSourceError):
        nc.validate(statewide, {"A": {"inperson": {"Democratic": 6}}}, {})
    with pytest.raises(common.OfficialSourceError):
        nc.validate(statewide, {"A": {"inperson": {"Democratic": 10}}}, {"gender": {"F": 4}})
    nc.validate(statewide, {"A": {"inperson": {"Democratic": 4}}, "B": {"inperson": {"Democratic": 6}}}, {"gender": {"F": 4, "M": 6}})


def test_nc_unknown_request_types_and_columns_fail_loudly():
    with pytest.raises(common.OfficialSourceError):
        nc.parse_rows(["abs_request_type,party_cd,gender,race,ethnicity,0", "MYSTERY,DEM,F,W,N,5"], county_column=False)
    with pytest.raises(common.OfficialSourceError):
        nc.parse_rows(["a,b,c,d,e,f", "x"], county_column=False)


class FakeResponse:
    def __init__(self, text="", headers=None, status=200):
        self.text, self.headers, self.status_code = text, headers or {}, status

    def iter_lines(self, decode_unicode=False):
        return iter(self.text.encode("utf-8").splitlines())


@pytest.fixture(autouse=True)
def _no_spacing(monkeypatch):
    monkeypatch.setattr(common, "SPACING_SECONDS", 0.0)


def test_nc_build_stamps_the_files_last_modified_as_the_as_of():
    data = nc.build(page_html=NC_PAGE, state_lines=_lines("nc_counts_state.csv"), county_lines=_synthetic_county_lines(), modified={"a": "Mon, 26 Oct 2026 08:41:48 GMT"})
    assert data["states"]["NC"]["asOf"].startswith("2026-10-26T08:41:48") and data["states"]["NC"]["categories"]["returned"]["statewide"]


def _synthetic_county_lines():
    """A county file whose rows add up to the statewide fixture: the whole state in two 'counties'."""
    statewide, _n, _d = nc.parse_rows(_lines("nc_counts_state.csv"), county_column=False)
    rows = ["county_name,abs_request_type,party_cd,gender,race,ethnicity,0"]
    for category, parties in statewide.items():
        kind = "EARLY VOTING" if category == "inperson" else "CIVILIAN"
        code = {"Democratic": "DEM", "Republican": "REP", "No Party Affiliation": "UNA", "Other": "LIB"}
        for party, n in parties.items():
            half = n // 2
            rows += [f"ALAMANCE,{kind},{code[party]},FEMALE,ASIAN,UNDESIGNATED,{half}", f"WAKE,{kind},{code[party]},MALE,ASIAN,UNDESIGNATED,{n - half}"]
    return rows


def test_nc_a_truncated_county_file_is_refused_and_leaves_no_file(tmp_path):
    def get(url, **kwargs):
        if url == nc.PAGE:
            return FakeResponse(NC_PAGE)
        return FakeResponse((FIXTURES / ("nc_counts_state.csv" if url.endswith(nc.STATE_FILE) else "nc_counts_county.csv")).read_text(encoding="utf-8"))   # the 3-county sample cannot add up

    out = tmp_path / "nc.json"
    with pytest.raises(common.OfficialSourceError):
        nc.main(out, get=get, get_head=lambda url, **k: FakeResponse(headers={"Last-Modified": "Mon, 26 Oct 2026 08:41:48 GMT"}))
    assert not out.exists()


def test_nc_conditional_download_skips_unchanged_files(tmp_path):
    bodies = {nc.STATE_FILE: (FIXTURES / "nc_counts_state.csv").read_text(encoding="utf-8"), nc.COUNTY_FILE: chr(10).join(_synthetic_county_lines())}
    downloads = []

    def get(url, **kwargs):
        if url == nc.PAGE:
            return FakeResponse(NC_PAGE)
        downloads.append(url)
        return FakeResponse(bodies[url.rsplit("/", 1)[1]])

    modified = {"value": "Mon, 26 Oct 2026 08:41:48 GMT"}
    out = tmp_path / "nc.json"
    nc.main(out, get=get, get_head=lambda url, **k: FakeResponse(headers={"Last-Modified": modified["value"]}))
    assert len(downloads) == 2
    nc.main(out, get=get, get_head=lambda url, **k: FakeResponse(headers={"Last-Modified": modified["value"]}))          # same Last-Modified: no new download
    assert len(downloads) == 2 and json.loads(out.read_text(encoding="utf-8"))["states"]["NC"]["status"] == "ok"
    modified["value"] = "Tue, 27 Oct 2026 08:41:48 GMT"
    nc.main(out, get=get, get_head=lambda url, **k: FakeResponse(headers={"Last-Modified": modified["value"]}))
    assert len(downloads) == 4 and json.loads(out.read_text(encoding="utf-8"))["states"]["NC"]["asOf"].startswith("2026-10-27")


# ---- Florida -------------------------------------------------------------------------------------------------------------------------------------------------
def test_fl_discovery_and_parse_validate_the_real_reports():
    assert set(fl.discover(FL_PAGE)) == set(fl.FILES)
    with pytest.raises(common.OfficialSourceError):
        fl.discover(FL_PAGE.replace("11/03/2026", "11/05/2024"))
    state, counties, compiled = fl.parse((FIXTURES / "fl_VbmVoted.txt").read_text(encoding="utf-8"))
    assert state == {"Republican": 493_531, "Democratic": 591_224, "Other": 33_291, "No Party Affiliation": 260_580} and len(counties) == 67
    assert compiled.date().isoformat() == "2026-10-25"


def test_fl_build_labels_the_categories_with_their_definitions():
    files = {kind: (FIXTURES / f"fl_{kind}.txt").read_text(encoding="utf-8") for kind in fl.FILES}
    data = fl.build(files=files, modified={})
    cats = data["states"]["FL"]["categories"]
    assert set(cats) == {"returned", "inperson", "outstanding"} and "not yet returned" in cats["outstanding"]["definition"]
    assert cats["outstanding"]["statewide"]["Democratic"] == 454_936 and cats["returned"]["counties"]["Alachua"]["Democratic"] == 9_053


def test_fl_parse_rejects_inconsistent_rows():
    good = (FIXTURES / "fl_EarlyVoted.txt").read_text(encoding="utf-8")
    broken = good.replace("\t1,224,187\t", "\t1,224,188\t")
    with pytest.raises(common.OfficialSourceError):
        fl.parse(broken)
    wrong_election = good.replace("11/03/2026", "11/05/2024")
    with pytest.raises(common.OfficialSourceError):
        fl.parse(wrong_election)


# ---- merge: one source per state, never added -------------------------------------------------------------------------------------------------------------------
def _use(monkeypatch, civic, official):
    monkeypatch.setattr(svc, "early_vote_data", lambda: {"states": {"XX": civic} if civic else {}})
    monkeypatch.setattr(svc, "official_data", lambda: {"states": {"XX": official} if official else {}})


def _block(date, total, **extra):
    return {"snapshotDate": date, "statewide": {"Democratic": total}, "counties": {}, **extra}


def test_official_is_used_only_when_it_has_both_cast_categories_and_is_not_older(monkeypatch):
    civic = {"categories": {"requested": _block("2026-10-26", 9), "returned": _block("2026-10-26", 100), "inperson": _block("2026-10-26", 200)}}
    fresh = {"checkedAt": "c", "categories": {"returned": _block("2026-10-26", 90), "inperson": _block("2026-10-26", 210)}}
    _use(monkeypatch, civic, fresh)
    merged = svc.state_data_for("XX")["categories"]
    assert merged["returned"]["source"] == "official" and merged["inperson"]["source"] == "official" and merged["requested"]["source"] == "civicapi"
    stale = {"categories": {"returned": _block("2026-10-26", 90), "inperson": _block("2026-10-25", 210)}}
    _use(monkeypatch, civic, stale)
    assert {b["source"] for b in svc.state_data_for("XX")["categories"].values()} == {"civicapi"}          # never a mixture of vintages
    missing = {"categories": {"returned": _block("2026-10-27", 90)}}
    _use(monkeypatch, civic, missing)
    assert {b["source"] for b in svc.state_data_for("XX")["categories"].values()} == {"civicapi"}


def test_the_same_ballots_are_never_added_across_sources(monkeypatch):
    civic = {"categories": {"returned": _block("2026-10-26", 100), "inperson": _block("2026-10-26", 200)}}
    official = {"categories": {"returned": _block("2026-10-26", 100), "inperson": _block("2026-10-26", 200), "outstanding": _block("2026-10-26", 55)}}
    _use(monkeypatch, civic, official)
    record = svc._record(svc.state_data_for("XX"), None)
    assert record["cast"]["total"] == 300                                       # one source's returned + in-person; civicAPI's copy of the same ballots is not added
    assert "outstanding" not in svc.state_data_for("XX")["categories"]         # kept in the official file, never part of the cast sum


def test_demographics_pass_through_only_from_an_official_source(monkeypatch):
    official = {"asOf": "2026-10-26T08:41:00+00:00", "categories": {}, "demographics": {"basis": "ballots cast", "gender": {"FEMALE": 5, "MALE": 4}, "race": {}}}
    _use(monkeypatch, None, official)
    demographics = svc._official_demographics("XX")
    assert demographics["gender"] == {"FEMALE": 5, "MALE": 4} and demographics["asOf"].startswith("2026-10-26")
    _use(monkeypatch, None, None)
    assert svc._official_demographics("XX") is None


def test_history_reads_dated_snapshots_with_changes_and_flags_corrections(tmp_path):
    import gzip

    for day, returned, inperson in (("2026-10-25", 10, 100), ("2026-10-26", 30, 150), ("2026-10-27", 25, 150)):
        folder = tmp_path / "civicapi"
        folder.mkdir(exist_ok=True)
        payload = {"files": {"early_vote.json": {"states": {"NC": {"categories": {"returned": {"statewide": {"Democratic": returned}}, "inperson": {"statewide": {"Democratic": inperson}}}}}}}}
        with gzip.open(folder / f"{day}.json.gz", "wt", encoding="utf-8") as handle:
            json.dump(payload, handle)
    points = svc.history("NC", tmp_path)["sources"]["civicapi"]
    assert [p["cast"] for p in points] == [110, 180, 175]
    assert points[1]["change"] == 70 and points[1]["correction"] is False
    assert points[2]["change"] == -5 and points[2]["correction"] is True
    assert svc.history("ZZ", tmp_path)["sources"] == {}


def test_a_county_spelled_differently_by_two_categories_still_reads_as_one(tmp_path, monkeypatch):
    """NC's official categories spell counties in capitals while civicAPI's `requested` does not: each category is matched to County rows on its own, so cast still adds up per county."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.models.election import County, State

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="37", name="North Carolina", abbr="NC", timezone_ids="America/New_York"))
    geometry = json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]})
    db.add(County(fips="37001", state_fips="37", name="Alamance", geometry_geojson=geometry))
    db.commit()
    (tmp_path / "early_vote.json").write_text(json.dumps({"snapshotDate": "2026-10-26", "states": {"NC": {"categories": {
        "requested": {"snapshotDate": "2026-10-26", "statewide": {"Democratic": 5}, "counties": {"Alamance": {"Democratic": 5}}},
        "returned": {"snapshotDate": "2026-10-26", "statewide": {"Democratic": 1}, "counties": {"Alamance": {"Democratic": 1}}},
        "inperson": {"snapshotDate": "2026-10-26", "statewide": {"Democratic": 2}, "counties": {"Alamance": {"Democratic": 2}}}}}}}), encoding="utf-8")
    (tmp_path / "early_vote_official_nc.json").write_text(json.dumps({"states": {"NC": {"asOf": "2026-10-26T08:00:00+00:00", "checkedAt": "c", "status": "ok", "categories": {
        "returned": {"snapshotDate": "2026-10-26", "statewide": {"Democratic": 6, "Republican": 4}, "counties": {"ALAMANCE": {"Democratic": 6, "Republican": 4}}},
        "inperson": {"snapshotDate": "2026-10-26", "statewide": {"Democratic": 20, "Republican": 10}, "counties": {"ALAMANCE": {"Democratic": 20, "Republican": 10}}}}}}}), encoding="utf-8")
    monkeypatch.setattr(svc, "STATIC", tmp_path)
    svc._cache.clear()
    result = svc.state_geojson(db, "37", "lead")
    props = result["features"][0]["properties"]
    assert props["cast"]["total"] == 40 and props["leader"] == "dem" and props["requested"]["total"] == 5            # official returned + in-person, civicAPI requested, one county
    assert result["summary"]["counties_with_data"] == 1


def test_the_expected_early_share_is_withheld_once_this_years_early_ballots_exceed_the_baseline():
    base = {"total": 1000, "early": 400}
    assert svc.expected_early_share(base, 399) == 0.4
    assert svc.expected_early_share(base, 400) is None and svc.expected_early_share(base, 900) is None          # e.g. Connecticut: early voting did not exist in 2022
    assert svc.expected_early_share(base, None) == 0.4 and svc.expected_early_share(None, 5) is None


def test_unspecified_beside_real_party_counts_is_the_other_bucket_but_all_unspecified_is_no_party():
    ky = svc.bucket({"Democratic": 17401, "Republican": 11290, "Unspecified": 2612})
    assert ky["party_reported"] is True and ky["ind"] == 2612 and ky["dem"] == 17401
    assert svc.bucket({"Unspecified": 50})["party_reported"] is False                     # California / Georgia style: no party information
    assert svc.bucket({"Democratic": 0, "Republican": 0, "Unspecified": 9})["party_reported"] is False


def test_an_all_zero_nbc_party_split_beside_real_ballots_is_missing_not_zero():
    from app.services import nbc_early_vote_client as nbc

    facts = nbc.parse({"earlyVoteData": {"votesCast": 38664, "ballotRequests": 5, "dem": {"votesCast": 0}, "rep": {"votesCast": 0}, "other": {"votesCast": 0}}})
    assert facts["party_cast"] is None
    assert svc._nbc_public({"cast": 5, "party_cast": {"dem": 0, "rep": 0, "other": 0}})["party_cast"] is None


def test_nc_county_gender_is_split_by_county_and_ignores_non_ballot_rows():
    from ingestion import official_nc_early_vote as nc

    lines = [
        "county_name,abs_request_type,party_cd,gender,race,ethnicity,0",
        "ALAMANCE,EARLY VOTING,DEM,FEMALE,WHITE,NOT HISPANIC or NOT LATINO,10",
        "ALAMANCE,ONE-STOP,REP,MALE,WHITE,NOT HISPANIC or NOT LATINO,4",
        "ALAMANCE,CIVILIAN,UNA,,WHITE,NOT HISPANIC or NOT LATINO,2",
        "ALAMANCE,CIVILIAN,UNA,FEMALE,WHITE,NOT HISPANIC or NOT LATINO,0",
        "ALAMANCE,SOMETHING ELSE,UNA,FEMALE,WHITE,NOT HISPANIC or NOT LATINO,9",
        "ANSON,CIVILIAN,DEM,MALE,BLACK,NOT HISPANIC or NOT LATINO,3",
    ]
    assert nc.parse_county_gender(lines) == {"ALAMANCE": {"FEMALE": 10, "MALE": 4, "UNDESIGNATED": 2}, "ANSON": {"MALE": 3}}
