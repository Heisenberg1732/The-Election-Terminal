"""Real Democracy Club ballot payloads, captured live 2026-09-14 from
https://candidates.democracyclub.org.uk/api/next/ballots/<ballot-id>/ --
trimmed to the fields app.services.uk_holborn_stpancras_client.parse_ballot
actually reads (metadata plumbing like created/modified/url stripped),
same "real, structurally-accurate trimmed fixture" convention as every
other client test's fixtures in this app.

REAL_HOLBORN_STPANCRAS_PROVISIONAL is this app's own actual by-election
(2026-10-08), still pre-nomination-close as of the capture date: `sopn`
and every candidate's `result` are still null.

REAL_MAKERFIELD_DECLARED is a DIFFERENT, already-decided real 2026
by-election (2026-06-18, already hand-sourced in UK_BYELECTIONS in
map_app.js from Wikipedia) fetched from this exact same live endpoint --
used only to prove parse_ballot correctly handles the "declared" shape
(non-null candidacy.result/elected, non-null top-level results), which
Holborn and St Pancras' own real data won't reach until after 2026-10-08.
Andy Burnham's real result.num_ballots here (24927) matches
UK_BYELECTIONS.E14001350's own hand-sourced votes figure exactly,
cross-confirming this live API against that already-trusted source.
"""

REAL_HOLBORN_STPANCRAS_PROVISIONAL = {
    "election": {
        "election_id": "parl.2026-10-08",
        "election_date": "2026-10-08",
    },
    "post": {
        "id": "gss:E14001290",
        "label": "Holborn and St Pancras",
        "slug": "holborn-and-st-pancras",
    },
    "winner_count": 1,
    "ballot_paper_id": "parl.holborn-and-st-pancras.by.2026-10-08",
    "cancelled": False,
    "sopn": None,
    "candidates_locked": False,
    "candidacies": [
        {
            "elected": None,
            "party": {"ec_id": "PP53", "name": "Labour Party"},
            "party_name": "Labour Party",
            "person": {"id": 84249, "name": "Sagal Abdi-Wali"},
            "result": None,
        },
        {
            "elected": None,
            "party": {"ec_id": "PP66", "name": "The Official Monster Raving Loony Party"},
            "party_name": "The Official Monster Raving Loony Party",
            "person": {"id": 117496, "name": "Barmy Brunch"},
            "result": None,
        },
        {
            "elected": None,
            "party": {"ec_id": "PP52", "name": "Conservative and Unionist Party"},
            "party_name": "Conservative and Unionist Party",
            "person": {"id": 138784, "name": "Ewan Cameron"},
            "result": None,
        },
        {
            "elected": None,
            "party": {"ec_id": "PP63", "name": "Green Party"},
            "party_name": "Green Party",
            "person": {"id": 7505, "name": "Zack Polanski"},
            "result": None,
        },
    ],
    "replaces": None,
    "replaced_by": None,
    "uncontested": False,
    "results": None,
    "voting_system": "FPTP",
    "by_election_reason": "RESIGNATION",
}

REAL_MAKERFIELD_DECLARED = {
    "election": {
        "election_id": "parl.2026-06-18",
        "election_date": "2026-06-18",
    },
    "post": {
        "id": "gss:E14001350",
        "label": "Makerfield",
        "slug": "makerfield",
    },
    "winner_count": 1,
    "ballot_paper_id": "parl.makerfield.by.2026-06-18",
    "cancelled": False,
    # Real Makerfield sopn field wasn't captured in this app's own live
    # fetch (only candidacies/results were) -- placeholder non-null value
    # here (parse_ballot only ever checks sopn is not None, never its
    # contents) just to exercise that True branch honestly.
    "sopn": "placeholder-non-null-sopn-value",
    "candidates_locked": True,
    # All 14 real candidacies, order as returned live (not yet sorted by
    # votes -- parse_ballot's own job).
    "candidacies": [
        {
            "elected": True,
            "party": {"ec_id": "joint-party:53-119", "name": "Labour and Co-operative Party"},
            "party_name": "Labour and Co-operative Party",
            "person": {"id": 1290, "name": "Andy Burnham"},
            "result": {"elected": True, "num_ballots": 24927},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP7931", "name": "Reform UK"},
            "party_name": "Reform UK",
            "person": {"id": 98226, "name": "Rob Kenyon"},
            "result": {"elected": False, "num_ballots": 15696},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP18382", "name": "Restore Britain"},
            "party_name": "Restore Britain",
            "person": {"id": 139187, "name": "Rebecca Shepherd"},
            "result": {"elected": False, "num_ballots": 3111},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP52", "name": "Conservative and Unionist Party"},
            "party_name": "Conservative and Unionist Party",
            "person": {"id": 2247, "name": "Michael Winstanley"},
            "result": {"elected": False, "num_ballots": 997},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP63", "name": "Green Party"},
            "party_name": "Green Party",
            "person": {"id": 129303, "name": "Sarah Wakefield"},
            "result": {"elected": False, "num_ballots": 308},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP90", "name": "Liberal Democrats"},
            "party_name": "Liberal Democrats",
            "person": {"id": 35462, "name": "Jake Austin"},
            "result": {"elected": False, "num_ballots": 163},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP12685", "name": "Count Binface Party"},
            "party_name": "Count Binface Party",
            "person": {"id": 34750, "name": "Count Binface"},
            "result": {"elected": False, "num_ballots": 95},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP66", "name": "The Official Monster Raving Loony Party"},
            "party_name": "The Official Monster Raving Loony Party",
            "person": {"id": 422, "name": "Howling Laud Hope"},
            "result": {"elected": False, "num_ballots": 45},
        },
        {
            "elected": False,
            "party": {"ec_id": "ynmp-party:2", "name": "Independent"},
            "party_name": "Independent",
            "person": {"id": 7254, "name": "John Dyer"},
            "result": {"elected": False, "num_ballots": 37},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP11423", "name": "Rejoin EU"},
            "party_name": "Rejoin EU",
            "person": {"id": 34560, "name": "Peter Ward"},
            "result": {"elected": False, "num_ballots": 35},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP684", "name": "Libertarian Party"},
            "party_name": "Libertarian Party",
            "person": {"id": 19433, "name": "Dan Clarke"},
            "result": {"elected": False, "num_ballots": 18},
        },
        {
            "elected": False,
            "party": {"ec_id": "PP12958", "name": "Climate Party"},
            "party_name": "Climate Party",
            "person": {"id": 72424, "name": "Ed Gemmell"},
            "result": {"elected": False, "num_ballots": 18},
        },
        {
            "elected": False,
            "party": {"ec_id": "ynmp-party:2", "name": "Independent"},
            "party_name": "Independent",
            "person": {"id": 125807, "name": "Rob Pownall"},
            "result": {"elected": False, "num_ballots": 18},
        },
        {
            "elected": False,
            "party": {"ec_id": "ynmp-party:2", "name": "Independent"},
            "party_name": "Independent",
            "person": {"id": 139237, "name": "Paul Gould"},
            "result": {"elected": False, "num_ballots": 8},
        },
    ],
    "replaces": None,
    "replaced_by": None,
    "uncontested": False,
    "results": {
        "num_turnout_reported": 45476,
        "turnout_percentage": 58.71,
        "num_spoilt_ballots": 48,
        "source": "https://electionresults.wigan.gov.uk/ParliamentaryElections/Home/Index/3",
        "total_electorate": 77462,
    },
    "voting_system": "FPTP",
    "by_election_reason": "RESIGNATION",
}
