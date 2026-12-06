"""Control of each state's legislature (the State Legislative national map's colours), the flip rules, and the calls that settle plainly decided state legislative races."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.routes_state_legislative import chamber_control, majority_party, state_control
from app.main import app
from app.services.race_calling_service import legislative_clear_winners

BASE = {"totalSeats": 100, "majoritySeats": 51, "democratic": 40, "republican": 60, "other": 0}
BAL = {"seatsUp": 100, "democratic": {"before": 40, "up": 40, "notUp": 0}, "republican": {"before": 60, "up": 60, "notUp": 0}, "other": {"before": 0, "up": 0, "notUp": 0}}


def test_majority_party():
    assert majority_party(51, 49, 51) == "DEM" and majority_party(40, 60, 51) == "REP" and majority_party(50, 50, 51) == "NONE"


def test_a_chamber_with_no_seat_up_keeps_its_control():
    c = chamber_control(BASE, None, None)
    assert (c["before"], c["after"], c["decided"], c["flipped"]) == ("REP", "REP", True, False)


def test_control_is_decided_only_by_called_seats_and_flips_only_between_the_major_parties():
    pending = chamber_control(BASE, BAL, {"DEM": 20, "REP": 10, "OTHER": 0})
    assert pending["decided"] is False and pending["after"] is None and pending["before"] == "REP"
    flipped = chamber_control(BASE, BAL, {"DEM": 51, "REP": 20, "OTHER": 0})
    assert (flipped["after"], flipped["flipped"], flipped["decided"]) == ("DEM", True, True)
    held = chamber_control(BASE, BAL, {"DEM": 20, "REP": 51, "OTHER": 0})
    assert (held["after"], held["flipped"]) == ("REP", False)
    nobody = chamber_control(BASE, BAL, {"DEM": 50, "REP": 50, "OTHER": 0})
    assert nobody["after"] == "NONE" and nobody["decided"] and not nobody["flipped"]


def test_not_up_seats_count_toward_a_majority():
    bal = {"seatsUp": 50, "democratic": {"before": 40, "up": 10, "notUp": 30}, "republican": {"before": 60, "up": 40, "notUp": 20}, "other": {"before": 0, "up": 0, "notUp": 0}}
    assert chamber_control(BASE, bal, {"DEM": 21, "REP": 0, "OTHER": 0})["after"] == "DEM"       # 30 not up + 21 called = 51


def test_nonpartisan_chamber():
    assert chamber_control({"totalSeats": 49, "majoritySeats": 25, "nonpartisan": True}, None, None)["before"] == "NONPARTISAN"


def _chamber(key, before, after, decided=True, flipped=False):
    return {"key": key, "before": before, "after": after, "decided": decided, "flipped": flipped}


def test_state_colours():
    assert state_control([_chamber("upper", "DEM", "DEM"), _chamber("lower", "DEM", "DEM")])["control"] == "DEM"
    assert state_control([_chamber("upper", "REP", "REP"), _chamber("lower", "REP", "REP")])["control"] == "REP"
    split = state_control([_chamber("upper", "DEM", "DEM"), _chamber("lower", "REP", "REP")])
    assert split["control"] == "SPLIT" and split["flip"] is None
    assert state_control([_chamber("upper", "DEM", "DEM"), _chamber("lower", "DEM", "NONE")])["control"] == "SPLIT"       # a chamber nobody holds


def test_a_state_is_a_flip_only_when_the_whole_legislature_changed_hands():
    both = state_control([_chamber("upper", "REP", "DEM", flipped=True), _chamber("lower", "REP", "DEM", flipped=True)])
    assert (both["control"], both["flip"]) == ("DEM", "DEM")
    one = state_control([_chamber("upper", "REP", "DEM", flipped=True), _chamber("lower", "REP", "REP")])
    assert one["control"] == "SPLIT" and one["flip"] is None and one["flipped_chambers"] == ["upper"]
    already_split = state_control([_chamber("upper", "DEM", "DEM"), _chamber("lower", "REP", "DEM", flipped=True)])
    assert (already_split["control"], already_split["flip"]) == ("DEM", "DEM")


def test_an_undecided_chamber_counts_as_it_stood_and_marks_the_state_pending():
    s = state_control([_chamber("upper", "REP", None, decided=False), _chamber("lower", "REP", "REP")])
    assert s["control"] == "REP" and s["pending"] is True


def test_control_endpoint_covers_every_state_and_nebraska_is_nonpartisan():
    body = TestClient(app).get("/api/state-legislative/control").json()
    assert len(body["states"]) >= 50
    by = {s["abbr"]: s for s in body["states"]}
    assert by["NE"]["control"] == "NONPARTISAN"
    assert by["VA"]["control"] in ("DEM", "REP", "SPLIT") and by["VA"]["pending"] is False        # no seat up in 2026: control is what it was
    assert all(set(s) >= {"control", "pending", "flip", "chambers"} for s in body["states"])


# ---- calls ---------------------------------------------------------------------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)
STALE = NOW - timedelta(days=20)


def row(cid, votes, pct=None, when=STALE, name=None):
    return SimpleNamespace(candidate_id=cid, votes=votes, pct_reporting=pct, timestamp=when, candidate=SimpleNamespace(name=name or f"C{cid}"))


def test_a_landslide_in_a_long_finished_stale_count_is_called():
    assert legislative_clear_winners([row(1, 13846, 0.695), row(2, 4385, 0.695)], 1, date(2026, 11, 3), NOW) == [1]
    assert legislative_clear_winners([row(1, 22881, 0.0), row(2, 2424, 0.0)], 1, date(2026, 11, 3), NOW) == [1]


def test_a_close_or_recent_or_still_moving_race_is_not_called():
    assert legislative_clear_winners([row(1, 5047, 0.657), row(2, 4985, 0.657)], 1, date(2026, 11, 3), NOW) is None
    assert legislative_clear_winners([row(1, 13846, 0.9), row(2, 4385, 0.9)], 1, date(2026, 11, 25), NOW) is None            # election too recent
    assert legislative_clear_winners([row(1, 13846, 0.9, when=NOW), row(2, 4385, 0.9, when=NOW)], 1, date(2026, 11, 3), NOW) is None     # tally still changing
    assert legislative_clear_winners([row(1, 9000, 0.999), row(2, 8900, 0.999)], 1, date(2026, 11, 3), NOW) is None                  # inside recount range


def test_an_unfinished_count_the_feed_itself_says_is_far_from_done_is_not_called_on_a_modest_lead():
    assert legislative_clear_winners([row(1, 6000, 0.2), row(2, 5000, 0.2)], 1, date(2026, 11, 3), NOW) is None


def test_two_seat_race_needs_a_gap_between_the_second_and_third_candidate_and_a_write_in_never_wins():
    assert legislative_clear_winners([row(1, 30000, 0.999), row(2, 29000, 0.999), row(3, 15000, 0.999)], 2, date(2026, 11, 3), NOW) == [1, 2]
    assert legislative_clear_winners([row(1, 30000, 0.999), row(2, 29000, 0.999), row(3, 28900, 0.999)], 2, date(2026, 11, 3), NOW) is None
    assert legislative_clear_winners([row(1, 9000, 0.999), row(2, 100, 0.999, name="Write-in"), row(3, 3000, 0.999)], 1, date(2026, 11, 3), NOW) == [1]
