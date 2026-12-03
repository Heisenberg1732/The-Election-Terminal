"""The 2028 seat bars: what each party keeps without an election plus what is on the ballot adds up to each chamber."""
import json
from pathlib import Path

import pytest

from ingestion import build_us_balance_2028 as builder

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"


def read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name,total", [("us_senate_balance_2028.json", 100), ("us_house_balance_2028.json", 435)])
def test_the_published_figures_add_up(name, total):
    data = read(name)
    other = (data.get("other") or {}).get("notUp", 0)
    assert data["year"] == 2028 and data["totalSeats"] == total
    assert data["democratic"]["notUp"] + data["republican"]["notUp"] + other + data["seatsUp"] == total


def test_the_senate_bar_is_the_2026_chamber_less_the_seats_on_the_2028_ballot():
    baseline = {"totalSeats": 100, "seatsUp": 35, "majoritySeats": 51, "democratic": {"notUp": 33}, "republican": {"notUp": 32}}
    holders = ["DEM"] * 16 + ["REP"] * 19
    balance = builder.senate_balance(baseline, 22, 13, 0, holders)
    assert (balance["democratic"]["notUp"], balance["republican"]["notUp"], balance["seatsUp"]) == (39, 26, 35)
    with pytest.raises(RuntimeError):
        builder.senate_balance(baseline, 20, 13, 0, holders)                    # a 2026 chamber with seats still undecided is not published


def test_each_seat_on_the_ballot_names_its_holder():
    table = "intro\n|-\n! [[#Alabama|Alabama]]\n| {{Sortname|Katie|Britt}}\n| {{Party shading/Republican}} | Republican\n|-\n! [[#Colorado|Colorado]]\n| {{Sortname|Michael|Bennet}}\n| {{Party shading/Democratic}} | Democratic\n"
    assert builder.holders(table) == ["REP", "DEM"]
    with pytest.raises(RuntimeError):
        builder.holders("x\n|-\n! [[#Ohio|Ohio]]\n| no party cell\n")
