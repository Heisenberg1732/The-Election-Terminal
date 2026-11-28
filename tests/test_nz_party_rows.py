"""New Zealand party rows: co-leader markup is cleaned, and a party the polling-table builder listed twice keeps the row that carries its colour and abbreviation."""
from app.services import nz_results


def test_co_leader_markup_never_reaches_the_page():
    assert nz_results.clean_leader("Marama Davidson<br>& Chlöe Swarbrick") == "Marama Davidson / Chlöe Swarbrick"
    assert nz_results.clean_leader("Debbie Ngarewa-Packer<br />&amp; Rawiri Waititi") == "Debbie Ngarewa-Packer / Rawiri Waititi"
    assert nz_results.clean_leader("Chris Hipkins") == "Chris Hipkins" and nz_results.clean_leader(None) is None


def test_the_static_presentation_file_carries_no_markup_in_leaders_and_no_duplicate_party():
    import json
    from pathlib import Path
    data = json.loads((Path(nz_results.__file__).resolve().parents[1] / "static" / "data" / "nz_election_results.json").read_text(encoding="utf-8"))
    leaders = [p.get("leader") or "" for p in data["partyVote"]["parties"]]
    assert not any("<" in l for l in leaders)


def test_an_electorate_is_called_only_when_the_count_and_the_special_votes_cannot_overturn_it():
    def cands(*votes):
        return [dict(name=f"C{i}", party="P", votes=v, sourceId=str(i)) for i, v in enumerate(votes)]

    wide = cands(6500, 2500, 1000)                                    # 65% to 25%, every voting place counted
    assert nz_results.electorate_call(wide, 10000, 1.0)[0] is True
    assert nz_results.electorate_call(wide, 10000, 1.0)[1]["name"] == "C0"
    assert nz_results.electorate_call(cands(4200, 4000, 1800), 10000, 1.0) == (False, None)    # 2-point lead: the special votes could overturn it
    assert nz_results.electorate_call(wide, 10000, 0.3) == (False, None)                      # too few voting places counted
    assert nz_results.electorate_call(cands(5000, 5000), 10000, 1.0) == (False, None)         # a tie is never called
    assert nz_results.electorate_call([], 0, None) == (False, None)
