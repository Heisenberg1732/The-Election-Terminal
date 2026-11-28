"""Serbia's seat allocation (D'Hondt, 3% threshold, minority lists exempt with a 35% bonus below it) and the seat projection from a live count (app/services/seat_projection.py)."""
import json
from pathlib import Path

from app.services import seat_projection as sp
from app.services import vote_projection as vp
from ingestion.serbia_lists import MINORITY_2023

RESULTS = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "serbia_election_results.json"


def test_allocation_reproduces_the_real_december_2023_assembly():
    previous = json.loads(RESULTS.read_text(encoding="utf-8"))["previous"]
    nat = previous["national"]
    votes = {n: v["votes"] for n, v in nat["lists"].items()}
    seats = sp.allocate(votes, nat["voted"], minority={str(n) for n in MINORITY_2023})
    short = {n: v["short"] for n, v in previous["lists"].items()}
    assert {short[n]: s for n, s in seats.items()} == {
        "SNS": 129, "Serbia Against Violence": 65, "SPS": 18, "NADA": 13, "Mi – Glas iz naroda": 13, "SVM": 6, "SPP": 2, "SDA Sandžaka": 2, "Albanian (Kamberi)": 1, "Russian Party": 1,
    }
    assert sum(seats.values()) == 250


def test_a_list_below_the_threshold_wins_nothing_unless_it_is_a_minority_list():
    votes = {"a": 600_000, "b": 380_000, "small": 20_000, "minor": 20_000}          # 2% each of 1,020,000 voters
    seats = sp.allocate(votes, 1_020_000, seats=100, minority={"minor"})
    assert "small" not in seats and seats["minor"] >= 1
    assert sum(seats.values()) == 100


def test_the_minority_bonus_helps_only_while_below_the_threshold():
    votes = {"a": 500_000, "minor": 40_000}
    no_bonus = sp.allocate(votes, 540_000, seats=100, minority=set(), threshold=0.03)
    above = sp.allocate(votes, 540_000, seats=100, minority={"minor"}, threshold=0.03)       # 7.4%: above the threshold, so no bonus
    assert no_bonus == above
    below = sp.allocate({"a": 500_000, "minor": 10_000}, 540_000, seats=100, minority={"minor"}, threshold=0.03)
    plain = sp.allocate({"a": 500_000, "minor": 10_000}, 540_000, seats=100, minority=set(), threshold=0.0)
    assert below["minor"] >= plain["minor"]


def test_a_complete_count_gives_the_exact_allocation_with_no_range():
    out = sp.final_seats({"a": 600_000, "b": 400_000}, 1_000_000, seats=100)
    assert out["a"]["seats"] == 60 and out["a"]["low"] == out["a"]["high"] == 60 and out["a"]["chanceMajority"] == 1.0


def test_a_live_count_gives_a_range_and_a_majority_chance():
    units = [
        vp.ProjectionUnit("n", "north", {"a": 300_000, "b": 200_000}, 50, 100),
        vp.ProjectionUnit("s", "south", {"a": 150_000, "b": 250_000}, 50, 100),
    ]
    draws = vp.sample_final_votes(units, {"a": 450_000, "b": 450_000}, samples=200)
    assert len(draws) == 200
    out = sp.project_seats(draws, 0.03, seats=100)
    assert out["a"]["low"] <= out["a"]["seats"] <= out["a"]["high"]
    assert 0.0 <= out["a"]["chanceMajority"] <= 1.0
    assert out["a"]["high"] - out["a"]["low"] > 0                                   # a genuinely open count leaves the seats open


def test_a_nearly_complete_count_leaves_the_seats_almost_settled():
    units = [vp.ProjectionUnit("n", "north", {"a": 600_000, "b": 400_000}, 99, 100)]
    out = sp.project_seats(vp.sample_final_votes(units, {"a": 600_000, "b": 400_000}, samples=200), 0.0, seats=100)
    assert out["a"]["high"] - out["a"]["low"] <= 4


def test_sampling_is_repeatable():
    units = [vp.ProjectionUnit("n", "north", {"a": 300_000, "b": 200_000}, 50, 100)]
    assert vp.sample_final_votes(units, {"a": 300_000, "b": 200_000}, samples=20) == vp.sample_final_votes(units, {"a": 300_000, "b": 200_000}, samples=20)


# ---- Israel: Bader-Ofer, the live projection, and the CEC feed's no-voter pseudo-locality ---------------------------------------------------------------------------------
def test_bader_ofer_applies_the_threshold_and_fills_all_120_seats():
    votes = {"a": 1_100_000, "b": 850_000, "c": 500_000, "d": 80_000, "tiny": 50_000}          # d is 3.1% of 2.58M valid votes: below 3.25%
    seats = sp.bader_ofer(votes)
    assert "d" not in seats and "tiny" not in seats
    assert sum(seats.values()) == 120
    assert seats["a"] > seats["b"] > seats["c"]


def test_a_surplus_vote_agreement_can_move_a_leftover_seat_to_the_pair():
    votes = {"a": 1_000_000, "b": 600_000, "c": 330_000, "d": 330_000}
    apart = sp.bader_ofer(votes)
    paired = sp.bader_ofer(votes, agreements=[("c", "d")])
    assert sum(apart.values()) == sum(paired.values()) == 120
    assert paired.get("c", 0) + paired.get("d", 0) >= apart.get("c", 0) + apart.get("d", 0)


def test_israel_live_count_projects_seats_with_a_range_and_a_call_state(tmp_path, monkeypatch):
    from ingestion import batch_log
    from ingestion import build_israel_election_results as israel
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    results = {
        "isFinal": False, "isLive": True,
        "turnout": {"eligibleVoters": 6_800_000, "votesCast": 3_600_000, "disqualified": 20_000, "validVotes": 3_580_000, "localitiesReporting": 900},
        "parties": [{"name": n, "votes": v, "lastElectionSeats": s} for n, v, s in [
            ("A", 1_100_000, 32), ("B", 850_000, 24), ("C", 520_000, 14), ("D", 430_000, 12), ("E", 390_000, 11), ("F", 290_000, None)]],
    }
    for _ in range(3):
        out = israel.with_call_characterization(results)
    lists = out["seatProjection"]["lists"]
    assert sum(entry["seats"] for entry in lists.values()) in range(118, 123)            # medians of a 120-seat allocation
    assert lists["A"]["low"] <= lists["A"]["seats"] <= lists["A"]["high"]
    assert lists["F"]["previousSeats"] == 0                                              # no 2022 seats: all of its seats are a gain
    assert out["projection"]["state"] in ("PROJECTED", "UNCALLED")


def test_the_cec_external_envelope_pseudo_locality_does_not_reject_the_whole_feed():
    from app.services import israel_cec_client as cec
    rows = [
        {"שם ישוב": "real town", "סמל ישוב": 1, "בזב": 1000, "מצביעים": 700, "פסולים": 10, "כשרים": 690, "ל": 400, "מחל": 290},
        {"שם ישוב": "external envelopes", "סמל ישוב": 2, "בזב": 0, "מצביעים": 500, "פסולים": 5, "כשרים": 495, "ל": 200, "מחל": 295},
    ]
    parsed = cec._parse_locality_records(rows)
    assert [loc.code for loc in parsed] == [1, 2]


# ---- Spain: provincial D'Hondt projected from a live count -------------------------------------------------------------------------------------------------------
def _province(magnitude, votes, counted, total, blank=0):
    return {"seatMagnitude": magnitude, "parties": [{"name": n, "votes": v} for n, v in votes.items()], "blankBallots": blank, "countedUnits": counted, "totalUnits": total}


def test_spain_projects_seats_province_by_province_with_a_range():
    from app.services import spain_projection as spain
    provinces = {
        "A": _province(10, {"PP": 300_000, "PSOE": 250_000, "Vox": 80_000, "Regional": 40_000}, 80, 100),
        "B": _province(6, {"PP": 120_000, "PSOE": 200_000, "Vox": 30_000}, 50, 100),
    }
    block = spain.project_congress(provinces, samples=100)
    assert block["final"] is False and set(block["lists"]) == {"PP", "PSOE", "Vox", "Regional"}
    assert sum(entry["seats"] for entry in block["lists"].values()) in range(14, 19)                  # medians of 16 seats
    assert all(entry["low"] <= entry["seats"] <= entry["high"] for entry in block["lists"].values())
    assert block["lists"]["Regional"]["high"] <= 2                                                    # a regional list only has seats in the province it stands in


def test_spain_complete_count_is_the_exact_dhondt_allocation():
    from app.services import spain_projection as spain
    provinces = {"A": _province(5, {"PP": 500_000, "PSOE": 300_000, "Vox": 200_000}, 100, 100)}
    block = spain.project_congress(provinces)
    assert block["final"] is True
    assert {k: v["seats"] for k, v in block["lists"].items()} == {"PP": 3, "PSOE": 1, "Vox": 1}
    assert all(v["low"] == v["high"] for v in block["lists"].values())


def test_spain_never_projects_from_what_it_does_not_have():
    from app.services import spain_projection as spain
    unknown_magnitude = {"A": _province(None, {"PP": 1000, "PSOE": 900}, 10, 100)}
    assert spain.project_congress(unknown_magnitude) is None                                           # seat count comes from the decree, never guessed
    assert spain.project_congress({"A": {"seatMagnitude": 5, "parties": [], "countedUnits": None, "totalUnits": None}}) is None
    assert spain.largest_party_call(None) is None


def test_the_call_for_the_largest_party_needs_99_5_percent_and_a_count_past_too_early():
    from app.services import spain_projection as spain
    block = {"final": False, "lists": {"PP": {"seats": 150, "low": 140, "high": 160, "chanceMajority": 0.0, "chanceMost": 0.999}, "PSOE": {"seats": 110, "low": 100, "high": 120, "chanceMajority": 0.0, "chanceMost": 0.001}}}
    assert spain.largest_party_call(block)["state"] == "PROJECTED"
    assert spain.largest_party_call(block, too_early=True)["state"] == "UNCALLED"
    block["lists"]["PP"]["chanceMost"] = 0.9
    assert spain.largest_party_call(block)["state"] == "UNCALLED"
