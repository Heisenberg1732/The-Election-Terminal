"""Every list of vote shares adds up to 100 (owner, 2026-12-30). Publishing always runs this file."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services import share_guard, vote_shares
from ingestion import germany_statewide_votes
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app/static/data"


def total(rows, key="vote_pct", scale=100):
    return round(sum(row[key] for row in rows) * (100 / scale), 6)


def person(name, votes, party=None, **more):
    return {"name": name, "party": party, "votes": votes, "vote_pct": None, **more}


def test_thirds_add_to_exactly_100():
    assert sorted(vote_shares.shares({"a": 1, "b": 1, "c": 1}).values()) == [33.33, 33.33, 33.34]
    assert sum(vote_shares.shares({i: 1 for i in range(7)}).values()) == pytest.approx(100, abs=1e-9)
    assert vote_shares.shares({"a": 0}) == {"a": None}


def test_a_candidate_list_is_worked_from_votes():
    rows = vote_shares.candidate_list([person("A One", 1), person("B Two", 1), person("C Three", 1)])
    assert total(rows, scale=1) == 100


def test_votes_with_no_row_get_an_others_row():
    rows = [person("A One", 400, "DEM", vote_pct=0.40), person("B Two", 350, "REP", vote_pct=0.35)]
    listed = vote_shares.candidate_list(rows)
    assert [r["name"] for r in listed][-1] == vote_shares.OTHER_VOTES and listed[-1]["votes"] == 250 and listed[-1]["other"]
    assert total(listed, scale=1) == 100


def test_one_person_listed_twice_is_counted_once():
    rows = [person("Robert Green", 500, "DEM", vote_pct=0.5), person("Bob Other", 500, "REP", vote_pct=0.5), person("Robert Green Jr.", 500, "Democratic", vote_pct=0.5)]
    assert [r["name"] for r in vote_shares.candidate_list(rows)] == ["Robert Green", "Bob Other"]


def test_blank_and_heading_rows_are_nobody():
    rows = [person("A One", 10), person("Blank Votes", 5), person("Eliminated at convention", None), person("B Two", 10)]
    assert [r["name"] for r in vote_shares.candidate_list(rows, state_fips="36")] == ["A One", "B Two"]


def test_add_others_fills_the_official_total_once():
    rows = [{"code": "A", "votes": 60}]
    row = {"code": "OTHERS"}
    once = vote_shares.add_others(rows, 100, row=row)
    again = vote_shares.add_others(once, 100, row=row)
    assert [r["votes"] for r in again] == [60, 40] and total(again, "pct") == 100
    with pytest.raises(ValueError):
        vote_shares.add_others(rows, 50, row=row)


def test_the_guard_restates_rounding_and_reports_the_rest():
    data = {"area": {"parties": [{"votes": 1, "pct": 33.33}, {"votes": 1, "pct": 33.33}, {"votes": 1, "pct": 33.33}]}}
    assert share_guard.tidy(data, "x.json") == []
    assert total(data["area"]["parties"], "pct") == 100
    short = {"parties": [{"votes": 50, "pct": 40.0}, {"votes": 40, "pct": 32.0}]}          # a row is missing: nothing is scaled up to hide it
    assert share_guard.tidy(short, "x.json") and [r["pct"] for r in short["parties"]] == [40.0, 32.0]


def test_the_guard_sees_a_missing_row_in_a_map_file():
    lists = [{"votes": 90, "pct": 0.45}, {"votes": 60, "pct": 0.30}]          # a quarter of the votes has no row
    data = {"features": [{"properties": {"party_list": [*lists, {"votes": 1, "pct": 0.005}]}, "geometry": {"coordinates": [[1, 2]]}}]}
    assert share_guard.tidy(data, "x.geojson")
    with_rest = {"round1": {"candidates": [{"votes": 50, "pct": 50.0}, {"votes": 30, "pct": 30.0}], "others_votes": 20}}
    assert share_guard.tidy(with_rest, "x.geojson") == []          # the page adds the row for the rest
    with_rest["round1"]["candidates"][0]["pct"] = 62.5          # scaled up to hide it
    assert share_guard.tidy(with_rest, "x.geojson")


def test_a_german_constituency_list_is_worked_from_its_votes():
    def rows(*figures):
        return [{"party_abbrev": name, "votes": votes, "pct": pct} for name, votes, pct in figures]

    blank = germany_statewide_votes.settle(rows(("A", 500, 0.5), ("B", 300, 0.3), ("BSW", 200, None)), 1000)
    assert [r["votes"] for r in blank] == [500, 300, 200] and total(blank, "pct", 1) == 100
    missing = germany_statewide_votes.settle(rows(("A", 450, 0.45), ("B", 350, 0.35)), 1000, candidates=True)
    assert missing[-1]["party_abbrev"] == "Others" and missing[-1]["votes"] == 200 and missing[-1]["candidate"]
    typo = germany_statewide_votes.settle(rows(("A", 500, 0.5), ("B", 200, 0.3), ("C", 200, 0.2)), 1000)          # B's votes are 100 short
    assert {r["party_abbrev"]: r["votes"] for r in typo} == {"A": 500, "B": 300, "C": 200}
    wrong_total = germany_statewide_votes.settle(rows(("A", 500, 0.45), ("B", 300, 0.3), ("C", 200, 0.2)), 1100)          # the total line is the mistake
    assert [r["party_abbrev"] for r in wrong_total] == ["A", "B", "C"] and total(wrong_total, "pct", 1) == 100


def test_writing_a_results_file_checks_it(tmp_path, monkeypatch):
    monkeypatch.setattr(share_guard, "REPORT", tmp_path / "share_check.json")
    folder = tmp_path / "static" / "data"
    atomic_write_json(folder / "results.json", {"parties": [{"votes": 1, "pct": 33.3}] * 1 + [{"votes": 1, "pct": 33.3}, {"votes": 1, "pct": 33.3}]})
    assert total(json.loads((folder / "results.json").read_text(encoding="utf-8"))["parties"], "pct") == 100
    atomic_write_json(folder / "short.json", {"parties": [{"votes": 5, "pct": 40.0}, {"votes": 4, "pct": 32.0}]})
    assert "short.json" in json.loads((tmp_path / "share_check.json").read_text(encoding="utf-8"))


def test_every_published_results_file_adds_up():
    wrong = {}
    for path in sorted(DATA.glob("*.json")) + sorted(DATA.glob("*.geojson")):          # map files carry results too
        if "poll" in path.name:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        before = json.dumps(data, sort_keys=True)
        found = share_guard.tidy(data, path.name)
        if found or json.dumps(data, sort_keys=True) != before:
            wrong[path.name] = found[:3] or "rounding (run: python -m ingestion.tidy_shares --apply)"
    assert not wrong


def test_german_states_list_every_vote():
    for state, figures in germany_statewide_votes.FIGURES.items():
        summary = json.loads((DATA / f"germany_{state}_constituencies.geojson").read_text(encoding="utf-8"))["properties"]["statewide_results"]
        assert summary["valid_votes"] == figures["valid_votes"] >= sum(p["votes"] for p in summary["parties"])


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_page_rounds_a_list_together():
    script = """
const {readRow, roundedTogether} = require(process.argv[1]);
const run = (rows) => roundedTogether(rows.map(readRow));
console.log(JSON.stringify([
  run(["A 1 — 33.33%", "B 1 — 33.33%", "C 1 — 33.33%"]),
  run(["A (X) 625,949 votes 33.33% 58 seats", "B 625,949 votes 33.33% 17 seats", "C 625,949 votes 33.33% 1 seat"]),
  run(["Keiko (FP) 17.19% — 2,877,678", "B 12.04% — 2,015,114"]),
  run(["A 50 — 40.00%", "B 40 — 32.00%"]),
]));
"""
    out = subprocess.run(["node", "-e", script, str(ROOT / "app/static/js/share_totals.js")], capture_output=True, text=True, timeout=60, check=True).stdout
    thirds = ["33.34", "33.33", "33.33"]
    assert json.loads(out) == [thirds, thirds, None, None]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_page_says_where_the_rest_of_a_cut_list_went():
    script = """
const {review} = require(process.argv[1]);
console.log(JSON.stringify([
  review(["LDP 911,742 — 37.00%", "CRA 605,889 — 24.60%", "DPP 218,850 — 8.90%"]).rest,
  review(["A: 37.52% — 60,172 (5 seats)", "B: 18.11% — 29,040", "C: 16.37% — 26,252"]).rest,
  review(["A 1 — 33.33%", "B 1 — 33.33%", "C 1 — 33.33%"]).rest,
  review(["A 100 — 60.00%", "B 100 — 20.00%"]).rest,
  review(["A 1 — 33.33%", "Independent — — 4 seats", "B 1 — 33.33%", "C 1 — 33.33%"]).shares,
  review(["A 3,335 — 33.40%", "B 3,335 — 33.40%", "C 3,330 — 33.30%"]).shares,
]));
"""
    out = subprocess.run(["node", "-e", script, str(ROOT / "app/static/js/share_totals.js")], capture_output=True, text=True, timeout=60, check=True).stdout
    block, sweden, thirds, disagreeing, shares, one_decimal = json.loads(out)
    assert block == "29.50" and sweden == "28.00"
    assert thirds is None and disagreeing is None          # nothing left out; rows that cannot be parts of one total get no line
    assert shares == [["33.33", "33.34"], None, None, None]
    assert [pair and pair[1] for pair in one_decimal] == ["33.35", "33.35", None]     # one-decimal shares reading 100.1, restated from the votes


def test_a_riding_missing_a_candidate_is_reported_and_never_scaled_up():
    """The server's British Columbia file had no row for Nechako Lakes' independent; the repair scaled the other two to 100 (2026-12-30)."""
    from app.services import share_guard
    from ingestion import tidy_shares

    rows = [{"name": "A", "votes": 6322, "votePct": 63.11}, {"name": "B", "votes": 2365, "votePct": 23.61}]
    data = {"ridings": {"NEC": {"totalValidVotes": 10001, "candidates": rows}}}
    tidy_shares.bc(data)
    assert [row["votePct"] for row in rows] == [63.11, 23.61]
    for row, scaled in zip(rows, (72.78, 27.22)):
        row["votePct"] = scaled
    assert share_guard.tidy(data, "bc_election_2026.json")
