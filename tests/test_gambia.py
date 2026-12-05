"""The Gambia's 2026 presidential election: the live count's checks and the rules that call it. No network: the feed is built here in The Standard's shape."""
from datetime import timedelta

import pytest

from app.services import gambia_standard_client as standard
from app.services.gambia_presidential_updater import next_wait
from ingestion import build_gambia_presidential_results as build
from ingestion.build_gambia_baseline_2021 import AREA_OF

CANDIDATES = {c["id"] for c in build.roster.CANDIDATES}
REGISTERED = 20_000
AFTER = build.POLLS_CLOSE + timedelta(hours=6)


def payload(reported=(), status="provisional", leader=("adama-barrow", 7_000), second=("ousainu-darboe", 3_000), election="gm-presidential-2026"):
    rows = []
    for key in sorted(AREA_OF):
        counted = key in reported
        votes = {leader[0]: leader[1], second[0]: second[1]} if counted else None
        rows.append({"id": key, "registered": REGISTERED, "polling_centres": 20, "status": status if counted else "awaiting", "updated_at": "2026-12-05T22:00:00Z" if counted else None,
                     "votes": votes, "total": sum(votes.values()) if votes else None})
    return {"election": {"id": election}, "generated_at": "2026-12-05T22:00:00Z", "last_result_at": "2026-12-05T22:00:00Z" if reported else None, "constituencies": rows}


def parsed(data):
    return standard.parse(data, candidate_ids=CANDIDATES, constituency_ids=set(AREA_OF))


def baseline():
    return build.load_json(build.BASELINE_PATH)


def built(data, tmp_path, previous=None, now=AFTER):
    return build.build(parsed(data) if data else None, previous or {}, baseline(), {}, now, state_dir=tmp_path)


def test_the_map_has_every_constituency_in_one_of_seven_areas():
    assert len(AREA_OF) == 53 and set(AREA_OF.values()) == set(build.roster.AREAS)
    assert set(build.constituency_names()) == set(AREA_OF)


def test_another_election_or_an_unknown_candidate_is_rejected():
    with pytest.raises(ValueError):
        parsed(payload(election="gm-presidential-2021"))
    with pytest.raises(ValueError):
        parsed(payload(reported=("bakau",), leader=("someone-else", 5)))


def test_figures_that_cannot_be_true_are_withheld():
    data = payload(reported=("bakau", "jeshwang"))
    next(r for r in data["constituencies"] if r["id"] == "bakau")["total"] = 1
    feed = parsed(data)
    assert feed.withheld == ["bakau"] and feed.constituencies["bakau"].votes is None and feed.constituencies["jeshwang"].votes


def test_votes_stamped_before_polls_close_are_not_shown(tmp_path):
    out = built(payload(reported=("bakau",)), tmp_path, now=build.POLLS_CLOSE - timedelta(minutes=1))
    assert out["status"] == "SCHEDULED" and out["national"]["total"] == 0 and out["national"]["winner"] is None and out["national"]["votesLeft"] is None


def test_one_constituency_is_too_early_to_call(tmp_path):
    out = built(payload(reported=("bakau",)), tmp_path)
    national = out["national"]
    assert out["status"] == "COUNTING" and national["reporting"] == 1 and national["winner"] is None
    assert national["callCharacterization"]["state"] == build.characterization.TOO_EARLY
    assert national["expectedFraction"] == pytest.approx(1 / 53, abs=1e-4) and national["votesLeft"] == 52 * 10_000


def test_an_emptied_feed_keeps_the_last_count(tmp_path):
    held = built(payload(reported=("bakau",)), tmp_path)
    out = built(payload(), tmp_path, previous=held)
    assert out["national"]["total"] == 10_000 and out["constituencies"]["bakau"]["votes"]
    assert built(None, tmp_path, previous=held)["national"]["total"] == 10_000


def test_a_lead_nobody_can_overtake_wins(tmp_path):
    reported = sorted(AREA_OF)[:45]
    national = built(payload(reported=reported, leader=("adama-barrow", 9_000), second=("ousainu-darboe", 1_000)), tmp_path)["national"]
    assert national["winner"] == {"candidate": "adama-barrow", "basis": "unreachable"} and national["callCharacterization"] is None


def test_all_declared_is_final(tmp_path):
    out = built(payload(reported=sorted(AREA_OF), status="declared"), tmp_path)
    assert out["status"] == "FINAL" and out["national"]["winner"]["basis"] == "declared" and out["national"]["votesLeft"] == 0


def test_the_updater_wakes_when_polls_close():
    assert next_wait(True, build.POLLS_CLOSE) == timedelta(minutes=1)
    assert next_wait(False, build.POLLS_CLOSE - timedelta(minutes=10)) == timedelta(minutes=10, seconds=5)
    assert next_wait(False, build.POLLS_CLOSE - timedelta(days=2)) == timedelta(hours=1)
