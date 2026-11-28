"""Recorded-only affiliations, fuller county history, and source/date integrity."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import early_vote_service as svc
from ingestion import build_texas_full_primary_history as full

FIXTURES = Path(__file__).parent / "fixtures/early_vote_parties/full_primary"
NOW = datetime(2026, 10, 30, 23, tzinfo=timezone.utc)


@pytest.mark.parametrize("county,totals", [
    ("Harris", (952834, 292688, 159006, 501140)),
    ("Dallas", (553632, 223081, 81014, 249537)),
    ("Travis", (395806, 173781, 43511, 178514)),
    ("Tarrant", (520222, 154107, 116782, 249333)),
    ("Hidalgo", (149060, 52232, 15033, 81795)),
])
def test_full_history_uses_only_current_countywide_rows(county, totals):
    html = (FIXTURES / f"{full.COUNTIES[county]}.html").read_text(encoding="utf-8")
    row = full.parse_county(html, county, now=NOW)
    assert tuple(row[k] for k in ("total", "dem", "rep", "unknown")) == totals
    assert row["historyCoverage"] == "full_primary_2026"
    assert row["asOfDate"] == "2026-10-29"
    assert row["ind"] == 0


def test_rejects_unsupported_modeled_counties_wrong_cycle_and_broken_counts():
    text = (FIXTURES / "harris.html").read_text(encoding="utf-8")
    for county, html in [("Collin", text), ("Harris", text.replace("Nov 2026", "Nov 2024")),
                         ("Harris", text.replace("292688", "292689").replace("278147", "278148"))]:
        with pytest.raises(full.ProfileError):
            full.parse_county(html, county, now=NOW)


def test_full_history_replaces_county_without_adding_overlapping_rosters(monkeypatch):
    base = {"basis": "primary_history", "asOfDate": "2026-10-30", "counties": {
        "Harris": {"total": 819606, "dem": 175518, "rep": 102921, "ind": 0, "unknown": 541167},
        "Other": {"total": 100, "dem": 10, "rep": 20, "ind": 0, "unknown": 70}}}
    unchanged = copy.deepcopy(base)
    row = full.parse_county((FIXTURES / "harris.html").read_text(encoding="utf-8"), "Harris", now=NOW)
    def read(name):
        return {"states": {"TX": {"counties": {"Harris": row}} if name == "early_vote_texas_history.json" else base}}
    monkeypatch.setattr(svc, "_read", read)
    merged = svc.county_party_profiles("TX")
    assert merged["counties"]["Harris"]["total"] == 952834
    assert merged["counties"]["Harris"]["asOfDate"] == "2026-10-29"
    assert merged["counties"]["Other"] == base["counties"]["Other"]
    assert merged["asOfDates"] == ["2026-10-29", "2026-10-30"]
    assert base == unchanged  # no mutations of the shared cached dataset
    row["asOfDate"] = "2026-10-20"
    assert svc.county_party_profiles("TX")["counties"]["Harris"] == base["counties"]["Harris"]


def test_unchanged_county_download_keeps_valid_cache_and_date(tmp_path):
    row = full.parse_county((FIXTURES / "harris.html").read_text(encoding="utf-8"), "Harris", now=NOW)
    row["etag"] = '"county-v1"'
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"states": {"TX": {"counties": {"Harris": row}}}}))

    class Unchanged:
        status_code = 304

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def get(*args, **kwargs):
        assert kwargs["headers"]["If-None-Match"] == '"county-v1"'
        return Unchanged()

    data = full.main(only=["Harris"], out=path, get=get, now=NOW)
    assert data["report"]["failed"] == []
    assert data["states"]["TX"]["counties"]["Harris"]["asOfDate"] == row["asOfDate"]
    assert data["states"]["TX"]["counties"]["Harris"]["status"] == "ok"


@pytest.mark.parametrize("source", ["targetSmart", None, "unknown"])
def test_modeled_or_unverified_party_counts_are_not_exposed(source):
    data = {"cast": 100, "mail_cast": 40, "in_person_cast": 60, "party_source": source,
            "party_cast": {"dem": 50, "rep": 40, "other": 10}, "party_requested_pct": {"dem": 50, "rep": 40, "other": 10}}
    public = svc._nbc_public(data)
    assert public["cast"] == 100 and public["mail_cast"] == 40 and public["in_person_cast"] == 60
    assert public["party_cast"] is None and public["party_requested_pct"] is None
    assert data["party_cast"]["dem"] == 50  # raw provider data is retained
    assert svc._nbc_public({**data, "party_source": "state"})["party_cast"] == data["party_cast"]


def test_arkansas_other_is_retained_and_not_mistaken_for_a_party_lead(monkeypatch):
    raw = {"categories": {"inperson": {"snapshotDate": "2026-10-30", "statewide": {"Democratic": 7, "Republican": 2, "Other": 38},
                                       "counties": {"Pulaski": {"Democratic": 7, "Republican": 2, "Other": 38}}}}}
    monkeypatch.setattr(svc, "early_vote_data", lambda: {"states": {"AR": raw}})
    monkeypatch.setattr(svc, "official_data", lambda: {"states": {}})
    state = svc.state_data_for("AR")
    county = SimpleNamespace(fips="05119", name="Pulaski", geometry_geojson=json.dumps({"type": "FeatureCollection", "features": [{"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]}))
    props = svc._features([county], {"05119": "Pulaski"}, state, None)[0]["properties"]
    assert props["leader"] == "dem" and props["margin"] == pytest.approx(5 / 47)
    assert props["cast"] == {"total": 47, "dem": 7, "rep": 2, "ind": 38, "party_reported": True}
    assert props["party_context"]["basis"] == "optional_registration"
    assert svc._leader({"cast": {"total": 47, "party_reported": True, "dem": 0, "rep": 0, "ind": 47}}, major_only=True) is None
    assert svc._leader({"cast": {"total": 47, "party_reported": True, "dem": 2, "rep": 2, "ind": 43}}, major_only=True) == ("", 0)


@pytest.mark.parametrize("county_turnout", [True, False])
def test_texas_restores_statewide_estimates_without_county_party_allocation(monkeypatch, county_turnout):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db import Base
    from app.models.election import County, State

    nbc = {"cast": 100, "party_source": "targetSmart", "party_cast": {"dem": 40, "rep": 50, "other": 10}}
    monkeypatch.setattr(svc, "_nbc", lambda abbr: nbc)
    monkeypatch.setattr(svc, "nbc_data", lambda: {})
    monkeypatch.setattr(svc, "early_vote_data", lambda: {})
    monkeypatch.setattr(svc, "base_2022", lambda: {})
    raw = {"categories": {"inperson": {"statewide": {"Unspecified": 80}, "counties": {"Harris": {"Unspecified": 80}}}}}
    monkeypatch.setattr(svc, "state_data_for", lambda abbr: raw if county_turnout else None)
    def no_history(*args):
        pytest.fail("Texas should not attach partial primary histories to the turnout map")
    monkeypatch.setattr(svc, "_attach_party_profiles", no_history)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    geometry = json.dumps({"features": [{"geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]})
    try:
        with Session(engine) as db:
            db.add(State(fips="48", name="Texas", abbr="TX", timezone_ids="America/Chicago"))
            db.add(County(fips="48201", state_fips="48", name="Harris", geometry_geojson=geometry))
            db.commit()
            data = svc.state_geojson(db, "48")
        assert data["summary"]["nbc"]["party_cast"] == nbc["party_cast"]
        assert data["summary"]["nbc"]["party_estimated"] is True
        assert data["summary"]["county_party_profile"] is None
        props = data["features"][0]["properties"]
        assert not props["has_data"] and not props.get("leader") and "party_profile" not in props
        if county_turnout:
            assert props["cast"]["total"] == 80 and not props["cast"]["party_reported"]
        # Explicit opt-in cannot expose unknown classifications.
        assert svc._nbc_public({**nbc, "party_source": "unknown"}, allow_modeled_party=True)["party_cast"] is None
        assert svc._nbc_public(nbc)["party_cast"] is None
    finally:
        engine.dispose()
