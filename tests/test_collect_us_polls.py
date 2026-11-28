"""Real-source shapes, conservative race matching and repeat-safe poll imports."""
import copy
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, GenericBallotPoll, Office, OfficeType, Poll, Race, RaceStatus, State, TopicPoll
from app.services import polling_review_queue
from app.services.polling_scheduler import PollingScheduler, US_DAILY_KEY
from app.services.polling_state import PollingState
from ingestion import collect_us_polls as collector

TODAY = date(2026, 10, 28)


@pytest.fixture
def db(monkeypatch, tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(polling_review_queue, "QUEUE_PATH", tmp_path / "review.json")
    session.add(State(fips="42", abbr="PA", name="Pennsylvania", timezone_ids="America/New_York"))
    session.flush()
    yield session
    session.close()
    engine.dispose()


def make_race(db, kind=OfficeType.SENATE, district=None):
    office = Office(state_fips="42", type=kind, district=district)
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    db.add_all([Candidate(race_id=race.id, name="Alpha Example", party="DEM"), Candidate(race_id=race.id, name="Beta Example", party="REP")])
    db.flush()
    db.refresh(race)
    return race


def api_poll():
    return {"type": "senate", "cycle": "2026", "officeType": "U.S. Senate", "electionDate": "2026-11-03", "state": "PA",
        "displayName": "Example Research", "endDate": "10/26/26", "url": "https://example.org/original-poll",
        "questions": [{"sampleSize": 1000, "population": "lv", "stage": "general", "answers": [
            {"candidateName": "Alpha Example", "party": "DEM", "pct": 49},
            {"candidateName": "Beta Example", "party": "REP", "pct": 45},
            {"candidateName": "Don't know", "party": "NONE", "pct": 6}]}]}


def test_api_question_matches_existing_race_and_reimport_is_idempotent(db):
    race = make_race(db)
    rejected = Counter()
    questions = list(collector.api_questions([api_poll()], [race], {"42": "PA"}, TODAY, rejected))
    assert len(questions) == 1 and len(questions[0].responses) == 2
    first = collector.import_questions(db, questions)
    second = collector.import_questions(db, questions)
    assert first["inserted"] == 1 and second["duplicate"] == 1
    assert db.query(Poll).count() == 1 and len(db.query(Poll).one().responses) == 2


def test_explicit_source_partisan_metadata_is_preserved(db):
    race = make_race(db)
    poll = api_poll()
    poll['partisan'] = 'DEM'
    questions = list(collector.api_questions([poll], [race], {'42': 'PA'}, TODAY, Counter()))
    collector.import_questions(db, questions)
    assert db.query(Poll).one().house_effect_party == 'DEM'


@pytest.mark.parametrize("change", ["wrong_candidate", "wrong_year", "future_date", "hypothetical", "subgroup", "after_election"])
def test_ineligible_or_ambiguous_api_rows_do_not_create_polls(db, change):
    race = make_race(db)
    poll = api_poll()
    if change == "wrong_candidate": poll["questions"][0]["answers"][0]["candidateName"] = "Hypothetical Person"
    elif change == "wrong_year": poll["cycle"] = "2024"
    elif change == "future_date": poll["endDate"] = "12/01/26"
    elif change == "hypothetical": poll["hypothetical"] = "TRUE"
    elif change == "subgroup": poll["questions"][0]["subpopulation"] = "Independents"
    else: poll["endDate"] = "11/04/26"
    assert not list(collector.api_questions([poll], [race], {"42": "PA"}, date(2026, 11, 10) if change == "after_election" else TODAY, Counter()))
    assert db.query(Poll).count() == 0


def test_generic_ballot_and_presidential_approval_are_not_race_polls(db):
    generic = api_poll()
    generic.update(type="house", officeType="U.S. House", state="US")
    approval = copy.deepcopy(generic)
    approval.update(type="approval")
    approval["questions"][0]["answers"] = [{"politician": "Donald Trump", "yes": 40, "no": 56, "alternateAnswers": 4}]
    questions = list(collector.api_questions([generic, approval], [], {}, TODAY, Counter()))
    collector.import_questions(db, questions)
    assert db.query(GenericBallotPoll).count() == 1
    assert db.query(TopicPoll).one().topic == "PRESIDENTIAL_APPROVAL"
    assert db.query(Poll).count() == 0


RELEASE = """<html><body><p>Published weighted likely voter results.</p><dl>
<dt>Election date</dt><dd>November 3, 2026</dd><dt>Field dates</dt><dd>October 10-14, 2026</dd><dt>Sample</dt><dd>464 likely voters</dd></dl>
<table aria-label="HD-131 ballot with leaners"><tbody>
<tr><th>Alpha Example (D)</th><td>50%</td><td>51%</td></tr><tr><th>Beta Example (R)</th><td>46%</td><td>46%</td></tr>
</tbody></table></body></html>"""
URL = "https://projects.statenavigate.com/interactives/pa/hd-131-poll-october-2026/"


def test_original_district_release_can_seed_only_its_verified_race_and_candidates(db):
    questions = collector.navigate_release(db, RELEASE, URL, TODAY)
    assert len(questions) == 1 and questions[0].sample == 464
    collector.import_questions(db, questions)
    race = db.query(Race).one()
    assert race.office.type == OfficeType.STATE_LEG_LOWER and race.office.district == "131"
    assert {c.name for c in race.candidates} == {"Alpha Example", "Beta Example"}
    assert sum(r.pct for r in db.query(Poll).one().responses) == .97
    again = collector.navigate_release(db, RELEASE, URL, TODAY)
    assert collector.import_questions(db, again)["duplicate"] == 1
    assert db.query(Race).count() == 1 and db.query(Candidate).count() == 2


def test_dry_run_of_missing_district_release_does_not_create_entities(db):
    assert collector.navigate_release(db, RELEASE, URL, TODAY, dry_run=True) == []
    assert db.query(Office).count() == db.query(Race).count() == db.query(Candidate).count() == 0


def test_daily_lane_has_persistent_daily_schedule_and_publishes_topic_revision(tmp_path):
    now = datetime(2026, 10, 28, tzinfo=timezone.utc)
    calls = []
    def sweep():
        calls.append(1)
        return {"sources": {"test": {"status": "ok"}}, "inserted": 2, "errors": []}
    scheduler = PollingScheduler(state=PollingState(tmp_path / "state.json"), sources=(), us_daily_sweep=sweep, clock=lambda: now)
    result = scheduler.work(US_DAILY_KEY, "us_daily")
    assert result["changed"] and len(calls) == 1
    record = scheduler.state.get(US_DAILY_KEY)
    assert datetime.fromisoformat(record["next_due_at"]) == now + timedelta(hours=6)
    assert not scheduler.state.is_due(US_DAILY_KEY, now + timedelta(hours=5))
    assert "/api/topic-poll/" in scheduler.revisions_public()["sources"][US_DAILY_KEY]["api_prefixes"]
    reloaded = PollingState(tmp_path / "state.json")
    assert not reloaded.is_due(US_DAILY_KEY, now + timedelta(hours=5)) and reloaded.is_due(US_DAILY_KEY, now + timedelta(hours=6, minutes=1))


def test_mixed_ranked_choice_rounds_are_not_combined(db):
    race = make_race(db)
    poll = api_poll()
    poll['questions'][0]['answers'][0]['rankedChoiceFinal'] = 'TRUE'
    rejected = Counter()
    assert not list(collector.api_questions([poll], [race], {'42': 'PA'}, TODAY, rejected))
    assert rejected['mixed_rcv_rounds'] == 1


def test_yougov_parser_keeps_distinct_question_wordings_separate(monkeypatch):
    text = '''The Economist/YouGov Poll
Sample 1440 U.S. Registered Voters
Conducted October 23-26, 2026
1. Would you say things in this country today are...
Generally headed in the right direction ...29%
Off on the wrong track ...63%
Not sure ...8%
2. What is the most important problem facing the country?
Economy ...70%
Other ...30%
69. Which of these is the most important issue for you?
Inflation/prices ...32%
Jobs and the economy ...68%
'''
    class Page:
        def extract_text(self): return text
    class Reader:
        pages = [Page()]
    monkeypatch.setattr(collector, 'PdfReader', lambda _: Reader())
    questions = list(collector.yougov_questions(b'fixture', 'https://example.org/poll.pdf', TODAY))
    assert [q.target for q in questions] == ['RIGHT_DIRECTION', 'MOST_IMPORTANT_ISSUE']
    assert questions[0].responses['Right direction'] == .29
    assert questions[1].responses == {'Inflation/prices': .32, 'Jobs and the economy': .68}


def test_gallup_subgroup_does_not_inherit_national_sample(monkeypatch):
    rows = '\n'.join(label + ' ' + ' '.join(f'{v}%' for v in values) for label, values in (
        ('Favorable', [38]*12 + [37,70,38,38,38]),
        ('Unfavorable', [54]*12 + [54,21,54,54,54]),
        ('HEARD OF, NO OPINION (VOL)', [3]*12 + [4,3,3,3,3]),
        ('NEVER HEARD OF (VOL)', [4]*12 + [4,5,4,4,4]),
        ('(Refuse)', [2]*12 + [2,1,2,2,2])))
    class Page:
        def __init__(self, text): self.text = text
        def extract_text(self): return self.text
    class Reader:
        pages = [Page('GALLUP NEWS SERVICE\nResults based on interviews conducted September 1-17, 2026, sample 1,000 adults'),
                 Page('Republican Independent Democrat\n' + rows + '\nQN57A: Democratic Socialists of America')]
    monkeypatch.setattr(collector, 'PdfReader', lambda _: Reader())
    questions = list(collector.gallup_dsa_questions(b'fixture', 'https://example.org/poll.pdf', TODAY))
    assert len(questions) == 2 and all(q.sample is None for q in questions)
    assert questions[0].target == 'DSA_FAVORABILITY_IND'
    assert questions[0].responses['Favorable'] == .37
    assert questions[1].responses['Favorable'] == .70


def test_repeated_api_cursor_fails_instead_of_silently_truncating():
    web = collector.Web()
    web.get = lambda *a, **k: b'{"results": [{"pollId": "example"}], "cursor": "repeated"}'
    with pytest.raises(ValueError, match='pagination'):
        web.api('senate')


def test_wikipedia_supplement_is_bounded_and_rotates_to_later_pages(db, monkeypatch, tmp_path):
    for number in range(5):
        make_race(db, OfficeType.BALLOT_MEASURE, f'Proposition {number}')
    db.commit()
    monkeypatch.setattr(collector, 'REPORT', tmp_path / 'report.json')
    monkeypatch.setattr(collector.time, 'sleep', lambda _: None)
    monkeypatch.setattr(collector, 'WIKI_PAGE_LIMIT', 3)
    urls = []
    class Web:
        def get(self, url):
            urls.append(url)
            return b'No polling table on this page.'
    first = collector.main(sections=('wikipedia',), session_factory=lambda: db, web=Web())
    assert len(urls) == first['wikipediaVisitedPages'] == 3
    assert first['wikipediaNextOffset'] == 3
    second = collector.main(sections=('wikipedia',), session_factory=lambda: db, web=Web())
    assert second['wikipediaVisitedPages'] == 3
    assert len(set(urls)) == 5


def test_missing_wikipedia_article_is_a_coverage_gap_not_a_source_outage(db, monkeypatch, tmp_path):
    make_race(db, OfficeType.ATTORNEY_GENERAL)
    db.commit()
    monkeypatch.setattr(collector, 'REPORT', tmp_path / 'report.json')
    monkeypatch.setattr(collector.time, 'sleep', lambda _: None)
    class Web:
        def get(self, url):
            response = collector.requests.Response()
            response.status_code = 404
            raise collector.requests.HTTPError('404 not found', response=response)
    result = collector.main(sections=('wikipedia',), session_factory=lambda: db, web=Web())
    assert result['errors'] == []
    assert list(result['sources'].values())[0]['status'] == 'not_available'


def test_daily_lane_does_not_claim_success_when_only_missing_articles_were_seen(tmp_path):
    scheduler = PollingScheduler(state=PollingState(tmp_path / 'state.json'), sources=(),
        us_daily_sweep=lambda: {'sources': {'missing': {'status': 'not_available'}}, 'errors': [], 'inserted': 0})
    assert not scheduler.work(US_DAILY_KEY, 'us_daily')['ok']
