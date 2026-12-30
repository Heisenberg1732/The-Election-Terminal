import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

from app.models.election import ElectionType, OfficeType
from app.services import runoff_network_call as call
from app.services.results_provider import RaceResultRecord


def race(**changes):
    office = SimpleNamespace(type=OfficeType.HOUSE, state_fips="22", district="05")
    people = [SimpleNamespace(id=1, name="Gabe Firment", party="REP", withdrawn=False), SimpleNamespace(id=2, name="Patricia Moore", party="DEM", withdrawn=False)]
    fields = dict(id=7, office=office, candidates=people, election_date=date(2026, 12, 12), election_type=ElectionType.GENERAL, is_runoff=True)
    return SimpleNamespace(**{**fields, **changes})


def page(**summary):
    base = dict(officeCode="H", district=5, callStatusCode="P", candidates=[
        dict(name="Gabe Firment", party="gop", isWinner=True, callStatus="P"), dict(name="Patricia Moore", party="dem", isWinner=False, callStatus="")])
    return dict(isRunoff=True, stateAbbr="LA", electionSeason="2026", electionDate="2026-12-12", races=[dict(electionDate="2026-12-12", summary={**base, **summary})])


def test_projection_is_accepted_only_for_the_exact_runoff():
    assert call.projected_winner(page(), race()) == 1
    assert call.projected_winner(page(district=6), race()) is None
    assert call.projected_winner(page(callStatusCode=""), race()) is None
    assert call.projected_winner({**page(), "enableLivePreview": True}, race()) is None          # preview figures are test data
    assert call.projected_winner({**page(), "electionDate": "2026-11-03"}, race()) is None
    assert call.projected_winner(page(candidates=[dict(name="Someone Else", party="gop", isWinner=True, callStatus="P")]), race()) is None
    assert call.page_url(race()).endswith("/2026-elections/louisiana-us-house-district-5-runoff-results")


def test_only_the_projected_candidates_statewide_row_is_marked():
    assert not call.applies(race(is_runoff=False)) and not call.applies(race(election_date=date(2026, 11, 3)))
    now = datetime.now(timezone.utc)
    rows = [RaceResultRecord("Gabe Firment", county, 10, 0.5, 0.5, False, now, candidate_id=cid) for county in (None, "22079") for cid in (1, 2)]

    class Client:
        async def get(self, url, **_):
            return SimpleNamespace(status_code=200, json=page)

    call._cache.clear()
    marked = asyncio.run(call.with_call(race(), rows, Client()))
    assert [(r.county_fips, r.candidate_id) for r in marked if r.network_call] == [(None, 1)]
