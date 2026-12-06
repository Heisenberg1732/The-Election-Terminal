"""The state legislative chamber seat bar: its sourced baseline reconciles seat for seat, and its live call counts come from accepted calls only."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
BALANCE = json.loads((DATA / "state_legislature_balance.json").read_text(encoding="utf-8"))
MANIFEST = {f"{s['fips']}_{c['key']}": c for s in json.loads((DATA / "legislative" / "manifest.json").read_text(encoding="utf-8"))["states"] for c in s["chambers"]}


def test_baseline_is_not_empty_and_skips_the_nonpartisan_legislature():
    assert len(BALANCE) > 50
    assert not any(key.startswith("31_") for key in BALANCE)           # Nebraska is nonpartisan


@pytest.mark.parametrize("key", sorted(BALANCE))
def test_every_chamber_baseline_reconciles(key):
    b, c = BALANCE[key], MANIFEST[key]
    assert b["totalSeats"] == c["seats_total"]
    assert 0 <= b["seatsUp"] - c["seats_up"] <= 4         # NCSL's count leaves out a special election held on the same ballot (Colorado, Florida, Wyoming, West Virginia, ...)
    parties = [b["democratic"], b["republican"], b["other"]]
    assert sum(p["before"] for p in parties) == b["totalSeats"]
    assert sum(p["up"] for p in parties) == b["seatsUp"]
    assert sum(p["notUp"] for p in parties) == b["totalSeats"] - b["seatsUp"]
    assert all(p["before"] == p["up"] + p["notUp"] and min(p.values()) >= 0 for p in parties)
    assert b["majoritySeats"] == b["totalSeats"] // 2 + 1


def test_call_counts_payload_is_well_formed_and_never_exceeds_the_seats():
    r = TestClient(app).get("/api/state/04/legislature/lower/call-counts")
    assert r.status_code == 200
    body = r.json()
    assert body["totalRaces"] >= body["calledDem"] + body["calledRep"] + body["calledOther"]
    assert body["uncalled"] == body["totalRaces"] - (body["calledDem"] + body["calledRep"] + body["calledOther"])
    assert r.headers["cache-control"] == "no-cache"


def test_unknown_state_or_chamber_is_a_404():
    client = TestClient(app)
    assert client.get("/api/state/99/legislature/lower/call-counts").status_code == 404
    assert client.get("/api/state/04/legislature/nonsense/call-counts").status_code == 404


def test_district_statuses_carry_election_results_for_the_general():
    districts = TestClient(app).get("/api/state/26/legislature/upper/statuses.json").json()["districts"]
    results = [d["election_result"] for d in districts.values() if d.get("election_result")]
    assert results and all(r["election_type"] == "GENERAL" and r["phase"] in {"upcoming", "awaiting", "live", "called", "mixed"} for r in results)


def test_every_chamber_with_a_seat_up_has_a_baseline():
    missing = [key for key, c in MANIFEST.items() if c["seats_up"] and key.split("_")[1] in ("upper", "lower") and not key.startswith("31_") and key not in BALANCE]
    assert not missing, f"no seat bar for {missing}"
