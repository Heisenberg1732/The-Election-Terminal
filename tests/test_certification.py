"""Certified results (app/services/certification.py, static/js/certified_results.js): which elections count as certified, when each is looked up, and
that every country map names its election. Nothing here asks the network."""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import ElectionType, Office, OfficeType, Race, State
from app.services import certification as cert

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"
NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
REGISTRY = {"usPrimariesBefore": "2026-11-03", "us": [], "countries": [{"key": "SWE:2026-09-13"}]}


def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="09", name="Connecticut", abbr="CT", timezone_ids="America/New_York"))
    for number, kind in ((1, OfficeType.HOUSE), (2, OfficeType.GOVERNOR)):
        db.add(Office(id=number, type=kind, state_fips="09", district="01" if kind == OfficeType.HOUSE else None))
        db.add(Race(id=number, office_id=number, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3),
                    final_check_completed_at=datetime(2026, 11, 20)))
    db.add(Race(id=3, office_id=2, election_type=ElectionType.PRIMARY, election_date=date(2026, 8, 11)))
    db.commit()
    return db


def record(election, *races):
    return {"data": {"id": election, "races": [{"id": name, "final_observed": {"at": at, "source": "https://example.org/canvass"} if at else None} for name, at in races]}}


def index(details, calls=None):
    def fetch(url, params=None):
        if calls is not None:
            calls.append((url, params))
        if params:
            if params["country"] != "US":
                return {"data": []}
            return {"data": [{"id": "us-midterms-2026-ct", "date": "2026-11-03", "subdivision": "US-CT", "level": "state"}]}
        return details[url.rsplit("/", 1)[-1]]
    return fetch


def run(db, tmp_path, fetch, now=NOW):
    return cert.check_pass(db, now, fetch=fetch, pause=lambda _: None, registry=REGISTRY, status_path=tmp_path / "status.json")


def test_primaries_before_the_general_are_certified_and_the_general_waits():
    db = session()
    view = cert.state_view(db, "09", REGISTRY, {"certified": {}})
    assert view == {"raceIds": [3], "offices": [], "primaries": True}
    assert cert.national_offices(db, REGISTRY, {"certified": {}}) == []


def test_first_look_is_thirty_days_after_then_daily():
    item = {"key": "US-CT:2026-11-03", "date": date(2026, 11, 3)}
    assert not cert.is_due(item, {"checks": {}}, datetime(2026, 12, 2, 23, tzinfo=timezone.utc))
    assert cert.is_due(item, {"checks": {}}, datetime(2026, 12, 3, 0, tzinfo=timezone.utc))
    looked = {"checks": {item["key"]: {"lastChecked": NOW.isoformat()}}}
    assert not cert.is_due(item, looked, NOW + timedelta(hours=23))
    assert cert.is_due(item, looked, NOW + timedelta(hours=24))


def test_a_state_is_confirmed_office_by_office_and_checked_daily_until_all_are(tmp_path):
    db = session()
    partial = {"us-midterms-2026-ct": record("us-midterms-2026-ct", ("house", "2026-11-26T00:00:00Z"), ("governor", None))}
    assert "US-CT:2026-11-03" in run(db, tmp_path, index(partial))
    status = cert.load_status(tmp_path / "status.json")
    assert status["certified"]["US-CT:2026-11-03"]["offices"] == ["HOUSE", "HOUSE_SPECIAL"]
    assert cert.state_view(db, "09", REGISTRY, status)["raceIds"] == [1, 3]
    # the House race's final check ran before the certification, so it is read once more; the Governor's is left alone
    assert [r.final_check_completed_at is None for r in db.query(Race).filter(Race.id.in_([1, 2])).order_by(Race.id)] == [True, False]
    calls = []
    assert run(db, tmp_path, index(partial, calls), NOW + timedelta(hours=2)) == [] and calls == []
    complete = {"us-midterms-2026-ct": record("us-midterms-2026-ct", ("house", "2026-11-26T00:00:00Z"), ("governor", "2026-12-05T00:00:00Z"))}
    assert run(db, tmp_path, index(complete), NOW + timedelta(days=1)) == ["US-CT:2026-11-03"]
    calls = []
    run(db, tmp_path, index(complete, calls), NOW + timedelta(days=3))
    assert not any(params and params["country"] == "US" for _, params in calls)       # found: the check has stopped


def test_not_released_stays_unconfirmed_and_a_refusal_leaves_it_unmarked(tmp_path):
    db = session()
    nothing = {"us-midterms-2026-ct": record("us-midterms-2026-ct", ("house", None), ("governor", None))}
    assert run(db, tmp_path, index(nothing)) == []
    assert cert.load_status(tmp_path / "status.json")["checks"]["US-CT:2026-11-03"]["attempts"] == 1

    def refused(url, params=None):
        raise cert.RateLimited()

    assert run(db, tmp_path, refused, NOW + timedelta(days=1)) == []
    assert cert.load_status(tmp_path / "status.json")["checks"]["US-CT:2026-11-03"]["attempts"] == 1


def test_a_country_needs_every_race_seen():
    item = {"key": "NZL:2026-11-07", "date": date(2026, 11, 7)}
    assert cert.judge(item, [record("a", ("house", None))["data"]]) is None
    assert cert.judge(item, [record("a", ("house", "2026-11-27T00:00:00Z"), ("other", None))["data"]]) is None
    assert cert.judge(item, [record("a", ("house", "2026-11-27T00:00:00Z"))["data"]])["certifiedOn"] == "2026-11-27"


def test_a_builder_can_record_an_official_declaration(tmp_path):
    cert.record_certification("MEX:2027-06-06", "2027-06-13", "https://example.org/acta", status_path=tmp_path / "s.json")
    assert "MEX:2027-06-06" in cert.country_keys(REGISTRY, cert.load_status(tmp_path / "s.json"))


def test_the_registry_is_well_formed():
    registry = json.loads(cert.REGISTRY_PATH.read_text(encoding="utf-8"))
    for row in registry["countries"]:
        iso3, day = row["key"].split(":")
        assert iso3 in cert.ISO2 and date.fromisoformat(day) and row["authority"]
    for row in registry["us"]:
        assert len(row["state"]) == 2 and row["source"].startswith("https://") and date.fromisoformat(row["certifiedOn"]) >= date.fromisoformat(row["date"])


def test_every_country_map_names_its_election():
    app = "".join(p.read_text(encoding="utf-8") for p in sorted(JS.glob("*.js")))     # a country map may live in its own file
    script = (JS / "certified_results.js").read_text(encoding="utf-8")
    maps = set(re.findall(r'activeCountryMap = "([a-z]+)"', app))
    named = set(re.findall(r"^    ([a-z]+): \(\) =>", script, re.M))
    assert len(maps) >= 30
    assert maps - named == set(), f"country maps with no election in certified_results.js: {sorted(maps - named)}"


def test_certified_united_states_views_show_no_count_progress():
    script = (JS / "certified_results.js").read_text(encoding="utf-8")
    assert "if (unitedStates || !incomplete(elements))" in script            # every block goes in the U.S.; elsewhere a partial one stays
    assert 'sleg.chamber === "upper" ? "STATE_LEG_UPPER" : "STATE_LEG_LOWER"' in script

