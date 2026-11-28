"""Poll Grading pages/APIs and the accuracy factor in the poll averages (improvements.txt 2026-10-22 plan, stages E and F). In-memory database, synthetic firms and ratings; the route
order, the gate, the batch lookup, the hand-calculated weighted averages and the 'nothing changes without ratings' guarantees."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.polling_history as ph
from app.db import Base, get_db
from app.main import app
from app.models.election import Candidate, ElectionType, GenericBallotPoll, GenericBallotResponse, Office, OfficeType, Poll, PollResponse, Race, RaceStatus, State
from app.services import pollster_ratings, polling_service


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.delenv("POLL_ACCURACY_WEIGHTING", raising=False)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    pollster_ratings.clear_cache()
    yield session
    pollster_ratings.clear_cache()
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def seed_race(db):
    db.add(State(fips="33", name="New Hampshire", abbr="NH", timezone_ids="America/New_York"))
    office = Office(type=OfficeType.SENATE, state_fips="33")
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    dem, rep = Candidate(race_id=race.id, name="Dem Candidate", party="DEM"), Candidate(race_id=race.id, name="Rep Candidate", party="REP")
    db.add_all([dem, rep])
    db.commit()
    return race, dem, rep


def add_poll(db, race, dem, rep, pollster, dem_pct, rep_pct, ended=None):
    poll = Poll(race_id=race.id, pollster=pollster, field_end_date=ended or date.today(), source_url="https://example.com/poll")
    db.add(poll)
    db.flush()
    db.add_all([PollResponse(poll_id=poll.id, candidate_id=dem.id, pct=dem_pct), PollResponse(poll_id=poll.id, candidate_id=rep.id, pct=rep_pct)])
    db.commit()
    return poll


def seed_ratings(db, grades: dict, context=pollster_ratings.grading.OVERALL_CONTEXT, active=True, lean=None):
    """grades: {pollster label: grade or None}; creates the pollster, its reviewed alias and a rating in `context` under one version."""
    version = ph.RatingVersion(cutoff=date(2026, 10, 1), method_version="test", data_note="synthetic ratings for tests", pollsters=len(grades), active=active)
    db.add(version)
    db.flush()
    for n, (label, grade) in enumerate(grades.items()):
        pid = f"test:{n}"
        db.add(ph.Pollster(id=pid, name=label, source="test", source_id=str(n), country="USA"))
        db.flush()
        db.add(ph.PollsterAlias(pollster_id=pid, label=label, evidence_type="exact_name_in_source", evidence_note="test fixture"))
        db.add(ph.PollsterRatingSnapshot(version_id=version.id, pollster_id=pid, context=context, grade=grade, status="ESTABLISHED" if grade else "NOT_YET_GRADED",
                                         relative_error=1.0 if grade else None, n_eff=25, contests=25, cycles=3, surveys=40, mean_abs_error_pp=3.2, political_lean=(lean.get(label) if isinstance(lean, dict) else lean), grade_score=(None if grade is None else float(grade) - 0.36), multiplier=pollster_ratings.grading.accuracy_multiplier(grade)))
    db.commit()
    pollster_ratings.clear_cache()                                                              # publishing in this process drops what was remembered about the previous version
    return version


# ---- routes ---------------------------------------------------------------------------------------------------------------------------------------------------------
def test_grading_routes_win_over_the_dynamic_poll_route(client, db):
    seed_ratings(db, {"Alpha": 5})
    page = client.get("/polls/grading")
    assert page.status_code == 200 and "Poll Grading" in page.text and "Alpha" in page.text
    assert client.get("/polls/grading/test:0").status_code == 200
    assert client.get("/polls/grading/nobody").status_code == 404                              # an unknown pollster is a 404, never a race lookup
    assert client.get("/api/poll-grading").json()["total"] == 1


def test_the_directory_is_one_row_per_organization_with_no_method_text_or_election_type(client, db):
    seed_ratings(db, {"Alpha Poll": 5, "Beta Poll": 2, "Gamma Poll": None})
    text = client.get("/polls/grading").text
    assert text.index("Alpha Poll") < text.index("Beta Poll") < text.index("Gamma Poll")        # grade order, ungraded last
    assert "Not yet graded" in text and "synthetic ratings for tests" in text and "4.64" in text    # the score is shown to the hundredth
    assert "How the grades work" not in text and "Election type" not in text
    assert text.count("<tr>") == (1 + 3) + (1 + 2)                                                # directory: header + 3 firms; averages table: header + 2 rows
    data = client.get("/api/poll-grading").json()
    assert [r["pollster"] for r in data["rows"]] == ["Alpha Poll", "Beta Poll", "Gamma Poll"] and data["version"]["data_note"] == "synthetic ratings for tests"
    assert client.get("/polls/grading?ballot=Gov-G&grade=1").text.count("<tr>") == 7            # the retired filter parameters are ignored


def test_equal_scores_sort_by_absolute_miss_rather_than_peer_relative_error(client, db):
    version = seed_ratings(db, {"Alpha": 4, "Beta": 4})
    snapshots = db.query(ph.PollsterRatingSnapshot).filter_by(version_id=version.id).order_by(ph.PollsterRatingSnapshot.pollster_id).all()
    snapshots[0].mean_abs_error_pp, snapshots[0].relative_error = 6.0, 0.5
    snapshots[1].mean_abs_error_pp, snapshots[1].relative_error = 2.0, 1.5
    db.commit()
    assert [r["pollster"] for r in client.get("/api/poll-grading?sort=grade").json()["rows"]] == ["Beta", "Alpha"]
    assert [r["pollster"] for r in client.get("/api/poll-grading?sort=grade_low").json()["rows"]] == ["Alpha", "Beta"]


def test_the_average_poll_table_sits_above_the_directory_and_averages_every_rated_organization(client, db):
    seed_ratings(db, {"Alpha Poll": 5, "Beta Poll": 3, "Gamma Poll": None}, lean={"Alpha Poll": -0.5, "Beta Poll": 0.3})
    text = client.get("/polls/grading").text
    assert text.index("The average U.S. poll") < text.index('id="poll-grading-table"')
    rows = client.get("/api/poll-grading").json()["averages"]
    assert [r["label"][:12] for r in rows] == ["Average poll", "Average orga"]
    assert rows[0]["organizations"] == 3 and rows[0]["graded"] == 2
    assert rows[0]["grade_score"] == pytest.approx(((5 - 0.36) + (3 - 0.36)) / 2)               # equal surveys: the ungraded firm is left out of the grade average, not counted as zero
    assert rows[0]["political_lean"] == pytest.approx(-0.1) and rows[0]["mean_abs_error_pp"] == pytest.approx(3.2)
    assert client.get("/api/poll-grading?q=alpha").json()["averages"][0]["organizations"] == 3   # a search narrows the list, never the average


def test_search_narrows_the_list_and_sort_orders_it_by_grade_lean_and_more(client, db):
    seed_ratings(db, {"Alpha Poll": 5, "Beta Poll": 2, "Gamma Poll": 4}, lean={"Alpha Poll": -0.6, "Beta Poll": 0.7, "Gamma Poll": 0.1})
    names = lambda q: [r["pollster"] for r in client.get(f"/api/poll-grading?{q}").json()["rows"]]
    assert names("q=BETA") == ["Beta Poll"] and names("q=poll") == ["Alpha Poll", "Gamma Poll", "Beta Poll"] and names("q=zzz") == []
    assert names("sort=grade") == ["Alpha Poll", "Gamma Poll", "Beta Poll"] and names("sort=grade_low") == ["Beta Poll", "Gamma Poll", "Alpha Poll"]
    assert names("sort=republican") == ["Beta Poll", "Gamma Poll", "Alpha Poll"] and names("sort=democratic") == ["Alpha Poll", "Gamma Poll", "Beta Poll"]
    assert names("sort=neutral") == ["Gamma Poll", "Alpha Poll", "Beta Poll"] and names("sort=name") == ["Alpha Poll", "Beta Poll", "Gamma Poll"]
    assert names("sort=nonsense") == names("sort=grade")                                         # an unknown sort falls back to the default
    html = client.get("/polls/grading?q=poll&sort=republican").text
    assert 'value="poll"' in html and '<option value="republican" selected>' in html and 'id="pg-suggest"' in html
    assert "No polling organization matches" in client.get("/polls/grading?q=zzz").text


def test_organizations_without_a_lean_sort_last_in_either_direction(client, db):
    seed_ratings(db, {"Aaa": 3, "Bbb": 3, "Ccc": 3}, lean={"Bbb": 0.4})
    for sort in ("republican", "democratic", "neutral"):
        assert [r["pollster"] for r in client.get(f"/api/poll-grading?sort={sort}").json()["rows"]][0] == "Bbb"


def test_the_search_box_suggests_organizations_as_you_type_best_matches_first(client, db):
    seed_ratings(db, {"Marist College": 4, "The Marketing Poll": 3, "Quinnipiac": 5, "Siena": 4})
    matches = client.get("/api/poll-grading-suggest?q=mar").json()["matches"]
    assert [m["name"] for m in matches] == ["Marist College", "The Marketing Poll"]               # names that start with the letters first, then names containing them
    assert matches[0]["id"] == "test:0"
    assert client.get("/api/poll-grading-suggest?q=").json()["matches"] == [] and client.get("/api/poll-grading-suggest?q=zzz").json()["matches"] == []
    assert len(client.get("/api/poll-grading-suggest?q=i").json()["matches"]) <= 8


def test_political_lean_is_shown_on_the_minus_one_to_plus_one_scale(client, db):
    seed_ratings(db, {"Blue Poll": 4}, lean=-0.8)
    text = client.get("/polls/grading").text
    assert "-0.80" in text and "Heavily Democratic" in text and "Political lean" in text and "Bias (pts)" not in text
    assert "-0.80" in client.get("/polls/grading/test:0").text
    assert client.get("/api/poll-grading").json()["rows"][0]["political_lean"] == -0.8
    assert (pollster_ratings.lean_word(0.0), pollster_ratings.lean_word(0.3), pollster_ratings.lean_word(0.9), pollster_ratings.lean_word(None)) == ("Neutral", "Leans Republican", "Heavily Republican", "")
    assert pollster_ratings.format_lean(None) == "n/a" and pollster_ratings.format_lean(0.5) == "+0.50"


def test_pagination_clamps_bad_pages(client, db):
    seed_ratings(db, {f"Firm {n:02}": 3 for n in range(30)})
    first = client.get("/polls/grading").text
    assert "Firm 00" in first and "Firm 29" not in first and "Page 1 of 2" in first                    # 25 per page
    assert "Firm 29" in client.get("/polls/grading?page=2").text
    assert client.get("/polls/grading?page=999").status_code == 200 and client.get("/polls/grading?page=abc").status_code == 200


def test_empty_state_and_html_escaping(client, db):
    assert "No pollster ratings have been published yet" in client.get("/polls/grading").text
    seed_ratings(db, {"<script>alert(1)</script>": 4})
    page = client.get("/polls/grading").text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page                  # external labels are escaped


def test_the_detail_page_shows_polls_beside_results_exclusions_and_paginates(client, db):
    db.add(ph.HistoricalOutcome(contest_id="o1", cycle="2020", election_date=date(2020, 11, 3), country="USA", ballot="Sen-G", location="XX", cand1_name="Dee", cand1_party="DEM",
                                cand1_actual=0.51, cand2_name="Arr", cand2_party="REP", cand2_actual=0.47, known_on=date(2020, 11, 3), source="test"))
    seed_ratings(db, {"Alpha": 4})
    survey = ph.HistoricalSurvey(source="test", source_survey_id="s1", pollster_id="test:0", label="Alpha", field_date=date(2020, 10, 30), field_date_kind="median_field_date", methodology="Live Phone")
    db.add(survey)
    db.flush()
    scored = ph.HistoricalQuestion(source="test", source_question_id="q1", survey_id=survey.id, contest_id="o1", cand1_pct=0.52, cand2_pct=0.45)
    skipped = ph.HistoricalQuestion(source="test", source_question_id="q2", survey_id=survey.id, contest_id="o1", cand1_pct=None, cand2_pct=0.45)
    db.add_all([scored, skipped])
    db.flush()
    db.add_all([
        ph.PollEvaluation(question_id=scored.id, method_version=pollster_ratings.grading.METHOD_VERSION, eligible=True, horizon="0-7", basis="raw_margin",
                          poll_margin_pp=7.0, result_margin_pp=4.0, signed_error_pp=3.0),
        ph.PollEvaluation(question_id=skipped.id, method_version=pollster_ratings.grading.METHOD_VERSION, eligible=False, exclusion_reason="poll did not report both top-two candidates"),
    ])
    db.commit()
    page = client.get("/polls/grading/test:0").text
    assert "Dee (DEM) vs Arr (REP)" in page and "+7.0" in page and "+4.0" in page and "+3.0" in page and "52% – 45%" in page and "51.0% – 47.0%" in page
    assert "Excluded: poll did not report both top-two candidates" in page and "Scored" in page and "median field date" in page
    api = client.get("/api/poll-grading/test:0").json()
    assert api["total"] == 2 and api["exclusions"] == {"poll did not report both top-two candidates": 1} and api["ratings"][0]["grade"] == 4


# ---- batch lookup ---------------------------------------------------------------------------------------------------------------------------------------------------
def test_grade_lookup_is_one_batch_per_version_and_every_u_s_race_uses_the_overall_record(db):
    seed_ratings(db, {"Alpha": 5, "Beta": 1})
    table, version = pollster_ratings.grade_lookup(db, "USA:ALL")
    assert table["Alpha"]["grade"] == 5 and table["Beta"]["multiplier"] == 0.25 and version is not None
    other, _ = pollster_ratings.grade_lookup(db, "BRA:president")
    assert other == {}                                                                          # a U.S. grade is not another country's grade
    for office in (OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.HOUSE, OfficeType.ATTORNEY_GENERAL):
        for stage in (ElectionType.GENERAL, ElectionType.PRIMARY):
            assert pollster_ratings.context_for_race(office, stage) == "USA:ALL"                  # the office does not matter
    assert pollster_ratings.context_for_race(OfficeType.SENATE, ElectionType.GENERAL, country="BRA") is None


def test_a_new_active_version_invalidates_the_cache(db):
    first = seed_ratings(db, {"Alpha": 5})
    assert pollster_ratings.grade_lookup(db, "USA:ALL")[0]["Alpha"]["grade"] == 5
    db.query(ph.RatingVersion).update({"active": False})
    second = ph.RatingVersion(cutoff=date(2026, 10, 2), method_version="test", data_note="v2", pollsters=1, active=True)
    db.add(second)
    db.flush()
    db.add(ph.PollsterRatingSnapshot(version_id=second.id, pollster_id="test:0", context="USA:ALL", grade=2, status="ESTABLISHED", n_eff=25, contests=25, cycles=3, surveys=40, multiplier=0.45))
    db.commit()
    assert pollster_ratings.grade_lookup(db, "USA:ALL")[0]["Alpha"]["grade"] == 5                     # still inside the few-second window: the remembered version answers
    pollster_ratings.clear_cache()                                                                      # (what publishing in this process does)
    table, version = pollster_ratings.grade_lookup(db, "USA:ALL")
    assert version.id == second.id != first.id and table["Alpha"]["grade"] == 2


# ---- the accuracy factor in the averages ------------------------------------------------------------------------------------------------------------------------------
def averaged(result):
    return {c["name"]: c["avg_pct"] for c in result["averaged"]}


def test_without_ratings_or_with_the_gate_off_the_averages_are_exactly_the_old_ones(db, monkeypatch):
    race, dem, rep = seed_race(db)
    add_poll(db, race, dem, rep, "Alpha", 0.52, 0.45)
    add_poll(db, race, dem, rep, "Beta", 0.48, 0.49)
    baseline = averaged(polling_service.average_polling(db, race))
    assert baseline["Dem Candidate"] == pytest.approx(0.50) and baseline["Rep Candidate"] == pytest.approx(0.47)
    seed_ratings(db, {"Alpha": 5, "Beta": 1})                                                   # ratings exist, but the gate is switched off
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "0")
    off = polling_service.average_polling(db, race)
    assert averaged(off) == pytest.approx(baseline) and off["accuracy_weighting"]["enabled"] is False and off["accuracy_weighting"]["rating_version"] is not None
    assert {i["grade"] for i in off["accuracy_by_poll"].values()} == {5, 1}                      # grades are still reported for the detail rows


def test_the_gate_on_weights_whole_surveys_by_their_grade_and_keeps_the_rest(db, monkeypatch):
    race, dem, rep = seed_race(db)
    add_poll(db, race, dem, rep, "Alpha", 0.52, 0.45)                                         # grade 5 -> 1.00
    add_poll(db, race, dem, rep, "Beta", 0.48, 0.49)                                          # grade 1 -> 0.25
    seed_ratings(db, {"Alpha": 5, "Beta": 1})
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    on = polling_service.average_polling(db, race)
    # equal age (both fielded today, weight 1): dem = (.52*1 + .48*.25)/1.25 = .512 ; rep = (.45*1 + .49*.25)/1.25 = .458
    assert averaged(on)["Dem Candidate"] == pytest.approx((0.52 * 1.0 + 0.48 * 0.25) / 1.25) == pytest.approx(0.512)
    assert averaged(on)["Rep Candidate"] == pytest.approx((0.45 + 0.49 * 0.25) / 1.25)
    assert on["accuracy_weighting"]["enabled"] is True and all(i["applied"] for i in on["accuracy_by_poll"].values())
    by_name = {c["name"]: c for c in on["averaged"]}
    assert by_name["Dem Candidate"]["n_polls"] == 2                                             # n_polls stays the real, unweighted count
    assert len(on["polls"]) == 2 and set(on["adjusted_by_poll"]) == {p.id for p in on["polls"]}  # raw rows and the existing keys are intact


def test_the_current_age_weights_still_apply_with_accuracy_on(db, monkeypatch):
    race, dem, rep = seed_race(db)
    add_poll(db, race, dem, rep, "Alpha", 0.60, 0.40, ended=date.today())                      # age weight 1.0, grade 3 -> .65
    add_poll(db, race, dem, rep, "Beta", 0.40, 0.60, ended=date.fromordinal(date.today().toordinal() - 66))
    seed_ratings(db, {"Alpha": 3, "Beta": 3})                                                   # equal grades: the factor cancels, only age weights decide
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    result = polling_service.average_polling(db, race)
    age = 0.5 ** ((66 - polling_service.RECENCY_GRACE_DAYS) / polling_service.RECENCY_HALF_LIFE_DAYS)       # 66 days old: past the 21-day grace, decayed by the 45-day half-life
    assert averaged(result)["Dem Candidate"] == pytest.approx((0.60 * 1.0 + 0.40 * age) / (1.0 + age))


def test_ungraded_and_unmapped_pollsters_use_the_neutral_prior(db, monkeypatch):
    race, dem, rep = seed_race(db)
    add_poll(db, race, dem, rep, "Alpha", 0.52, 0.45)                                         # graded 5
    add_poll(db, race, dem, rep, "Unknown Shop", 0.40, 0.55)                                  # no reviewed alias at all
    seed_ratings(db, {"Alpha": 5})
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    result = polling_service.average_polling(db, race)
    # Alpha 1.00, Unknown .65 (neutral prior): dem = (.52 + .40*.65)/1.65
    assert averaged(result)["Dem Candidate"] == pytest.approx((0.52 + 0.40 * 0.65) / 1.65)
    statuses = {p.pollster: result["accuracy_by_poll"][p.id]["status"] for p in result["polls"]}
    assert statuses == {"Alpha": "ESTABLISHED", "Unknown Shop": "NOT_YET_GRADED"}


def test_a_grade_from_another_country_is_never_used_for_a_senate_race(db, monkeypatch):
    race, dem, rep = seed_race(db)
    add_poll(db, race, dem, rep, "Alpha", 0.52, 0.45)
    add_poll(db, race, dem, rep, "Beta", 0.40, 0.55)
    seed_ratings(db, {"Alpha": 5, "Beta": 1}, context="BRA:president")                          # another country's grades only
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    result = polling_service.average_polling(db, race)
    assert averaged(result)["Dem Candidate"] == pytest.approx((0.52 + 0.40) / 2)               # both ungraded for a U.S. race: identical neutral weights
    assert all(i["grade"] is None for i in result["accuracy_by_poll"].values())


def test_the_generic_ballot_uses_the_same_overall_record(db, monkeypatch):
    for label, dem, rep in (("Alpha", 0.52, 0.45), ("Beta", 0.46, 0.49)):
        poll = GenericBallotPoll(pollster=label, field_end_date=date.today(), source_url="https://example.com")
        db.add(poll)
        db.flush()
        db.add_all([GenericBallotResponse(poll_id=poll.id, party="DEM", pct=dem), GenericBallotResponse(poll_id=poll.id, party="REP", pct=rep)])
    db.commit()
    seed_ratings(db, {"Alpha": 5, "Beta": 1})
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "0")
    off = polling_service.average_generic_ballot(db)
    assert {c["party"]: c["avg_pct"] for c in off["averaged"]}["DEM"] == pytest.approx(0.49)
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    on = polling_service.average_generic_ballot(db)
    assert {c["party"]: c["avg_pct"] for c in on["averaged"]}["DEM"] == pytest.approx((0.52 + 0.46 * 0.25) / 1.25) and on["accuracy_weighting"]["enabled"] is True


def test_equal_multipliers_leave_every_average_unchanged_and_the_batch_costs_one_lookup(db, monkeypatch):
    race, dem, rep = seed_race(db)
    for n in range(12):
        add_poll(db, race, dem, rep, f"Firm {n}", 0.50 + n / 1000, 0.45)
    seed_ratings(db, {f"Firm {n}": 3 for n in range(12)})
    baseline = averaged(polling_service.average_polling(db, race))
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    statements = []
    from sqlalchemy import event

    event.listen(db.get_bind(), "before_cursor_execute", lambda *a, **k: statements.append(a[2]))
    on = polling_service.average_polling(db, race)
    assert averaged(on) == pytest.approx(baseline)                                              # the same grade everywhere: the factor cancels
    lookups = [s for s in statements if "pollster_rating_snapshots" in s or "pollster_aliases" in s]
    assert len(lookups) <= 1                                                                    # twelve polls, at most one batch query for their grades


def test_a_database_without_the_rating_tables_behaves_exactly_as_before(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    from app.models import election

    election.Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if not t.name.startswith(("pollster", "rating_", "historical_", "poll_evaluations"))])
    session = sessionmaker(bind=engine)()
    race, dem, rep = seed_race(session)
    add_poll(session, race, dem, rep, "Alpha", 0.52, 0.45)
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "1")
    result = polling_service.average_polling(session, race)
    assert averaged(result)["Dem Candidate"] == pytest.approx(0.52) and result["accuracy_weighting"]["rating_version"] is None


def test_the_active_version_is_asked_once_for_many_aggregates_and_a_new_one_is_seen_after_the_window(db, monkeypatch):
    seed_ratings(db, {"Alpha": 5})
    from sqlalchemy import event

    statements = []
    event.listen(db.get_bind(), "before_cursor_execute", lambda *a, **k: statements.append(a[2]))
    for _ in range(50):
        pollster_ratings.grade_lookup(db, "USA:ALL")
    assert sum("FROM rating_versions" in s for s in statements) == 1                                    # fifty aggregates, one version query (and one table batch)
    clock = {"now": pollster_ratings.time.monotonic()}
    monkeypatch.setattr(pollster_ratings.time, "monotonic", lambda: clock["now"] + pollster_ratings.ACTIVE_VERSION_TTL_SECONDS + 1)
    pollster_ratings.grade_lookup(db, "USA:ALL")
    assert sum("FROM rating_versions" in s for s in statements) == 2                                    # after the window it looks again


def _tag(html: str, element_id: str) -> str:
    import re

    match = re.search(rf'<[^>]*id="{element_id}"[^>]*>', html)
    assert match, element_id
    return match.group(0)


def test_only_the_us_polls_pages_render_the_dropdown_other_countries_render_the_original_button(client, db):
    seed_ratings(db, {"Alpha": 4})
    for path in ("/polls/grading", "/polls"):
        html = client.get(path).text
        assert "hidden" not in _tag(html, "nav-dropdown-polls") and "hidden" in _tag(html, "polls-nav-link-country"), path          # U.S.: dropdown shown, old button hidden
    for path, iso in (("/polls?country=BRA", "BRA"), ("/polls/brazil/round1", "BRA"), ("/polls/israel", "ISR"), ("/polls/spain", "ESP")):
        html = client.get(path).text
        assert "hidden" in _tag(html, "nav-dropdown-polls"), path                                                                    # no dropdown, no grading menu
        legacy = _tag(html, "polls-nav-link-country")
        assert "hidden" not in legacy and f'href="/polls?country={iso}"' in legacy and "active" in legacy, path                    # the old button, pointing at that country
    assert "hidden" not in _tag(client.get("/polls?country=US").text, "nav-dropdown-polls")


def test_non_us_polling_data_is_untouched_by_grading(client, db):
    """The international static builders and pages are unchanged: grading only ever reads U.S. contexts."""
    seed_ratings(db, {"Alpha": 5})
    assert all(row["context"].startswith("USA:") for row in client.get("/api/poll-grading").json()["rows"])
    assert client.get("/api/poll-grading-lookup?context=BRA:president").json()["labels"] == {}


def test_every_polling_page_shows_its_countrys_flag_and_name_in_the_top_bar(client, db):
    seed_ratings(db, {"Alpha": 4})
    for path, flag, name in (("/polls?country=BRA", "brazil.svg", "Brazil"), ("/polls/brazil/round1", "brazil.svg", "Brazil"), ("/polls/israel", "israel.svg", "Israel"),
                             ("/polls/spain", "spain.svg", "Spain"), ("/polls/legislature/finland", "finland.svg", "Finland")):
        html = client.get(path).text
        label = html[html.index('id="poll-country-topbar-label"'):][:260]
        assert f"/static/images/flags/{flag}" in label and f"<span>{name}</span>" in label, path
    for path in ("/polls", "/polls/grading", "/polls/generic-ballot", "/polls/grading/test:0"):
        html = client.get(path).text
        label = html[html.index('id="poll-country-topbar-label"'):][:260]
        assert "/static/images/flags/us.svg" in label and "<span>United States</span>" in label, path          # the U.S. polls pages say United States
    assert "poll-country-topbar-label" not in client.get("/").text                                          # the map pages keep their own labels


def test_the_organization_weighting_is_on_by_default_and_switches_off_with_zero(db, monkeypatch):
    race, dem, rep = seed_race(db)
    add_poll(db, race, dem, rep, "Alpha", 0.52, 0.45)
    add_poll(db, race, dem, rep, "Beta", 0.48, 0.49)
    seed_ratings(db, {"Alpha": 5, "Beta": 1})
    monkeypatch.delenv("POLL_ACCURACY_WEIGHTING", raising=False)
    on = polling_service.average_polling(db, race)
    assert on["accuracy_weighting"]["enabled"] is True and averaged(on)["Dem Candidate"] == pytest.approx(0.512)          # no setting needed: strong firms count more
    monkeypatch.setenv("POLL_ACCURACY_WEIGHTING", "0")
    assert averaged(polling_service.average_polling(db, race))["Dem Candidate"] == pytest.approx(0.50)


def test_no_house_effect_correction_is_applied_the_organizations_score_carries_the_lean(db):
    race, dem, rep = seed_race(db)
    poll = add_poll(db, race, dem, rep, "Alpha", 0.52, 0.45)
    poll.house_effect_party, poll.house_effect_pts = "DEM", 0.04                      # old data still on the row
    db.commit()
    result = polling_service.average_polling(db, race)
    assert averaged(result) == pytest.approx({"Dem Candidate": 0.52, "Rep Candidate": 0.45})   # averaged exactly as published
    assert result["adjusted_by_poll"][poll.id] == {dem.id: 0.52, rep.id: 0.45}
    assert not hasattr(polling_service, "_apply_house_effect")


# ---- margin of error --------------------------------------------------------------------------------------------------------------------------------------------------------
def test_margin_of_error_is_the_weighted_95_percent_sampling_margin_with_a_design_effect():
    import math

    # one poll: p = 0.50, n = 1000 -> 1.96 * sqrt(1.5 * 0.25 / 1000) = 0.03796
    one = polling_service.margin_of_error({1: {"a": 0.5}}, {1: 1.0}, {1: 1000}, {"a": 0.5})
    assert one["a"] == pytest.approx(1.96 * math.sqrt(1.5 * 0.25 / 1000)) == pytest.approx(0.0380, abs=0.0001)
    # two equal polls of 1000: sum(w^2/n) = 2/1000, sum(w)^2 = 4 -> variance halves
    two = polling_service.margin_of_error({1: {"a": 0.5}, 2: {"a": 0.5}}, {1: 1.0, 2: 1.0}, {1: 1000, 2: 1000}, {"a": 0.5})
    assert two["a"] == pytest.approx(one["a"] / math.sqrt(2))
    # unequal weights cost precision: weights 1 and 0.25 with n 1000 each
    uneven = polling_service.margin_of_error({1: {"a": 0.5}, 2: {"a": 0.5}}, {1: 1.0, 2: 0.25}, {1: 1000, 2: 1000}, {"a": 0.5})
    assert two["a"] < uneven["a"] < one["a"]
    # a poll with no published sample size is never guessed at; none at all -> None
    assert polling_service.margin_of_error({1: {"a": 0.5}, 2: {"a": 0.5}}, {1: 1.0, 2: 1.0}, {1: 1000, 2: None}, {"a": 0.5})["a"] == pytest.approx(one["a"])
    assert polling_service.margin_of_error({1: {"a": 0.5}}, {1: 1.0}, {1: None}, {"a": 0.5})["a"] is None
    assert polling_service.margin_of_error({1: {"a": 0.5}}, {1: 1.0}, {1: 1000}, {"a": 0.0})["a"] == 0.0     # a share of zero has no sampling spread


def test_every_aggregate_carries_a_margin_of_error_and_the_race_api_exposes_it(client, db):
    race, dem, rep = seed_race(db)
    for pollster, d, r in (("Alpha", 0.52, 0.45), ("Beta", 0.48, 0.49)):
        poll = add_poll(db, race, dem, rep, pollster, d, r)
        poll.sample_size = 800
    db.commit()
    result = polling_service.average_polling(db, race)
    assert all(0.0 < c["margin_of_error"] < 0.06 for c in result["averaged"])
    data = client.get(f"/api/state/{race.office.state_fips}/race/{race.id}/polling").json()
    assert all("margin_of_error" in c for c in data["candidates"]) and all("house_effect_party" not in p for p in data["polls"])


# ---- every poll's own margin of error, and the margin of the average including the error polls share -------------------------------------------------------------
def test_each_poll_carries_its_own_margin_of_error_from_its_sample_size():
    import math

    assert polling_service.poll_margin_of_error(1000) == pytest.approx(1.96 * math.sqrt(1.5 * 0.25 / 1000)) == pytest.approx(0.0380, abs=0.0001)
    assert polling_service.poll_margin_of_error(400) > polling_service.poll_margin_of_error(1600)           # smaller sample, wider margin
    assert polling_service.poll_margin_of_error(None) is None and polling_service.poll_margin_of_error(0) is None


def test_the_margin_of_the_average_adds_the_shared_polling_error_to_the_sampling_margin():
    import math

    both = polling_service.with_systematic({"a": 0.02, "b": None}, 6.6)
    shared = 1.96 * 0.066 / 2                                                                           # half the margin-point miss per share: 0.0323
    assert both["a"]["margin_systematic"] == pytest.approx(shared) and both["a"]["margin_sampling"] == 0.02
    assert both["a"]["margin_of_error"] == pytest.approx(math.sqrt(0.02 ** 2 + shared ** 2))               # independent sources: variances add
    assert both["b"]["margin_of_error"] == pytest.approx(shared)                                          # no sample size anywhere: still the shared part
    none = polling_service.with_systematic({"a": 0.02}, None)
    assert none["a"] == {"margin_of_error": 0.02, "margin_sampling": 0.02, "margin_systematic": None}     # no history yet: sampling alone, nothing invented
    assert polling_service.with_systematic({"a": None}, None)["a"]["margin_of_error"] is None


def test_the_historical_miss_of_poll_averages_is_computed_per_contest_and_firm_averaged():
    from datetime import date as d

    from app.services.pollster_grading_service import Comparison, systematic_miss_pp

    def c(firm, contest, error, horizon="0-7"):
        return Comparison(firm, f"{firm}-{contest}", contest, "2020", "USA:Sen-G", horizon, error, d(2020, 11, 20), "raw_margin", 1)

    rows = []
    for contest, errors in (("c1", (4.0, 6.0, 8.0)), ("c2", (-2.0, -4.0, -6.0))):      # firm means 4,6,8 -> 6.0 ; -2,-4,-6 -> -4.0
        rows += [c(f"F{i}", contest, e) for i, e in enumerate(errors)]
    rows += [c("F0", "c3", 50.0), c("F1", "c3", 50.0)]                                  # only two polls: too few to count
    rows += [c("F0", "c1", 99.0, horizon="91-180")]                                    # too early to be what a current average is compared with
    rms, n = systematic_miss_pp(rows, d(2026, 10, 1))
    assert n == 2 and rms == pytest.approx(((6.0 ** 2 + 4.0 ** 2) / 2) ** 0.5)
    assert systematic_miss_pp([], d(2026, 10, 1)) == (None, 0)


def test_the_race_and_generic_ballot_apis_expose_the_total_and_its_two_parts(client, db):
    race, dem, rep = seed_race(db)
    for pollster, d_, r_ in (("Alpha", 0.52, 0.45), ("Beta", 0.48, 0.49)):
        add_poll(db, race, dem, rep, pollster, d_, r_).sample_size = 800
    db.add(ph.RatingVersion(cutoff=date(2026, 10, 1), method_version="test", data_note="t", pollsters=0, active=True, systematic_miss_pp=6.6, systematic_contests=341))
    db.commit()
    pollster_ratings.clear_cache()
    data = client.get(f"/api/state/{race.office.state_fips}/race/{race.id}/polling").json()
    first = data["candidates"][0]
    assert first["margin_sampling"] is not None and first["margin_systematic"] == pytest.approx(1.96 * 0.066 / 2)
    assert first["margin_of_error"] == pytest.approx((first["margin_sampling"] ** 2 + first["margin_systematic"] ** 2) ** 0.5) and first["margin_of_error"] > first["margin_sampling"]
    assert all(p["margin_of_error"] is not None for p in data["polls"])
