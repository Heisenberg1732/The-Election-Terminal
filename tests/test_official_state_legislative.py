"""Parsers and call rules of ingestion/official_state_legislative.py -- fixtures only, nothing is fetched."""
from ingestion import official_state_legislative as osl
from ingestion.official_state_legislative import Cand, Contest


def test_decide_calls_only_complete_counts_with_a_margin():
    done = Contest("lower", "1", [Cand("A One", "REP", 5200), Cand("B Two", "DEM", 4800)], complete=True)
    assert [c.name for c in osl.decide(done, 1)] == ["A One"]
    assert osl.decide(Contest("lower", "1", done.candidates, complete=False), 1) is None
    close = Contest("lower", "1", [Cand("A One", "REP", 5001), Cand("B Two", "DEM", 5000)], complete=True)
    assert osl.decide(close, 1) is None                       # inside recount range: counted, not called


def test_decide_multi_seat_takes_the_top_n_and_prefers_the_states_own_winners():
    cands = [Cand("A", "REP", 300), Cand("B", "REP", 290), Cand("C", "DEM", 100)]
    assert [c.name for c in osl.decide(Contest("lower", "1", cands, complete=True), 2)] == ["A", "B"]
    declared = Contest("lower", "1", cands, complete=True, declared=["B", "C"])
    assert [c.name for c in osl.decide(declared, 2)] == ["B", "C"]


def test_write_ins_are_not_winners():
    c = Contest("upper", "3", [Cand("Write-in", None, 900), Cand("Real Person", "REP", 800)], complete=True)
    assert [x.name for x in osl.decide(c, 1)] == ["Real Person"]


def test_parse_vt_uses_the_certified_winner_flags(monkeypatch):
    monkeypatch.setattr(osl, "district_code", lambda fips, chamber, name: "A-1" if "Addison 1" in name else None)
    rows = [{"eventTypeDisplayName": "General Election", "office": {"name": "State Representative"}, "division": {"displayName": "Addison 1 State House District"},
             "candidates": [{"displayName": "Mike Roy", "nVotes": 2726, "isWinner": True}, {"displayName": "Robin Scheu", "nVotes": 2659, "isWinner": True},
                            {"displayName": "Write-Ins", "nVotes": 84, "isWinner": False}, {"displayName": "Total Votes Cast", "nVotes": 5469, "isWinner": False},
                            {"displayName": "Undervotes", "nVotes": 1497, "isWinner": False}]},
            {"eventTypeDisplayName": "Democratic Primary Election", "office": {"name": "State Representative"}, "division": {"displayName": "Addison 1 State House District"}, "candidates": []}]
    (contest,) = osl.parse_vt(rows)
    assert contest.district == "A-1" and contest.declared == ["Mike Roy", "Robin Scheu"]
    assert [c.name for c in contest.candidates] == ["Mike Roy", "Robin Scheu", "Write-Ins"]


def test_parse_me_reads_the_total_row_and_moves_name_suffixes():
    rows = [("DIST", "CTY", "MUNICIPALITY", "Stewart, Harold L. III", "Hanson, Jo", "BLANK", "TBC"),
            (None, None, None, "Presque Isle", "Caribou", None, None),
            (None, None, None, "Republican", "Democratic", None, None),
            (2, "ARO", "Ashland", 300, 200, 9, 509),
            (None, None, "Total", 5000, 4000, 90, 9090)]
    (contest,) = osl.parse_me(rows, "upper")
    assert contest.district == "2" and contest.complete
    assert [(c.name, c.party, c.votes) for c in contest.candidates] == [("Harold L. Stewart III", "REP", 5000), ("Jo Hanson", "DEM", 4000)]


def test_parse_tn_reads_candidates_and_write_in_people():
    text = ("Tennessee Senate District 25\n1Ed Jackson - Republican 35,953\nTotal Votes 35,953\n"
            "Tennessee House of Representatives District 93\n1Write-In - John Bradley 2,053\n2Write-In - Calvin Lacy 42\nTotal Votes 2,095\n"
            "United States House of Representatives District 1\n1Someone - Republican 5\n")
    contests = osl.parse_tn(text)
    assert [(c.chamber, c.district) for c in contests] == [("upper", "25"), ("lower", "93")]
    assert contests[0].candidates[0].party == "REP" and contests[0].candidates[0].votes == 35953
    assert [(c.name, c.votes) for c in contests[1].candidates] == [("John Bradley", 2053), ("Calvin Lacy", 42)]


def test_parse_sc_takes_party_prefixes_and_the_states_winner_flags():
    rows = [{"C": "State  House of Representatives, District  102", "CH": ["REP Harriet Holman", "DEM Montez Aiken", "Write-In"], "V": [7380, 9906, 39], "W": [0, 1, 0]},
            {"C": "State  House of Representatives, District  27", "CH": ["REP A B", "DEM C D"], "V": [1, 2], "W": [0, 0]},
            {"C": "Governor and Lieutenant Governor", "CH": ["REP X"], "V": [1], "W": [1]}]
    first, second = osl.parse_sc(rows)
    assert first.declared == ["Montez Aiken"] and first.complete and first.candidates[0].party == "REP"
    assert not second.complete and second.declared is None


def test_parse_nd_includes_unexpired_terms_and_official_winners():
    listing = {"response": {"contests": {"1": {"contestName": "State Representative Unexpired 2-Year Term District 20", "voteFor": 1,
                                               "choices": {"10": {"name": "Pat  Lee ", "partyID": "REP"}, "11": {"name": "  write-in ", "partyID": "NON"}}}}}}
    results = {"isOfficial": True, "response": {"contests": {"1": {"contestID": "1", "precinctsReporting": 3, "totalPrecincts": 3,
                                                                   "choices": [{"choiceID": "10", "totalVotes": 900, "isWinner": True}, {"choiceID": "11", "totalVotes": 4, "isWinner": False}]}}}}
    (contest,) = osl.parse_nd(listing, results)
    assert (contest.chamber, contest.district, contest.complete, contest.declared) == ("lower", "20", True, ["Pat Lee"])
