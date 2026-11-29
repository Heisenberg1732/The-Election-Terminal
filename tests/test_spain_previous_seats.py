"""The 2023 seats Spain's live rows are compared with (ingestion/build_spain_previous_seats.py)."""
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_each_chamber_adds_up_to_the_seats_elected_in_2023():
    previous = load("spain_previous_seats.json")
    assert sum(previous["congress"]["national"].values()) == 350
    assert sum(previous["senate"]["national"].values()) == 208


def test_every_province_is_compared_and_lists_that_changed_shape_are_not_guessed():
    previous = load("spain_previous_seats.json")["congress"]["provinces"]
    provinces = load("spain_election_results.json")["congress"]["provinces"]
    assert set(previous) == set(provinces)
    for ident, seats in previous.items():
        assert sum(seats.values()) <= provinces[ident]["seatMagnitude"] + 1, provinces[ident]["name"]
    navarre = next(previous[i] for i, p in provinces.items() if p["name"].startswith("Navarra"))
    assert navarre["UPN-PP"] == 2 and "PP" not in navarre
    madrid = next(previous[i] for i, p in provinces.items() if p["name"] == "Madrid")
    assert "F. AMPLIO" not in madrid and "PODEMOS" not in madrid      # Sumar's Madrid seats cannot be divided between this year's lists


def test_senate_constituencies_are_compared_under_this_years_list_names():
    previous = load("spain_previous_seats.json")["senate"]["provinces"]
    constituencies = load("spain_election_results.json")["senate"]["constituencies"]
    named = {row["name"]: previous.get(ident) for ident, row in constituencies.items()}
    assert named["Madrid"]["PP"] == 3 and named["Madrid"]["SDP"] == 1
    assert named["Barcelona"]["PSOE"] == 3 and named["Barcelona"]["ERC-EH BILDU"] == 1
    assert named["Navarra"]["UPN-PP"] == 1 and named["Navarra"]["SDP"] == 3 and "PP" not in named["Navarra"]
    assert named["Formentera"] is None
    for ident, seats in previous.items():
        assert sum(seats.values()) == constituencies[ident]["seats"], constituencies[ident]["name"]
