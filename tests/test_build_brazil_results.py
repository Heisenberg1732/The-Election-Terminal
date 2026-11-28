import json

from app.services.brazil_client import BrazilStateColumnResult
from ingestion.build_brazil_results import _load_last_good_states, build_state_results


def _col(label: str, votes: int, pct: float) -> BrazilStateColumnResult:
    return BrazilStateColumnResult(column_label=label, votes=votes, vote_pct=pct)


NATIONAL_NAMES = ["Flávio Bolsonaro", "Luiz Inácio Lula da Silva"]


# ---------- B16: null-safe margin/leader computation ----------

def test_build_state_results_computes_real_margin():
    rows = {"Acre": [_col("Bolsonaro", 300, 60.0), _col("Lula", 200, 40.0)]}
    out = build_state_results(rows, NATIONAL_NAMES)
    assert out["AC"]["leadingCandidate"] == "Flávio Bolsonaro"
    assert out["AC"]["margin"] == 20.0


def test_build_state_results_handles_all_zero_votes_without_crashing():
    # B16: every real candidate at 0 votes -- total_state_votes is 0, so
    # votePct is None for all of them. Must not crash computing a real
    # margin from two Nones, and must not claim an arbitrary "leading
    # candidate" out of a real all-zero tie.
    rows = {"Acre": [_col("Bolsonaro", 0, 0.0), _col("Lula", 0, 0.0)]}
    out = build_state_results(rows, NATIONAL_NAMES)
    assert out["AC"]["margin"] is None
    assert out["AC"]["leadingCandidate"] is None
    assert out["AC"]["leadingVotePct"] is None


def test_build_state_results_handles_single_candidate_state_without_crashing():
    # No real runner-up to subtract at all -- margin must be None, not a
    # crash on an out-of-range index.
    rows = {"Acre": [_col("Bolsonaro", 100, 100.0)]}
    out = build_state_results(rows, NATIONAL_NAMES)
    assert out["AC"]["leadingCandidate"] == "Flávio Bolsonaro"
    assert out["AC"]["margin"] is None


# ---------- B15: preserve last-good per-state data on a parse failure ----------

def test_load_last_good_states_reuses_same_round_and_date(tmp_path):
    out_path = tmp_path / "brazil_election_results.json"
    out_path.write_text(
        json.dumps({"round": 1, "electionDate": "2026-10-04", "states": {"AC": {"leadingCandidate": "X"}}}),
        encoding="utf-8",
    )
    states, reused = _load_last_good_states(out_path, expected_round=1, expected_election_date="2026-10-04")
    assert reused is True
    assert states == {"AC": {"leadingCandidate": "X"}}


def test_load_last_good_states_refuses_mismatched_round(tmp_path):
    # B14/B15: a real round-1 snapshot must never be silently reused as
    # if it were round-2 data.
    out_path = tmp_path / "brazil_election_results.json"
    out_path.write_text(
        json.dumps({"round": 1, "electionDate": "2026-10-04", "states": {"AC": {"leadingCandidate": "X"}}}),
        encoding="utf-8",
    )
    states, reused = _load_last_good_states(out_path, expected_round=2, expected_election_date="2026-10-25")
    assert reused is False
    assert states == {}


def test_load_last_good_states_handles_missing_file(tmp_path):
    states, reused = _load_last_good_states(tmp_path / "does_not_exist.json", expected_round=1, expected_election_date="2026-10-04")
    assert reused is False
    assert states == {}


def test_load_last_good_states_handles_malformed_file(tmp_path):
    out_path = tmp_path / "brazil_election_results.json"
    out_path.write_text("not valid json {{{", encoding="utf-8")
    states, reused = _load_last_good_states(out_path, expected_round=1, expected_election_date="2026-10-04")
    assert reused is False
    assert states == {}
