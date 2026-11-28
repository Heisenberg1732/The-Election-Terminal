"""NCSBE adapter: parsing, contest mapping, county rows, reporting basis, caching. Synthetic fixtures only (no real election numbers)."""
import asyncio
import io
import zipfile
from datetime import date, datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.models.election import ElectionType, OfficeType
from app.services import ncsbe_client as nc
from app.services.results_provider import REPORTING_BASIS_COUNTIES
from app.services.source_fetch import DisallowedSource

HEADER = ["County", "Election Date", "Precinct", "Contest Group ID", "Contest Type", "Contest Name", "Choice", "Choice Party", "Vote For", "Election Day", "Early Voting", "Absentee by Mail", "Provisional", "Total Votes", "Real Precinct"]


def r(county, contest, choice, party, day=0, early=0, mail=0, prov=0, precinct="01", vote_for="1", date_="11/03/2026"):
    total = day + early + mail + prov
    return [county, date_, precinct, "1", "S", contest, choice, party, vote_for, str(day), str(early), str(mail), str(prov), str(total), "Y"]


def make_zip(rows, members=1):
    text = "\n".join("\t".join(x) for x in [HEADER] + rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("results_pct_20261103.txt", text)
        for n in range(members - 1):
            z.writestr(f"x{n}.txt", "x")
    return buf.getvalue()


SENATE_ROWS = [
    r("ALAMANCE", "US SENATE", "Roy Cooper", "DEM", day=60, early=30, mail=10, precinct="01"),
    r("ALAMANCE", "US SENATE", "Roy Cooper", "DEM", day=5, precinct="02"),
    r("ALAMANCE", "US SENATE", "Michael Whatley", "REP", day=40, early=20, precinct="01"),
    r("WAKE", "US SENATE", "Roy Cooper", "DEM", day=200),
    r("WAKE", "US SENATE", "Michael Whatley", "REP", day=100),
    r("ANSON", "US SENATE", "Roy Cooper", "DEM"),                       # a county with no votes yet
    r("ANSON", "US SENATE", "Michael Whatley", "REP"),
]
COUNTIES = {"alamance": "37001", "wake": "37183", "anson": "37007"}


def records_for(rows, contest, measure=False, counties=COUNTIES):
    parsed = nc.parse_precinct_zip(make_zip(rows))
    return nc.contest_to_records(parsed.contests[contest], counties, now=datetime(2026, 11, 3, 23, tzinfo=timezone.utc), published_at=None, measure=measure)


def test_county_rows_sum_precincts_of_that_county_only_and_statewide_is_the_sum_of_counties():
    recs = records_for(SENATE_ROWS, "US SENATE")
    by = {(x.candidate_external_id, x.county_fips): x for x in recs}
    assert by[("Roy Cooper", "37001")].votes == 105                      # 60+30+10 in precinct 01 plus 5 in precinct 02
    assert by[("Roy Cooper", "37183")].votes == 200 and by[("Michael Whatley", "37001")].votes == 60
    assert by[("Roy Cooper", None)].votes == 305 and by[("Michael Whatley", None)].votes == 160
    assert by[("Roy Cooper", None)].vote_pct == pytest.approx(305 / 465)
    assert by[("Roy Cooper", "37001")].vote_pct == pytest.approx(105 / 165)


def test_reporting_is_counties_with_votes_and_never_final():
    recs = records_for(SENATE_ROWS, "US SENATE")
    statewide = next(x for x in recs if x.county_fips is None)
    assert statewide.reporting_basis == REPORTING_BASIS_COUNTIES and statewide.pct_reporting == pytest.approx(2 / 3)       # Alamance and Wake have votes, Anson none
    anson = next(x for x in recs if x.county_fips == "37007")
    assert anson.pct_reporting == 0.0 and anson.votes == 0
    assert not any(x.is_final for x in recs)


def test_a_contest_with_no_votes_published_returns_no_records_not_zero_rows():
    rows = [r("ALAMANCE", "US SENATE", "Roy Cooper", "DEM"), r("ALAMANCE", "US SENATE", "Michael Whatley", "REP")]
    assert records_for(rows, "US SENATE") == []


def test_multi_seat_contests_are_not_represented():
    rows = [r("ALAMANCE", "NC SOMETHING", "A", "REP", day=5, vote_for="2"), r("ALAMANCE", "NC SOMETHING", "B", "DEM", day=3, vote_for="2")]
    assert records_for(rows, "NC SOMETHING") == []


def test_a_county_name_the_app_cannot_match_exactly_is_skipped_not_guessed():
    recs = records_for(SENATE_ROWS, "US SENATE", counties={"alamance": "37001"})
    assert {x.county_fips for x in recs} == {None, "37001"}


def test_county_name_normalization_is_case_and_punctuation_only():
    assert nc.norm_county("NEW HANOVER") == "new hanover" and nc.norm_county("McDowell") == "mcdowell" and nc.norm_county("ST. MARY'S") == "st marys"


def test_ballot_measures_keep_the_ballots_own_for_against_wording():
    title = "CONSTITUTIONAL AMENDMENT - REQUIRE PHOTO ID FOR VOTING"
    rows = [r("WAKE", title, "For", "", day=70), r("WAKE", title, "Against", "", day=30)]
    recs = records_for(rows, title, measure=True)
    assert {x.candidate_external_id for x in recs} == {"For", "Against"}
    assert nc.contest_name_for(OfficeType.BALLOT_MEASURE, "Voter ID Amendment (SB 921)") == title
    assert nc.contest_name_for(OfficeType.BALLOT_MEASURE, "Something Else") is None


def test_contest_names_for_offices():
    assert nc.contest_name_for(OfficeType.SENATE, None) == "US SENATE"
    assert nc.contest_name_for(OfficeType.HOUSE, "01") == "US HOUSE OF REPRESENTATIVES DISTRICT 01"
    assert nc.contest_name_for(OfficeType.STATE_LEG_LOWER, "001") == "NC HOUSE OF REPRESENTATIVES DISTRICT 001"
    assert nc.contest_name_for(OfficeType.STATE_LEG_UPPER, "7") == "NC STATE SENATE DISTRICT 07"
    assert nc.contest_name_for(OfficeType.GOVERNOR, None) is None and nc.contest_name_for(OfficeType.HOUSE, None) is None


def test_voting_method_columns_are_kept_per_county_choice():
    parsed = nc.parse_precinct_zip(make_zip(SENATE_ROWS))
    tally = parsed.contests["US SENATE"].choices[("Roy Cooper", "DEM")]["ALAMANCE"]
    assert tally.total == 105 and tally.methods == {"election_day": 65, "early_voting": 30, "absentee_mail": 10, "provisional": 0}


def test_unsafe_or_malformed_archives_are_refused():
    with pytest.raises(ValueError, match="exactly one"):
        nc.parse_precinct_zip(make_zip(SENATE_ROWS, members=2))
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("a.txt", "County\tOnly\nX\tY")
    with pytest.raises(ValueError, match="missing columns"):
        nc.parse_precinct_zip(bad.getvalue())


# ---- provider -------------------------------------------------------------------------------------------------------------------------------------------
def race(office_type=OfficeType.SENATE, district=None, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), state="37"):
    return SimpleNamespace(office=SimpleNamespace(state_fips=state, type=office_type, district=district), election_type=election_type, election_date=election_date)


def provider_with(handler):
    p = nc.NcsbeResultsProvider(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    p._counties = dict(COUNTIES)
    return p


async def test_one_download_serves_every_race_and_a_304_reuses_the_parsed_file(monkeypatch):
    calls = []
    payload = make_zip(SENATE_ROWS + [r("WAKE", "US HOUSE OF REPRESENTATIVES DISTRICT 02", "X", "DEM", day=10)])

    def handler(request):
        calls.append(request.headers.get("if-none-match"))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=payload, headers={"etag": '"v1"', "last-modified": "Thu, 05 Nov 2026 02:00:00 GMT"})

    p = provider_with(handler)
    senate, house = await asyncio.gather(p.fetch_results(race()), p.fetch_results(race(OfficeType.HOUSE, "02")))
    assert senate and house and p.downloads == 1 and len(calls) == 1                                    # concurrent races share one download
    assert senate[0].source_published_at == datetime(2026, 11, 5, 2, 0, tzinfo=timezone.utc)            # the source's own stamp, not the fetch time
    p._fetched_at = 0.0                                                                                  # cache expired: revalidated, not re-downloaded
    again = await p.fetch_results(race())
    assert calls[-1] == '"v1"' and p.downloads == 1 and again


async def test_other_states_primaries_wrong_dates_and_unmapped_offices_return_none_without_a_request():
    def handler(request):
        raise AssertionError("no request expected")

    p = provider_with(handler)
    assert await p.fetch_results(race(state="45")) is None
    assert await p.fetch_results(race(election_type=ElectionType.PRIMARY)) is None
    assert await p.fetch_results(race(election_date=date(2026, 3, 3))) is None
    assert await p.fetch_results(race(OfficeType.GOVERNOR)) is None


async def test_a_file_for_another_election_is_never_read_as_this_one():
    payload = make_zip([r("WAKE", "US SENATE", "Roy Cooper", "DEM", day=5, date_="03/03/2026")])
    p = provider_with(lambda request: httpx.Response(200, content=payload))
    assert await p.fetch_results(race()) is None


async def test_http_errors_propagate_so_the_live_updater_records_the_outage_and_keeps_last_good_data():
    p = provider_with(lambda request: httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await p.fetch_results(race())


def test_only_the_reviewed_https_host_is_accepted():
    with pytest.raises(DisallowedSource):
        nc.NcsbeResultsProvider(url="https://evil.example.com/results.zip")
    with pytest.raises(DisallowedSource):
        nc.NcsbeResultsProvider(url="http://s3.amazonaws.com/dl.ncsbe.gov/x.zip")


def test_north_carolina_is_wired_into_the_default_provider_and_counted_as_covered(monkeypatch):
    from app.services import results_provider, state_results_coverage

    monkeypatch.delenv("AP_ELECTIONS_API_KEY", raising=False)
    composite = results_provider.get_results_provider()
    assert any(isinstance(p, nc.NcsbeResultsProvider) for p in composite.providers)
    assert composite.covers_state("37")
    monkeypatch.setattr(state_results_coverage, "_BESPOKE_COVERAGE", None)
    assert "37" in state_results_coverage._bespoke_states()


async def test_the_composite_only_asks_the_north_carolina_provider_about_north_carolina():
    from app.services.results_provider import CompositeResultsProvider

    asked = []

    class Spy(nc.NcsbeResultsProvider):
        async def fetch_results(self, race):
            asked.append(race.office.state_fips)
            return None

    composite = CompositeResultsProvider([Spy()])
    await composite.fetch_results(race(state="45"))
    await composite.fetch_results(race(state="37"))
    assert asked == ["37"]
