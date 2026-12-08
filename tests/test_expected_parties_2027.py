"""Owner, 2026-12-07: an upcoming parliamentary election lists every party expected to field candidates with its leader, and never the seats a party holds now."""
import json
import re
from pathlib import Path

from ingestion import expected_parties_2027 as corrections

ROOT = Path(__file__).resolve().parents[1]
MAP = (ROOT / "app/static/js/map_app.js").read_text(encoding="utf-8")


def test_every_parliamentary_list_is_shown_and_no_candidate_list_is():
    files = json.loads((ROOT / "ingestion/ballot_rosters_2027.json").read_text(encoding="utf-8"))["files"]
    for name, entry in files.items():
        assert bool(entry.get("showExpectedParties")) == (entry["entityType"] == "party-list"), name
    assert "policy.showExpectedParties && field === \"parties\"" in MAP


def test_no_party_row_prints_the_seats_a_party_holds():
    rows = re.findall(r"^function \w+PartyRowHtml\(p\) \{.*?^\}", MAP, re.M | re.S)
    assert len(rows) >= 7
    for row in rows:
        assert "outgoingSeats" not in row


def test_corrections_apply_once_and_give_way_to_a_newer_source():
    change = {"update": {"Old": {"was": {"leader": "Gone"}, "now": {"leader": "New Leader"}}}, "add": [{"name": "Added", "leader": "A"}]}
    once = corrections.apply([{"name": "Old", "leader": "Gone"}], change)
    assert [(p["name"], p["leader"]) for p in once] == [("Old", "New Leader"), ("Added", "A")]
    assert corrections.apply(once, change) == once
    assert corrections.apply([{"name": "Old", "leader": "Someone Newer"}], change)[0]["leader"] == "Someone Newer"
    assert len(corrections.apply([{"name": "Same party, longer name", "leader": "A"}], change)) == 1


def test_the_published_files_carry_the_corrections():
    for name in json.loads(corrections.CHANGES.read_text(encoding="utf-8"))["files"]:
        parties = json.loads((corrections.DATA / name).read_text(encoding="utf-8"))["parties"]
        assert corrections.corrected(name, parties) == parties, name
    assert "expected_parties_2027.corrected(out_name, rows)" in (ROOT / "ingestion/build_legislature_parties.py").read_text(encoding="utf-8")
