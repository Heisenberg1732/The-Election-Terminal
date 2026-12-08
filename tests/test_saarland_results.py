"""The Saarland count of 18 April 2027, read from the returning officer's file. Fixture: that office's real 2022 file."""
import json
from datetime import timedelta
from pathlib import Path

import pytest

from app.services import saarland_client as client
from app.services.saarland_results_updater import refresh_interval
from ingestion import build_saarland_results as build

FIXTURE = Path(__file__).parent / "fixtures" / "saarland_ltw_2022.csv"
TEXT = FIXTURE.read_text(encoding="utf-8-sig")
AFTER = build.POLLS_CLOSE + timedelta(hours=2)


def snapshot(heading="Landtagswahl 2027", status="Amtliches Endergebnis"):
    return client.parse(TEXT.replace("Landtagswahl 2022", heading, 1).replace("Amtliches Endergebnis", status, 1))


def run(tmp_path, now, source):
    out = tmp_path / "results.json"
    counting = build.main(now, out_path=out, fetch=lambda: source, state_dir=tmp_path / "state")
    return counting, json.loads(out.read_text(encoding="utf-8"))


def test_the_file_adds_up_and_the_seat_rule_gives_the_real_2022_result():
    rows = snapshot()["rows"]
    assert set(client.DISTRICTS) < set(rows) and len(client.municipalities(rows)) == 52
    seats = client.seats(rows[client.STATE_ROW]["votes"])
    assert {k: v for k, v in seats.items() if v} == {"SPD": 29, "CDU": 19, "AfD": 3}


def test_the_source_is_not_asked_before_polls_close(tmp_path):
    def fetch():
        raise AssertionError("asked before polls closed")
    out = tmp_path / "results.json"
    assert build.main(build.POLLS_CLOSE - timedelta(minutes=1), out_path=out, fetch=fetch) is False
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "SCHEDULED"


def test_the_previous_elections_file_is_never_shown(tmp_path):
    counting, data = run(tmp_path, AFTER, snapshot("Landtagswahl 2022"))
    assert counting is False and data["status"] == "SCHEDULED" and data["statewide"] is None


def test_a_final_file(tmp_path):
    counting, data = run(tmp_path, AFTER, snapshot())
    state = data["statewide"]
    assert counting is False and data["status"] == "FINAL" and state["largestParty"] == "SPD" and state["callCharacterization"] is None
    assert [(p["party_abbrev"], p["seats"]) for p in state["parties"][:3]] == [("SPD", 29), ("CDU", 19), ("AfD", 3)]
    assert sum(p["seats"] for p in state["parties"]) == 51 and set(data["districts"]) == {"1", "2", "3"}


def test_a_count_in_progress_is_not_final_and_survives_a_bad_read(tmp_path):
    counting, data = run(tmp_path, AFTER, snapshot(status="Vorläufiges Ergebnis"))
    state = data["statewide"]
    assert counting is True and data["status"] == "COUNTING" and state["progressEstimated"] and state["pctCounted"] <= 0.99
    assert state["largestParty"] is None and state["callCharacterization"]["state"] == "too_early"
    assert all(p["seatsLow"] <= p["seats"] <= p["seatsHigh"] for p in state["parties"])
    with pytest.raises(client.SourceError):
        build.main(AFTER, out_path=tmp_path / "results.json", fetch=lambda: client.parse("<html>nothing here</html>"), state_dir=tmp_path / "state")
    assert json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))["statewide"]["votes"] == state["votes"]


def test_it_looks_often_only_on_the_night():
    assert refresh_interval(False, build.POLLS_CLOSE - timedelta(days=30)) == 3600
    assert refresh_interval(True, AFTER) == 30
    assert refresh_interval(False, build.POLLS_CLOSE + timedelta(days=90)) == 6 * 3600


def test_the_map_reads_the_file_it_writes():
    root = Path(__file__).resolve().parents[1]
    assert f'resultsFile: "{build.OUT_PATH.name}"' in (root / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert build.OUT_PATH.name in (root / "app" / "templates" / "map.html").read_text(encoding="utf-8")
