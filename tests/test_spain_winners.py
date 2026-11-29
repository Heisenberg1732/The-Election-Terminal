"""Who is projected elected in Spain's closed lists (spain_projection.seat_chances) and the official candidate lists behind the names."""
import json
from pathlib import Path

from app.services import spain_live_client, spain_projection

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"


def province(pct, rows, seats=3):
    return {"seatMagnitude": seats, "pctCounted": pct, "parties": [{"id": i, "votes": v} for i, v in rows]}


def test_a_finished_count_is_exact_dhondt():
    chances = spain_projection.seat_chances({"p": province(100, [("a", 600), ("b", 400)])})
    assert chances == {"p": {"a": [1.0, 1.0], "b": [1.0]}}


def test_an_early_count_names_nobody_and_a_close_last_seat_stays_open():
    assert spain_projection.seat_chances({"p": province(10, [("a", 600), ("b", 400)])}) == {}
    chances = spain_projection.seat_chances({"p": province(50, [("a", 60_000), ("b", 30_100), ("c", 100)], seats=2), "q": province(50, [("a", 10), ("b", 5)])})["p"]
    assert chances["a"][0] >= 0.995 and 0.05 < chances["b"][0] < 0.95


def test_senators_are_projected_only_when_clear_and_enough_is_counted():
    def seat(pct):
        return {"seats": 1, "pctCounted": pct, "candidates": [{"candidateId": "a", "votes": 70_000}, {"candidateId": "b", "votes": 30_000}]}
    assert spain_projection.senate_chances({"early": seat(10), "done": seat(100)}) == {}
    assert spain_projection.senate_chances({"s": seat(60)})["s"]["a"] >= 0.995


def test_the_live_feed_carries_a_projection_and_a_call():
    congress = {"pctCounted": 90.0, "provinces": {"p": {"seatMagnitude": 5, "pctCounted": 90.0, "parties": [{"id": "1", "name": "A", "votes": 60_000}, {"id": "2", "name": "B", "votes": 25_000}]}}}
    senate = {"pctCounted": 30.0, "constituencies": {
        "x": {"seats": 4, "pctCounted": 30.0, "candidates": [{"candidateId": f"{p}{i}", "abbrev": p, "votes": v - i} for p, v in (("A", 5_000), ("B", 3_000)) for i in range(3)]},
        "y": {"seats": 1, "pctCounted": None, "candidates": []}}}
    data = {"congress": congress, "senate": senate}
    spain_live_client.add_projections(data, {})
    assert data["congress"]["projection"]["state"] == "PROJECTED" and data["congress"]["projection"]["candidate"] == "A"
    assert data["congress"]["seatProjection"]["lists"]["A"]["seats"] == 4 and data["congress"]["callCharacterization"] is None
    assert data["senate"]["seatProjection"]["unreportedSeats"] == 1 and data["senate"]["seatProjection"]["lists"]["A"]["seats"] == 3
    assert data["senate"]["projection"]["state"] == "UNCALLED" and data["senate"]["callCharacterization"]["state"] == "too_early"


def test_every_province_has_lists_long_enough_to_fill_its_seats():
    lists = json.loads((DATA / "spain_candidate_lists.json").read_text(encoding="utf-8"))["congress"]
    results = json.loads((DATA / "spain_election_results.json").read_text(encoding="utf-8"))["congress"]["provinces"]
    assert set(lists) == set(results)
    for ident, province_lists in lists.items():
        assert province_lists["parties"]
        assert max(len(p["candidates"]) for p in province_lists["parties"].values()) >= results[ident]["seatMagnitude"]
