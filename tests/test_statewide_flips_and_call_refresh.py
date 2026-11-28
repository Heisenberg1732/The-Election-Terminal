from datetime import date, datetime, timedelta, timezone

import pytest

from app.models.election import CallBasis, County, OfficeType, RaceStatus, ResultSnapshot, State
from app.services import election_night_summary, live_updater
from app.services.results_provider import MockResultsProvider, RaceResultRecord
from tests.test_live_updater import _make_db, _make_race, _RecordingBroadcast


NOW = datetime(2026, 11, 4, 12, tzinfo=timezone.utc)


def house_race(db):
    db.add(State(fips="53", abbr="WA", name="Washington", timezone_ids="America/Los_Angeles"))
    db.add(County(fips="53001", state_fips="53", name="Adams"))
    db.commit()
    race = _make_race(db, 1, OfficeType.HOUSE, "53", RaceStatus.CALLED, called_at=NOW - timedelta(hours=12), election_date=date(2026, 11, 3))
    race.call_basis = CallBasis.NETWORK_PROJECTION
    return race


def source_rows(race, when, votes=(600, 400)):
    return [
        RaceResultRecord(
            candidate.name,
            None,
            count,
            count / sum(votes),
            0.99,
            False,
            when,
            reporting_basis="source_progress",
            candidate_id=candidate.id,
            source_provider="nbc_general:test",
            network_call=index == 0,
        )
        for index, (candidate, count) in enumerate(zip(sorted(race.candidates, key=lambda candidate: candidate.id), votes))
    ]


@pytest.mark.asyncio
async def test_called_house_refresh_repairs_missing_winner_and_broadcasts_unchanged_votes():
    db = _make_db()
    try:
        race = house_race(db)
        rows = source_rows(race, NOW - timedelta(minutes=5))
        live_updater._write_matched_snapshots(db, race, rows, "seed")
        db.commit()
        assert not any(row.winner for row in db.query(ResultSnapshot).all())
        broadcast = _RecordingBroadcast()
        await live_updater.poll_once(db, MockResultsProvider({race.id: source_rows(race, NOW)}), broadcast, now=NOW)
        current = election_night_summary.latest_statewide_by_race(db, [race.id])[race.id]
        assert [row.candidate_id for row in current if row.winner] == [rows[0].candidate_id]
        assert db.query(ResultSnapshot).count() == 2
        assert any(message.get("type") == "race_update" for message in broadcast.messages)
        assert race.status == RaceStatus.CALLED and race.call_basis == CallBasis.NETWORK_PROJECTION
    finally:
        db.close()


@pytest.mark.parametrize("votes, expected_winner", [((601, 400), True), ((400, 601), None)])
def test_accepted_winner_survives_source_changes_only_while_that_candidate_still_leads(votes, expected_winner):
    db = _make_db()
    try:
        race = house_race(db)
        first_candidate_id = min(candidate.id for candidate in race.candidates)
        for index, candidate in enumerate(sorted(race.candidates, key=lambda candidate: candidate.id)):
            db.add(
                ResultSnapshot(
                    race_id=race.id,
                    candidate_id=candidate.id,
                    county_fips=None,
                    votes=(600, 400)[index],
                    pct_reporting=1,
                    is_final=False,
                    timestamp=NOW - timedelta(hours=2),
                    source_provider="official:test",
                )
            )
            db.add(
                ResultSnapshot(
                    race_id=race.id,
                    candidate_id=candidate.id,
                    county_fips=None,
                    votes=(600, 400)[index],
                    pct_reporting=0.99,
                    is_final=False,
                    timestamp=NOW - timedelta(hours=1),
                    reporting_basis="source_progress",
                    source_provider="nbc_general:test",
                    winner=index == 0,
                )
            )
        db.commit()
        live_updater._write_matched_snapshots(db, race, source_rows(race, NOW, votes), "refresh")
        db.flush()
        fresh = db.query(ResultSnapshot).filter_by(timestamp=NOW.replace(tzinfo=None), candidate_id=first_candidate_id).one()
        assert fresh.winner is expected_winner
    finally:
        db.close()


def test_statewide_flip_changes_revision_and_normalizes_party_names():
    db = _make_db()
    try:
        race = house_race(db)
        race.office.type = OfficeType.OTHER_STATEWIDE
        candidate = race.candidates[1]
        snapshot = ResultSnapshot(race_id=race.id, candidate_id=candidate.id, candidate=candidate, votes=600, timestamp=NOW, winner=True, pct_reporting=1.0)
        db.add(snapshot)
        first = election_night_summary.summarize_race(race, [snapshot], RaceStatus.CALLED, {candidate.id: "DEM"})
        race.office.previous_party = "Republican"
        flipped = election_night_summary.summarize_race(race, [snapshot], RaceStatus.CALLED, {candidate.id: "DEM"})
        assert flipped.flipped and flipped.previous_party == "REP"
        assert first.revision != flipped.revision
        race.office.previous_party = "Democratic"
        assert not election_night_summary.summarize_race(race, [snapshot], RaceStatus.CALLED, {candidate.id: "DEM"}).flipped
        assert not election_night_summary.summarize_race(race, [snapshot], RaceStatus.LIVE, {candidate.id: "DEM"}).flipped
    finally:
        db.close()


def test_reviewed_office_baseline_matches_the_election_and_specific_office():
    from ingestion.load_previous_party import apply_reviewed

    db = _make_db()
    try:
        race = house_race(db)
        race.office.type = OfficeType.OTHER_STATEWIDE
        race.office.title = "Insurance Commissioner"
        entry = {
            "state": "WA",
            "office_type": "OTHER_STATEWIDE",
            "title": "Insurance Commissioner",
            "election_date": "2026-11-03",
            "previous_party": "DEM",
            "source_url": "https://example.gov/officers",
        }
        assert apply_reviewed(db, [entry], dry_run=True) == 1
        assert race.office.previous_party is None
        assert apply_reviewed(db, [entry]) == 1
        assert race.office.previous_party == "DEM"
        with pytest.raises(ValueError, match="match uniquely"):
            apply_reviewed(db, [{**entry, "title": "Different office"}])
        with pytest.raises(ValueError, match="match uniquely"):
            apply_reviewed(db, [{**entry, "election_date": "2024-11-05"}])
    finally:
        db.close()


def test_results_flip_badge_requires_an_accepted_call():
    from app.api.routes_map import _with_flip_info

    db = _make_db()
    try:
        race = house_race(db)
        race.office.type = OfficeType.OTHER_STATEWIDE
        race.office.previous_party = "Republican"
        handler = _with_flip_info(lambda **kwargs: {"candidates": [{"party": "DEM", "winner": True}]})
        assert handler(db=db, race_id=race.id)["flipped"]
        race.status = RaceStatus.LIVE
        assert not handler(db=db, race_id=race.id)["flipped"]
    finally:
        db.close()
