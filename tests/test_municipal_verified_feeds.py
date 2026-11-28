"""Official-format fixtures only: matching, accounting and geographic safety."""
from types import SimpleNamespace

import pytest

from app.models.election import OfficeType
from ingestion import municipal_expansion as expansion
from ingestion import municipal_verified_feeds as feeds


def matcher(names, office=OfficeType.SENATE, district=None):
    match = expansion.RaceMatcher.__new__(expansion.RaceMatcher)
    match.aliases = {}
    match.races = [SimpleNamespace(id=10, office=SimpleNamespace(type=office, district=district, title=None),
        election_type=SimpleNamespace(value="GENERAL"),
        candidates=[SimpleNamespace(id=i+1, name=name, withdrawn=False) for i, name in enumerate(names)])]
    return match


def payload():
    summary = [{"K": "0004", "C": "United States Senator", "CH": ["Ann Able", "Bob Baker", "Write-in"],
                "P": ["DEM", "REP", ""], "V": [30, 20, 1], "T": [51], "PR": 1, "TP": 2}]
    details = {"Contests": [{"K": "0004", "P": ["First District 1", "Other District 2"],
                              "V": [[20, 10, 1], [10, 10, 0]]}]}
    return summary, details


def test_clarity_preserves_write_ins_in_denominator_and_source_progress():
    contests = feeds.parse_clarity(*payload())
    assert contests[0]["totals"] == [30, 20, 1]
    assert contests[0]["progress"] == .5
    assert contests[0]["choices"][2]["write_in"]


def test_contest_total_detects_double_counted_named_write_ins():
    s, d = payload()
    s[0]["T"] = [50]
    with pytest.raises(ValueError, match="contest total"):
        feeds.parse_clarity(s, d)


def test_protected_votes_are_not_interpreted_as_zero():
    s, d = payload()
    d["Contests"][0]["V"][0] = ["protected", "protected", 1]
    contest = feeds.parse_clarity(s, d)[0]
    assert contest["withheld"] == ["First District 1"]
    assert len(contest["precincts"]) == 1


def test_party_display_prefix_does_not_prevent_independent_matching():
    m = matcher(["Ann Able", "Bob Baker", "Chris Creek"])
    choices = [{"name": "DEM Ann ABLE", "party": "DEM"}, {"name": "REP Bob BAKER", "party": "REP"},
               {"name": "IND Chris CREEK", "party": "NOC"}]
    race, columns = feeds.match_columns(m, (OfficeType.SENATE, None), choices)
    assert race.id == 10 and columns == {1: [0], 2: [1], 3: [2]}


def test_unmatched_party_coded_candidate_rejects_roster():
    m = matcher(["Ann Able", "Bob Baker"])
    choices = [{"name": "Ann Able", "party": "DEM"}, {"name": "Bob Baker", "party": "REP"},
               {"name": "Chris Creek", "party": "IND"}]
    assert feeds.match_columns(m, (OfficeType.SENATE, None), choices) == (None, {})


def test_named_write_in_for_ballot_candidate_does_not_double_count():
    m = matcher(["Ann Able", "Bob Baker"])
    choices = [{"name": "Ann Able", "party": "DEM"}, {"name": "Bob Baker", "party": "REP"},
               {"name": "Ann Able", "party": ""}, {"name": "Someone Else", "party": ""}]
    _, columns = feeds.match_columns(m, (OfficeType.SENATE, None), choices)
    assert columns == {1: [0], 2: [1]}


def test_uncontested_placeholder_is_not_a_candidate_but_must_have_zero_votes():
    s, d = payload()
    s[0].update(CH=["Ann Able", "No Candidate"], P=["DEM", "REP"], V=[30, 0], T=[30])
    d["Contests"][0]["V"] = [[20, 0], [10, 0]]
    contest = feeds.parse_clarity(s, d)[0]
    m = matcher(["Ann Able"])
    assert feeds.match_columns(m, (OfficeType.SENATE, None), contest["choices"])[1] == {1: [0]}
    s[0].update(V=[30, 1], T=[31])
    with pytest.raises(ValueError, match="No Candidate"):
        feeds.parse_clarity(s, d)


@pytest.mark.parametrize('name', ['No Candidate / No Candidato', 'No Candidate /  No Candidato'])
def test_bilingual_uncontested_placeholder_is_not_a_missing_candidate(name):
    s, d = payload()
    s[0].update(CH=['Ann Able', name], P=['DEM', 'REP'], V=[30, 0], T=[30])
    d['Contests'][0]['V'] = [[20, 0], [10, 0]]
    choices = feeds.parse_clarity(s, d)[0]['choices']
    assert choices[1]['no_candidate']
    assert feeds.match_columns(matcher(['Ann Able']), (OfficeType.SENATE, None), choices)[1] == {1: [0]}


def test_house_district_cannot_match_another_district():
    m = matcher(["Ann Able", "Bob Baker"], OfficeType.HOUSE, "03")
    choices = [{"name": "Ann Able", "party": "DEM"}, {"name": "Bob Baker", "party": "REP"}]
    assert feeds.match_columns(m, (OfficeType.HOUSE, "4"), choices) == (None, {})


@pytest.mark.parametrize("title,expected", [
    ("Sec of State", (OfficeType.SECRETARY_OF_STATE, None)),
    ("US Congress 6th District", (OfficeType.HOUSE, "6")),
    ("State Rep 23rd District", (OfficeType.STATE_LEG_LOWER, "23")),
    ("Prop 2026-01 Const Conv", (OfficeType.BALLOT_MEASURE, "1")),
    ("City of Ann Arbor Prop A", None),
    ("Representative in Congress Fifth Congressional District", (OfficeType.HOUSE, "5")),
    ("Representative in Congress Eleventh Congressional District", (OfficeType.HOUSE, "11")),
    ("State Senator Twenty-Sixth Legislative District", (OfficeType.STATE_LEG_UPPER, "26")),
    ("State Senator Thirty-Second Legislative District", (OfficeType.STATE_LEG_UPPER, "32")),
    ("Representative in the General Assembly Fifty-First Representative District", (OfficeType.STATE_LEG_LOWER, "51")),
    ("Representative in the General Assembly Sixtieth Representative District", (OfficeType.STATE_LEG_LOWER, "60")),
    ("State Board of Ed", (OfficeType.OTHER_STATEWIDE, "state board education")),
    ("Governor of Wayne State University", (OfficeType.OTHER_STATEWIDE, "wayne state university")),
    ("MI Supreme Court Justices", (OfficeType.OTHER_STATEWIDE, "supreme court")),
])
def test_abbreviated_office_labels_keep_explicit_scope(title, expected):
    assert feeds.source_scope(title) == expected


def test_expanding_source_geographic_abbreviations_retains_legal_type(monkeypatch):
    captured = []
    monkeypatch.setattr(feeds.common.CountyMunicipalities, "resolve",
                        lambda self, county, name, kind=None: captured.append((county, name)) or "matched")
    index = feeds.VerifiedMunicipalities.__new__(feeds.VerifiedMunicipalities)
    index.resolve("42003", "Up St Clair Ward 1 Dist 2")
    index.resolve("34005", "Bordentown City Election District: Ward 1 - District 2")
    index.resolve("34029", "Pt Pleasant Beach Dist 01")
    assert captured == [("42003", "Upper St Clair Ward 1 Dist 2"),
                        ("34005", "Bordentown City Ward 1 - District 2"),
                        ("34029", "Point Pleasant Beach Dist 01")]


def test_washtenaw_footer_and_candidate_ticket_are_parsed_separately():
    body = '''<p>Precincts Total: 2 Precincts Fully Counted: 2</p>
    <table><tr><th>PRECINCT NAME</th><th>Ann Able\nAlex Another<br>(DEM)</th><th>Bob Baker<br>(REP)</th></tr>
    <tr><td>First Township, Precinct 1</td><td>20</td><td>10</td></tr>
    <tr><td>First Township, Precinct 2</td><td>15</td><td>15</td></tr>
    <tr><td>Totals</td><td>35 58.33%</td><td>25 41.67%</td></tr></table>'''
    result = feeds.parse_washtenaw(body, "Governor & Lt Gov")
    assert result["choices"][0]["name"] == "Ann Able"
    assert result["totals"] == [35, 25] and len(result["precincts"]) == 2
    assert result["progress"] == 1


def pdf_pages():
    header = "Precinct Results Report General Election 11/3/2026\nPrecincts Reporting\n2 of 2 = 100.00%\n"
    contest = '''United States Senator - Vote for not more than 1
    Ann Able   DEM   10 33.33%   20 66.67%   30 50.00%
    Bob Baker  REP   20 66.67%   10 33.33%   30 50.00%
    Cast Votes:     30 100.00%  30 100.00%  60 100.00%'''
    return [header + "First Township, Precinct 1    60 of 100 registered voters = 60.00%\n" + contest,
            header + "Other Township, Precinct 1    60 of 100 registered voters = 60.00%\n" + contest]


def test_pdf_adds_candidate_totals_once_without_adding_ballot_modes_twice():
    from ingestion.municipal_canvass_pdf import parse_pages
    parsed = parse_pages(pdf_pages(), feeds.source_scope)
    assert parsed[0]["totals"] == [60, 60]
    assert parsed[0]["precincts"][0][1] == [30, 30]


def test_pdf_rejects_incorrect_ballot_mode_sum():
    from ingestion.municipal_canvass_pdf import parse_pages
    pages = pdf_pages()
    pages[0] = pages[0].replace("10 33.33%", "11 33.33%", 1)
    with pytest.raises(ValueError, match="reconcile"):
        parse_pages(pages, feeds.source_scope)


def test_pdf_rejects_missing_precinct_and_wrong_election():
    from ingestion.municipal_canvass_pdf import parse_pages
    with pytest.raises(ValueError, match="missing reporting precincts"):
        parse_pages(pdf_pages()[:1], feeds.source_scope)
    pages = [page.replace("11/3/2026", "11/5/2024") for page in pdf_pages()]
    with pytest.raises(ValueError, match="date/stage"):
        parse_pages(pages, feeds.source_scope)


def test_pdf_rejects_duplicate_precinct_and_contest():
    from ingestion.municipal_canvass_pdf import parse_pages
    pages = pdf_pages()
    with pytest.raises(ValueError, match="Duplicate"):
        parse_pages([pages[0], pages[0]], feeds.source_scope)


def test_pdf_ballot_question_without_vote_for_heading_is_imported():
    from ingestion.municipal_canvass_pdf import parse_pages
    pages = [p.replace('United States Senator - Vote for not more than 1', 'Proposal 2026-1')
               .replace('Ann Able   DEM', 'Yes').replace('Bob Baker  REP', 'No') for p in pdf_pages()]
    result = parse_pages(pages, feeds.source_scope)
    assert result[0]['title'] == 'Proposal 2026-1'
    assert result[0]['totals'] == [60, 60]
    assert [c['name'] for c in result[0]['choices']] == ['Yes', 'No']
