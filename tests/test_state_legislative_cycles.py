"""The 2027 and 2028 state legislative cycles (ingestion/build_state_legislative_cycles.py) and the 2027 ballot measures."""
import csv
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services import ballot_summaries

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data" / "legislative"
client = TestClient(app)


def manifest(year):
    return json.loads((DATA / f"manifest_{year}.json").read_text(encoding="utf-8"))


def active_states(year):
    body = client.get(f"/api/state-legislative/states?year={year}", headers={"X-Election-Year": str(year)}).json()
    return {s["abbr"]: s for s in body["states"] if s["status"] == "ACTIVE"}


def statuses(year, fips, chamber):
    return client.get(f"/api/state/{fips}/legislature/{chamber}/statuses.json", headers={"X-Election-Year": str(year)}).json()


def test_2027_is_the_four_odd_year_legislatures():
    active = active_states(2027)
    assert set(active) == {"LA", "MS", "NJ", "VA"}
    assert active["LA"]["election_dates"] == ["2027-10-09"] and active["VA"]["election_dates"] == ["2027-11-02"]


def test_2028_has_every_other_state():
    active = active_states(2028)
    assert len(active) == 44 and not {"LA", "MS", "NJ", "VA", "AL", "MD"} & set(active)
    assert all(s["election_dates"] == ["2028-11-07"] for s in active.values())


def test_a_year_with_no_cycle_is_not_silently_switched():
    body = client.get("/api/state-legislative/states?year=2030").json()
    assert body["supported"] is False and all(s["status"] == "NONE" for s in body["states"])


def test_a_chamber_whose_seats_are_not_sourced_is_never_called_not_up():
    texas = next(s for s in manifest(2028)["states"] if s["abbr"] == "TX")
    upper = next(c for c in texas["chambers"] if c["key"] == "upper")
    assert upper.get("unsourced") and not upper.get("districts")
    assert {d["status"] for d in statuses(2028, "48", "upper")["districts"].values()} == {"UNKNOWN"}


def test_a_staggered_chamber_marks_exactly_the_listed_districts():
    dakota = next(s for s in manifest(2028)["states"] if s["abbr"] == "ND")
    lower = next(c for c in dakota["chambers"] if c["key"] == "lower")
    districts = statuses(2028, "38", "lower")["districts"]
    listed = {d.lstrip("0") for d in lower["districts"]}
    assert {k.lstrip("0") for k, v in districts.items() if v["status"] != "NOT_UP"} == listed
    assert 0 < len(listed) < len(districts)


def test_each_2027_ballot_measure_says_what_yes_and_no_mean():
    rows = list(csv.DictReader((ROOT / "ingestion" / "ballot_measures_2027.csv").open(encoding="utf-8")))
    assert {r["state_abbr"] for r in rows} == {"LA", "OK"}
    for row in rows:
        summary = ballot_summaries.summary_for(row["state_abbr"], row["ballot_id"])
        assert summary and summary["about"] and summary["yes"] and summary["no"], row["ballot_id"]
