"""Stage 1 of CODEBASE_AUDIT.md: small deterministic failures (A02, A03, A24, A29, A30). Each test reproduces the audited failure on an isolated in-memory
database or file, never the owner's database."""
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State, ElectionType

ROOT = Path(__file__).resolve().parents[1]
EASTERN = ZoneInfo("America/New_York")


def _session_factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _senate_race(db, election_date, with_snapshot=False, final=False):
    db.add(State(fips="24", name="Maryland", abbr="MD", timezone_ids="America/New_York"))
    db.flush()
    office = Office(state_fips="24", type=OfficeType.SENATE, district=None)
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=election_date, status=RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    a = Candidate(race_id=race.id, name="Ann Able", party="DEM", incumbent=False)
    b = Candidate(race_id=race.id, name="Bob Baker", party="REP", incumbent=False)
    db.add_all([a, b])
    db.flush()
    if with_snapshot:
        now = datetime(2026, 11, 3, 23, 0, tzinfo=timezone.utc)
        db.add_all([
            ResultSnapshot(race_id=race.id, candidate_id=a.id, votes=600, vote_pct=0.6, pct_reporting=0.5, timestamp=now, is_final=final),
            ResultSnapshot(race_id=race.id, candidate_id=b.id, votes=400, vote_pct=0.4, pct_reporting=0.5, timestamp=now, is_final=final),
        ])
    db.commit()
    return race


# A02 -- the startup status-reconciliation sweep used Office without importing it.
def test_a02_full_status_reconciliation_sweep_runs():
    from app.services.race_calling_service import run_full_status_reconciliation_sweep

    factory = _session_factory()
    with factory() as db:
        _senate_race(db, date(2026, 11, 3))
    assert isinstance(run_full_status_reconciliation_sweep(factory), int)      # raised NameError: name 'Office' is not defined


# A03 -- the live-results ticker referenced a variable that does not exist when a race had snapshots.
@pytest.mark.parametrize("final,kind", [(False, "result_live"), (True, "result_called")])
def test_a03_ticker_result_items_for_a_race_with_snapshots(final, kind):
    from app.services import ticker_service

    factory = _session_factory()
    with factory() as db:
        _senate_race(db, date(2026, 11, 3), with_snapshot=True, final=final)
        items = ticker_service._result_items(db, datetime(2026, 11, 3, 20, 0, tzinfo=EASTERN))
    assert [i["kind"] for i in items] == [kind]
    assert "Ann Able" in items[0]["text"] and "Maryland" in items[0]["text"]


# A24 -- an out-of-range X-Election-Year header produced a 500 instead of a client error.
@pytest.mark.parametrize("value", ["99999999", "0", "1999", "2101"])
def test_a24_out_of_range_election_year_is_a_client_error(value):
    from app.main import app

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/states.geojson?office_type=GOVERNOR", headers={"X-Election-Year": value})
    assert resp.status_code in (400, 422), resp.status_code


def test_a24_supported_years_still_work():
    from app.main import app

    client = TestClient(app, raise_server_exceptions=False)
    for value in ("2026", "2027"):
        assert client.get("/api/states.geojson?office_type=GOVERNOR", headers={"X-Election-Year": value}).status_code == 200
    assert client.get("/api/states.geojson?office_type=GOVERNOR", headers={"X-Election-Year": "abc"}).status_code == 200      # not a year: the default cycle, as before


# A29 -- the Rhode Island refinement script's annotations name `shapely` without importing it (ruff F821).
@pytest.mark.skipif(shutil.which("ruff") is None and not Path(sys.executable).with_name("ruff.exe").exists(), reason="ruff not installed")
def test_a29_ri_refinement_script_has_no_undefined_names():
    ruff = shutil.which("ruff") or str(Path(sys.executable).with_name("ruff.exe"))
    out = subprocess.run([ruff, "check", "--select", "F821", "--no-cache", "--isolated", str(ROOT / "ingestion" / "refine_ri_coastline_noaa.py")],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout


def test_a30_every_frontend_country_clock_has_a_backend_headline_mapping():
    """The frontend's COUNTRY_CLOCKS keys and the backend's COUNTRY_SCOPE_NAMES must stay in step (the audit's Vietnam omission)."""
    import re

    from app.services.ticker_service import COUNTRY_SCOPE_NAMES

    js = (ROOT / "app" / "static" / "js" / "ticker.js").read_text(encoding="utf-8")
    block = js[js.index("const COUNTRY_CLOCKS = {"): js.index("};", js.index("const COUNTRY_CLOCKS = {"))]
    keys = set(re.findall(r"^\s{4}(\w+):\s*\[\[", block, re.M))
    assert keys and keys <= set(COUNTRY_SCOPE_NAMES), sorted(keys - set(COUNTRY_SCOPE_NAMES))
