"""Australia (AEC) parsers and the committed 2025 federal election data."""
import json
from pathlib import Path

import pytest

from app.services import australia_client as aec

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"

BANNER = "2025 Federal Election Test [Event:31496 Phase:FinalResults Generated:2025-06-16T10:38:40 Cycle:abc Created:x]\n"
FIRST_PREFS = BANNER + (
    "StateAb,DivisionID,DivisionNm,CandidateID,Surname,GivenNm,BallotPosition,Elected,HistoricElected,PartyAb,PartyNm,"
    "OrdinaryVotes,AbsentVotes,ProvisionalVotes,PrePollVotes,PostalVotes,TotalVotes,Swing\n"
    "NSW,108,Bradfield,36047,BOELE,Nicolette,7,Y,N,IND,Independent,1,1,1,1,1,30309,10.95\n"
    "NSW,108,Bradfield,41324,McCALLUM,Louise,4,N,N,ALP,Labor,1,1,1,1,1,22768,2.56\n"
    "NSW,108,Bradfield,999,Informal,Informal,999,N,N,,Informal,1,1,1,1,1,2670,-0.35\n"
)


def test_parse_table_reads_banner_and_rows():
    t = aec.parse_table(FIRST_PREFS)
    assert (t.event, t.phase, t.generated) == ("31496", "FinalResults", "2025-06-16T10:38:40")
    assert len(t.rows) == 3


def test_parse_table_rejects_non_aec_file():
    with pytest.raises(ValueError):
        aec.parse_table("<html>not a download</html>\na,b\n1,2\n")


def test_candidates_names_and_informal_flag():
    rows = aec.parse_candidate_rows(aec.parse_table(FIRST_PREFS))
    assert [r.name for r in rows[:2]] == ["Nicolette Boele", "Louise McCallum"]
    assert rows[0].elected and not rows[1].elected
    assert [r.informal for r in rows] == [False, False, True]


def test_download_url_matches_aec_layout():
    assert aec.download_url(31496, "HouseTppByDivision") == (
        "https://results.aec.gov.au/31496/Website/Downloads/HouseTppByDivisionDownload-31496.csv"
    )


@pytest.fixture(scope="module")
def results():
    return json.loads((DATA / "australia_election_results.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def divisions():
    return json.loads((DATA / "australia_divisions.geojson").read_text(encoding="utf-8"))


def test_results_are_final_2025_with_150_divisions(results):
    e = results["election"]
    assert e["final"] and e["date"] == "2025-05-03" and e["houseSeats"] == 150 and e["majoritySeats"] == 76
    assert len(results["divisions"]) == 150
    assert sum(results["national"]["seats"].values()) == 150


def test_each_division_has_one_winner_and_two_tcp_candidates(results):
    for d in results["divisions"].values():
        assert sum(c["elected"] for c in d["candidates"]) == 1
        assert len(d["tcp"]["candidates"]) == 2
        assert sum(c["votes"] for c in d["candidates"]) == d["formal"]
        # the elected candidate is the one the AEC marks, which need not lead on first preferences
        assert d["winner"]["id"] in {c["id"] for c in d["tcp"]["candidates"]}


def test_state_seats_add_up_to_national(results):
    total = {}
    for st in results["states"].values():
        assert sum(st["seats"].values()) == st["houseSeats"]
        for ab, n in st["seats"].items():
            total[ab] = total.get(ab, 0) + n
    assert total == results["national"]["seats"]


def test_senate_elected_this_election_only(results):
    assert sum(s["senate"]["seatsElected"] for s in results["states"].values()) == 40 == results["election"]["senateSeatsElected"]
    assert results["states"]["NSW"]["senate"]["seatsElected"] == 6 and results["states"]["ACT"]["senate"]["seatsElected"] == 2


def test_boundaries_join_to_results_one_to_one(divisions, results):
    ids = [f["id"] for f in divisions["features"]]
    assert len(ids) == len(set(ids)) == 150
    assert set(ids) == set(results["divisions"])
    for f in divisions["features"]:
        assert results["divisions"][f["id"]]["state"] == f["properties"]["state"]
        assert results["divisions"][f["id"]]["name"] == f["properties"]["name"]


def test_bradfield_tpp_flagged_approximated(results):
    assert results["divisions"]["108"]["tpp"]["approximated"] is True
