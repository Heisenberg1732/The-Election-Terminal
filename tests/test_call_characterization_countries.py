"""Too Early / Too Close to Call for the country feeds (Brazil, Serbia, Israel): each builder labels only a count in progress, from the shared rule. Fixture-only; no network."""
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from app.services import country_calls as calls
from app.services import tse_results as tse
from ingestion import batch_log, build_brazil_results as brazil, build_israel_election_results as israel, build_serbia_election_results as serbia

FIX = Path(__file__).parent / "fixtures" / "tse"


def _national(stage="counting", pct="60", valid=None):
    base = tse.parse_unified((FIX / "br_round1_final.json").read_bytes(), tse.TseExpectation(election_code=6257, round=1))
    sections = replace(base.sections, pct_totalized=Decimal(pct))
    return replace(base, stage=stage, sections=sections, votes=replace(base.votes, valid=valid if valid is not None else base.votes.valid))


def _rec(target, state):
    return {"target": target, "state": state}


# ---- Brazil ---------------------------------------------------------------------------------------------------------------------------------------------------------
def test_brazil_uncalled_round_with_plenty_in_is_too_close():
    out = brazil.characterize_round(_national(pct="70"), 2, [_rec("winner", calls.UNCALLED)], batches=5)
    assert out["state"] == "too_close" and out["label"] == "Too Close to Call"


def test_brazil_early_count_is_too_early():
    assert brazil.characterize_round(_national(pct="12"), 2, [_rec("winner", calls.UNCALLED)], batches=5)["state"] == "too_early"
    assert brazil.characterize_round(_national(pct="70"), 2, [_rec("winner", calls.UNCALLED)], batches=1)["state"] == "too_early"


def test_brazil_called_final_or_not_started_is_not_labelled():
    assert brazil.characterize_round(_national(), 2, [_rec("winner", calls.PROJECTED)], batches=5) is None
    assert brazil.characterize_round(_national(), 2, [_rec("winner", calls.OFFICIAL_RESULT)], batches=5) is None
    assert brazil.characterize_round(_national(stage="final", pct="100"), 2, [_rec("winner", calls.UNCALLED)], batches=5) is None
    assert brazil.characterize_round(_national(stage="not_started", pct="0", valid=0), 2, [], batches=1) is None


def test_brazil_round_one_is_called_by_a_majority_or_by_both_advancing_spots():
    unresolved = [_rec("outright_majority", calls.UNCALLED), _rec("advance", calls.UNCALLED), _rec("advance", calls.UNCALLED)]
    assert brazil.characterize_round(_national(pct="70"), 1, unresolved, batches=5)["state"] == "too_close"
    both = [_rec("outright_majority", calls.UNCALLED), _rec("advance", calls.PROJECTED), _rec("advance", calls.OFFICIAL_RESULT)]
    assert brazil.characterize_round(_national(pct="70"), 1, both, batches=5) is None
    one = [_rec("outright_majority", calls.UNCALLED), _rec("advance", calls.PROJECTED), _rec("advance", calls.UNCALLED)]
    assert brazil.characterize_round(_national(pct="70"), 1, one, batches=5)["state"] == "too_close"


# ---- Brazil: Votes Left ---------------------------------------------------------------------------------------------------------------------------------------------
def test_brazil_unit_votes_left_is_the_unreported_electorate_times_observed_turnout():
    unit = _national(stage="counting", pct="60")
    e = unit.electorate
    expected = calls.remaining_from_brazil_inventory(e.registered_not_totalized, e.registered_totalized, e.turnout).estimate
    assert brazil.votes_left_estimate(unit) == expected
    assert brazil.unit_block(unit, {})["votesLeft"] == expected


def test_brazil_votes_left_is_zero_when_final_and_unknown_with_nothing_totalised():
    assert brazil.votes_left_estimate(_national(stage="final", pct="100")) == 0
    base = _national(stage="counting")
    none_totalised = replace(base, electorate=replace(base.electorate, registered_totalized=0, turnout=0))
    assert brazil.votes_left_estimate(none_totalised) is None


# ---- Serbia ---------------------------------------------------------------------------------------------------------------------------------------------------------
def _serbia_national(processed, total, lists):
    return {"stationsTotal": total, "stationsProcessed": processed, "validBallots": sum(lists.values()), "lists": {str(i): {"votes": v} for i, v in enumerate(lists.values(), 1)}}


def test_serbia_labels_a_live_close_count_and_withholds_it_once_the_leader_is_out_of_reach(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    close = serbia.with_call_characterization(_serbia_national(6000, 8000, {"a": 5100, "b": 4900}), "t_close")
    assert close["callCharacterization"]["state"] == "too_early"                 # first batch only, 75% counted -> not yet 90%
    for processed in (6100, 6200):
        out = serbia.with_call_characterization(_serbia_national(processed, 8000, {"a": 5100 + processed, "b": 4900 + processed}), "t_close")
    assert out["callCharacterization"]["state"] == "too_close"
    blowout = serbia.with_call_characterization(_serbia_national(7000, 8000, {"a": 9000, "b": 1000}), "t_blowout")
    assert blowout["callCharacterization"] is None


def test_serbia_complete_count_is_not_labelled(tmp_path, monkeypatch):
    monkeypatch.setattr(serbia.batch_log, "STATE_DIR", tmp_path)
    assert serbia.with_call_characterization(_serbia_national(8000, 8000, {"a": 5100, "b": 4900}), "t_done")["callCharacterization"] is None


def test_serbia_projects_a_winner_the_arithmetic_cannot_call_and_drops_the_label(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    monkeypatch.setattr(serbia, "region_of_shapes", lambda: {"m1": "north", "m2": "north", "city": "city"})
    # 1 = 51.0%... a leads by 40k with 100k still to come (the arithmetic cannot call it), but the uncounted stations are the city's, which a wins ~2-to-1
    municipalities = {
        "m1": {"lists": {"1": 200_000, "2": 190_000}, "stationsProcessed": 100, "stationsTotal": 100},
        "m2": {"lists": {"1": 150_000, "2": 120_000}, "stationsProcessed": 100, "stationsTotal": 100},
        "city": {"lists": {"1": 80_000, "2": 30_000}, "stationsProcessed": 50, "stationsTotal": 100},
    }
    national = _serbia_national(250, 300, {"a": 430_000, "b": 340_000})
    for batch in range(3):                                                         # three separate batches so the count is past "too early"
        national["validBallots"] += batch
        out = serbia.with_call_characterization(national, "t_projected", municipalities=municipalities, other={})
    assert out["projection"]["state"] == "PROJECTED" and out["projection"]["candidate"] == "1"
    assert out["callCharacterization"] is None


# ---- Israel ---------------------------------------------------------------------------------------------------------------------------------------------------------
def _israel(cast, votes, final=False, turnout=True):
    return {
        "isFinal": final, "isLive": True,
        "turnout": {"eligibleVoters": 7_000_000, "votesCast": cast, "validVotes": cast, "localitiesReporting": 400} if turnout else None,
        "parties": [{"name": f"List {i}", "votes": v} for i, v in enumerate(votes)],       # named, as the CEC feed's lists always are (the coalition grouping keys on the name)
    }


def test_israel_share_counted_is_estimated_against_the_2022_turnout(tmp_path, monkeypatch):
    monkeypatch.setattr(israel.batch_log, "STATE_DIR", tmp_path)
    early = israel.with_call_characterization(_israel(700_000, [350_000, 340_000]))                  # ~14% of the ~4.9M expected ballots
    assert early["callCharacterization"]["state"] == "too_early"
    for cast in (3_400_000, 3_500_000, 3_600_000):
        later = israel.with_call_characterization(_israel(cast, [cast // 2 + 20_000, cast // 2 - 20_000]))
    assert later["callCharacterization"]["state"] == "too_close"


def test_israel_not_labelled_without_live_counts_or_when_final(tmp_path, monkeypatch):
    monkeypatch.setattr(israel.batch_log, "STATE_DIR", tmp_path)
    assert israel.with_call_characterization(_israel(0, [], turnout=False))["callCharacterization"] is None
    assert israel.with_call_characterization(_israel(4_800_000, [2_500_000, 2_300_000], final=True))["callCharacterization"] is None


# ---- batch log ------------------------------------------------------------------------------------------------------------------------------------------------------
def test_batch_log_counts_distinct_counts_only(tmp_path):
    assert batch_log.record_batch("x", "1:100", state_dir=tmp_path) == 1
    assert batch_log.record_batch("x", "1:100", state_dir=tmp_path) == 1            # the same count again is not a new batch
    assert batch_log.record_batch("x", "2:250", state_dir=tmp_path) == 2
    assert batch_log.record_batch("y", "2:250", state_dir=tmp_path) == 1            # contests are counted separately


def test_batch_log_survives_a_damaged_file(tmp_path):
    (tmp_path / "z_batches.json").write_text("{not json", encoding="utf-8")
    assert batch_log.record_batch("z", "1:1", state_dir=tmp_path) == 1
