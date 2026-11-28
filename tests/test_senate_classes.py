import csv
from pathlib import Path

from app.api.routes_map import senate_election_title
from app.models.election import Office, OfficeType, State

CSV = Path(__file__).resolve().parents[1] / "ingestion" / "senate_classes.csv"


def _office(name, cls, special):
    return Office(type=OfficeType.SENATE, state=State(fips="00", name=name, abbr="XX"),
                  senate_class=cls, is_special_election=special)


def test_regular_title():
    assert senate_election_title(_office("Virginia", "II", False)) == "2026 Virginia Class II Senate Election"


def test_special_title():
    assert senate_election_title(_office("Ohio", "III", True)) == "2026 Ohio Class III Special Senate Election"


def test_no_class_means_no_title():
    assert senate_election_title(_office("Maine", None, False)) is None


def test_csv_covers_35_races_with_only_ohio_and_florida_special():
    rows = list(csv.DictReader(open(CSV, encoding="utf-8")))
    assert len(rows) == 35
    assert {r["state_abbr"] for r in rows if r["is_special"] == "true"} == {"OH", "FL"}
    assert all(r["senate_class"] in ("II", "III") for r in rows)
