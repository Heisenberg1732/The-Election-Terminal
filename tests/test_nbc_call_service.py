from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State
from app.services import nbc_call_service, nbc_client


class _StateOnlySession:
    """Minimal fake Session -- resolves any State query to a real, fixed
    State row, matching test_routes_map.py's own _StateOnlySession
    convention."""

    def __init__(self, state: State):
        self._state = state

    def query(self, model):
        return self

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._state


def _race(office_type=OfficeType.SENATE, election_type=ElectionType.PRIMARY, district=None) -> Race:
    race = Race(id=1, office_id=1, election_type=election_type, party="REP")
    race.office = Office(state_fips="02", type=office_type, district=district)
    race.candidates = [
        Candidate(id=1, race_id=1, name="Dan Sullivan", party="REP", withdrawn=False),
        Candidate(id=2, race_id=1, name="Daniel J. Sullivan", party="REP", withdrawn=False),
    ]
    return race


_REAL_SENATE_RESPONSE = {
    "races": [{
        "summary": {
            "callStatusCode": "M",
            "callStatusText": "Runoff",
            "candidates": [
                {"callStatus": "P", "code": 64262, "name": "Dan Sullivan", "firstName": "Dan", "lastName": "Sullivan",
                 "isWinner": True, "votes": 50988, "party": "gop"},
                {"callStatus": "", "code": 177716, "name": "Daniel Sullivan Jr.", "firstName": "Daniel",
                 "lastName": "Sullivan", "isWinner": False, "votes": 2785, "party": "gop"},
            ],
        },
    }],
}


def test_fetch_corroboration_votes_matches_real_candidates_by_real_vote_count(monkeypatch):
    monkeypatch.setattr(nbc_client, "fetch_race_json", lambda url: _REAL_SENATE_RESPONSE)
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = nbc_call_service.fetch_corroboration_votes_for_race(db, _race())

    assert result is not None
    # Never NBC's own editorial isWinner/callStatus fields -- only real vote counts.
    assert result == {1: 50988, 2: 2785}


def test_fetch_corroboration_votes_none_for_unsupported_office(monkeypatch):
    called = []
    monkeypatch.setattr(nbc_client, "fetch_race_json", lambda url: called.append(url) or _REAL_SENATE_RESPONSE)
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = nbc_call_service.fetch_corroboration_votes_for_race(db, _race(office_type=OfficeType.LIEUTENANT_GOVERNOR))
    assert result is None
    assert called == []  # never even attempted a real fetch for an unsupported office


def test_fetch_corroboration_votes_none_for_general_election_currently(monkeypatch):
    called = []
    monkeypatch.setattr(nbc_client, "fetch_race_json", lambda url: called.append(url) or _REAL_SENATE_RESPONSE)
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = nbc_call_service.fetch_corroboration_votes_for_race(db, _race(election_type=ElectionType.GENERAL))
    assert result is None
    assert called == []


def test_fetch_corroboration_votes_none_when_nbc_has_no_page(monkeypatch):
    monkeypatch.setattr(nbc_client, "fetch_race_json", lambda url: None)
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    assert nbc_call_service.fetch_corroboration_votes_for_race(db, _race()) is None


def test_fetch_corroboration_votes_none_when_no_candidate_matches(monkeypatch):
    monkeypatch.setattr(nbc_client, "fetch_race_json", lambda url: _REAL_SENATE_RESPONSE)
    race = _race()
    race.candidates = [Candidate(id=1, race_id=1, name="Nobody Real", party="REP", withdrawn=False)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    assert nbc_call_service.fetch_corroboration_votes_for_race(db, race) is None


_REAL_HOUSE_RESPONSE = {
    "districtTables": [{
        "races": [{
            "name": "District 1", "district": 1,
            "candidates": [
                {"callStatus": "P", "code": 1, "name": "Nick Begich III", "firstName": "Nick", "lastName": "Begich",
                 "isWinner": True, "votes": 53078, "party": "gop"},
            ],
        }],
    }],
}


def test_fetch_corroboration_votes_uses_house_district_extraction(monkeypatch):
    monkeypatch.setattr(nbc_client, "fetch_race_json", lambda url: _REAL_HOUSE_RESPONSE)
    race = _race(office_type=OfficeType.HOUSE, district="01")
    race.candidates = [Candidate(id=1, race_id=1, name="Nick Begich III", party="REP", withdrawn=False)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = nbc_call_service.fetch_corroboration_votes_for_race(db, race)
    assert result == {1: 53078}
