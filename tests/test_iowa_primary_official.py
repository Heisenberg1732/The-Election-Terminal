"""Iowa's June 2026 primary figures against the Secretary of State's files: which contest is which race, who a choice is, and what may be corrected."""
from types import SimpleNamespace

from app.models.election import OfficeType
from ingestion import iowa_primary_official as official


def test_titles_name_the_office_district_and_primary_party():
    assert official.parse_title("Governor and Lt. Governor") == (OfficeType.GOVERNOR, None, None)
    assert official.parse_title("United States Senator - Rep.") == (OfficeType.SENATE, None, "REP")
    assert official.parse_title("State Representative District 7 - Dem.") == (OfficeType.STATE_LEG_LOWER, "007", "DEM")
    assert official.parse_title("County Sheriff") is None


def test_a_governor_ticket_is_matched_by_the_candidate_for_governor():
    def candidate(number, name):
        return SimpleNamespace(id=number, name=name, withdrawn=False)

    race = SimpleNamespace(id=1, office=SimpleNamespace(type=OfficeType.GOVERNOR), election_type=SimpleNamespace(value="GENERAL"),
                           candidates=[candidate(1, "Zach Lahn"), candidate(2, "Rob Sand"), candidate(3, "Write-in")])
    mapping = official.candidates_for(race, ["Zach Lahn and Derek Wulf", "Rob Sand and Jane Doe", "Write-in"], lambda c: 0)
    assert {index: c.id for index, c in mapping.items()} == {0: 1, 1: 2, 2: 3}


def test_primary_corrections_change_only_differing_figures_and_never_move_a_marked_winner():
    def row(candidate, votes, winner=None):
        return SimpleNamespace(candidate_id=candidate, votes=votes, winner=winner, advanced=None)

    stale = {1: row(1, 51, winner=True), 2: row(2, 18)}
    changes = official.corrections(stale, {1: 153, 2: 53}, 207, True)
    assert [(r.candidate_id, votes, share) for r, votes, share in changes] == [(1, 153, 0.7391), (2, 53, 0.256)]
    assert official.corrections({1: row(1, 153), 2: row(2, 53)}, {1: 153, 2: 53}, 207, True) == []
    assert official.corrections(stale, {1: 40, 2: 60}, 100, True) is None
    assert len(official.corrections(stale, {1: 40, 2: 60}, 100, False)) == 2          # a county the race's winner did not carry
