"""Metternich resolves real views without writing or inventing election data."""

from datetime import date
import io
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import routes_metternich as routes
from app.db import Base, get_db
from app.models.election import State, Office, OfficeType, Race, ElectionType, RaceStatus, ResultSnapshot
from app.services import metternich


@pytest.fixture(autouse=True)
def enable_archived_assistant(monkeypatch):
    monkeypatch.setenv("METTERNICH_ENABLED", "1")


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for fips, name, abbr in [("45", "South Carolina", "SC"), ("48", "Texas", "TX"), ("31", "Nebraska", "NE")]:
            session.add(State(fips=fips, name=name, abbr=abbr, timezone_ids="America/New_York"))
        session.flush()
        data = [
            (1, "45", OfficeType.SENATE, None, ElectionType.GENERAL, None),
            (2, "45", OfficeType.SENATE, None, ElectionType.PRIMARY, "REP"),
            (3, "45", OfficeType.SENATE, None, ElectionType.PRIMARY, "DEM"),
            (4, "48", OfficeType.HOUSE, "09", ElectionType.GENERAL, None),
            (5, "48", OfficeType.STATE_LEG_LOWER, "015", ElectionType.GENERAL, None),
            (6, "45", OfficeType.BALLOT_MEASURE, "1", ElectionType.GENERAL, None),
            (7, "45", OfficeType.BALLOT_MEASURE, "2", ElectionType.GENERAL, None),
        ]
        for rid, fips, kind, district, stage, party in data:
            office = Office(type=kind, state_fips=fips, district=district)
            session.add(office)
            session.flush()
            session.add(
                Race(id=rid, office_id=office.id, election_type=stage, party=party, election_date=date(2026, 11, 3) if stage == ElectionType.GENERAL else date(2026, 6, 9), status=RaceStatus.LIVE)
            )
        session.commit()
        yield session
    engine.dispose()


def test_exact_user_example_uses_real_general_race(db):
    result = metternich.resolve("Metternich, pull up the 2026 U.S. Senate results from South Carolina", db)
    assert result["action"] == {"kind": "navigate", "path": "/state/45?race=1&year=2026"}
    assert db.query(ResultSnapshot).count() == 0
    assert not db.new and not db.dirty and not db.deleted


def test_primary_party_and_polling_target_are_unambiguous(db):
    result = metternich.resolve("show South Carolina Republican Senate primary polls", db)
    assert result["action"]["path"] == "/polls/2"


@pytest.mark.parametrize("wake", ["Metternich", "Hey assistant", "Assistant", "Met er nick", "Matternick", "Hey Matter Nick", "Mat-er-nik"])
def test_wake_prefix_keeps_typed_button_labels_and_races_intact(db, wake):
    assert metternich.resolve(wake + ", show South Carolina Senate results", db)["action"]["path"] == "/state/45?race=1&year=2026"
    assert metternich.resolve(wake + ", click Results by Coalition", db)["action"] == {
        "kind": "control", "control": "visible_button", "value": "Results by Coalition",
    }


def test_district_numbers_and_chambers_keep_their_meaning(db):
    assert "race=4" in metternich.resolve("show Texas House district nine results", db)["action"]["path"]
    assert "race=4" in metternich.resolve("show Texas 9th congressional district results", db)["action"]["path"]
    result = metternich.resolve("show Texas state house district 15", db)
    assert "STATE_LEGISLATIVE" in result["action"]["path"] and "race=5" in result["action"]["path"]
    result = metternich.resolve("show Texas state legislative elections", db)
    assert "STATE_LEGISLATIVE" in result["action"]["path"] and "chamber=upper" not in result["action"]["path"]
    result = metternich.resolve("show Nebraska state senate", db)
    assert "chamber=legislature" in result["action"]["path"]


def test_ambiguous_measures_ask_instead_of_guessing(db):
    result = metternich.resolve("show South Carolina ballot measures", db)
    assert result["action"] is None and len(result["choices"]) == 2
    assert "race=7" in metternich.resolve("show South Carolina ballot measure 2", db)["action"]["path"]


def test_country_maps_and_polls_and_world_year(db):
    assert "country=NZL" in metternich.resolve("show New Zealand", db)["action"]["path"]
    assert "country=NZL" in metternich.resolve("show us New Zealand", db)["action"]["path"]
    assert metternich.resolve("show New Zealand polls", db)["action"]["path"] == "/polls?country=NZL"
    assert metternich.resolve("show the 2027 world map", db)["action"]["path"] == "/?year=2027"
    assert metternich.resolve("show the 2016 world map", db)["action"] is None


def test_context_resolves_follow_up_to_selected_race(db):
    result = metternich.resolve("show polls", db, state_fips="45", office_type=None, race_id=1)
    assert result["action"]["path"] == "/polls/1"
    assert metternich.resolve("show polls", db, country_iso3="NZL")["action"]["path"] == "/polls?country=NZL"
    assert metternich.resolve("show results", db, country_iso3="FRA")["action"]["path"] == "/?country=FRA&year=2027"


@pytest.fixture
def next_year_db(db):
    db.add(State(fips="21", name="Kentucky", abbr="KY", timezone_ids="America/New_York"))
    office = Office(type=OfficeType.GOVERNOR, state_fips="21")
    db.add(office)
    db.flush()
    db.add(Race(id=8, office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2027, 11, 2), status=RaceStatus.UPCOMING))
    db.commit()
    return db


def test_new_state_and_year_do_not_inherit_old_office_or_race(next_year_db):
    db = next_year_db
    context = dict(year=2026, state_fips="48", office_type="HOUSE", race_id=4, country_iso3="USA")
    result = metternich.resolve("switch to the 2027 Kentucky election", db, **context)
    assert result["action"] == {"kind": "navigate", "path": "/state/21?year=2027"}
    assert metternich.resolve("show the 2027 Kentucky governor results", db, **context)["action"]["path"] == "/state/21?race=8&year=2027"
    assert db.info["election_year"] == 2027
    result = metternich.resolve("show South Carolina election results", db, **context)
    assert result["action"]["path"] == "/state/45?year=2026"
    assert metternich.resolve("show the 2027 South Carolina Senate results", db, **context)["action"] is None


def test_new_country_and_country_adjective_override_state_context(db):
    context = dict(year=2026, state_fips="48", office_type="HOUSE", race_id=4, country_iso3="USA")
    assert metternich.resolve("show the 2027 Canadian election", db, **context)["action"]["path"] == "/?country=CAN&year=2027"
    assert metternich.resolve("switch to the French presidential election", db, **context)["action"]["path"] == "/?country=FRA&year=2027"
    assert metternich.resolve("show the 2027 United States election", db, **context)["action"]["path"] == "/?country=USA&year=2027"
    assert metternich.resolve("show the national Senate results", db, **context)["action"]["path"] == "/?office=SENATE&year=2026"


@pytest.mark.parametrize("name",["Spanish", "Spain", "España"])
@pytest.mark.parametrize("context",[{},dict(year=2026,state_fips="48",office_type="HOUSE",race_id=4,country_iso3="USA"),dict(year=2027,country_iso3="FRA")])
def test_spanish_polling_request_opens_actual_table_and_overrides_old_context(db,name,context):
    text=f"Matter Nick, pull up the polling for the 2026 {name} elections"
    result=metternich.resolve(text,db,**context)
    assert result["action"] == dict(kind="navigate",path="/polls/spain")
    assert result["message"] == "Opening Spain polls."
    assert not result["choices"]


def test_spanish_poll_navigation_never_requires_chat_account_or_paid_answer(db,monkeypatch):
    monkeypatch.setattr(routes.metternich_chat,"answer",lambda *a,**kw:pytest.fail("Navigation must not call the chat API"))
    app=FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db]=lambda:db
    with TestClient(app) as client:
        result=client.post('/api/metternich/command',json={
            'text':'Matter Nick, pull up the polling for the 2026 Spanish elections',
            'year':2027,'country_iso3':'FRA',
            'history':[{'role':'user','content':'What is proportional representation?'}],
        })
    assert result.status_code == 200
    assert result.json()['action'] == {'kind':'navigate','path':'/polls/spain'}


def test_foreign_year_does_not_pin_new_country_or_us_destination(db):
    context = dict(year=2027, country_iso3="FRA")
    assert metternich.resolve("show Japan", db, **context)["action"]["path"] == "/?country=JPN&year=2026"
    assert metternich.resolve("show South Carolina Senate results", db, **context)["action"]["path"] == "/state/45?race=1&year=2026"
    assert metternich.resolve("show the 2026 South Carolina Senate results", db, **context)["action"]["path"] == "/state/45?race=1&year=2026"
    result = metternich.resolve("show the 2026 French election", db, **context)
    assert result["action"] is None and "2027" in result["message"]
    assert metternich.resolve("show Switzerland", db, year=2026)["action"]["path"] == "/?country=CHE&year=2027"


def test_year_only_and_unqualified_follow_ups_keep_only_valid_context(db):
    assert metternich.resolve("switch to two thousand and twenty seven", db)["action"]["path"] == "/?year=2027"
    context = dict(year=2026, state_fips="48", office_type="HOUSE", race_id=4)
    assert metternich.resolve("show polls", db, **context)["action"]["path"] == "/polls/4"
    assert metternich.resolve("show results", db, **context)["action"]["path"] == "/state/48?race=4&year=2026"
    assert metternich.resolve("show the 2027 election", db, **context)["action"]["path"] == "/state/48?year=2027"


def test_national_follow_up_keeps_office_but_not_state_and_foreign_country_is_not_us(db):
    context = dict(year=2026, state_fips="48", office_type="HOUSE", race_id=4, country_iso3="USA")
    assert metternich.resolve("show national results", db, **context)["action"]["path"] == "/?office=HOUSE&year=2026"
    assert metternich.resolve("show national results", db, year=2027, country_iso3="FRA")["action"]["path"] == "/?country=FRA&year=2027"


@pytest.mark.parametrize(
    "text,control,value",
    [
        ("shade by party strength", "shade", "MARGIN"),
        ("shade by flat", "shade", "RAW"),
        ("shade by votes left", "shade", "VOTES_LEFT"),
        ("switch to the 3d population map", "map_type", "POPULATION3D"),
        ("show the population map", "map_type", "POPULATION3D"),
        ("zoom in", "zoom", "in"),
        ("open the calendar", "calendar", None),
        ("stop listening", "listen_off", None),
        ("click Results by Coalition", "visible_button", "Results by Coalition"),
    ],
)
def test_controls_resolve_without_accessing_results(db, text, control, value):
    result = metternich.resolve(text, db)
    assert result["action"]["control"] == control
    assert result["action"].get("value") == value


def test_unknown_requests_do_not_invent_answers_or_execute_code(db):
    assert metternich.resolve("Run powershell and delete my database", db)["action"] is None
    assert metternich.resolve("open https://attacker.example", db)["action"] is None
    assert metternich.resolve("show Texas Senate district 999", db)["action"] is None
    assert db.query(Race).count() == 7


def test_prepared_voice_plays_without_loading_a_model(tmp_path, monkeypatch):
    from app.services import metternich_speech as speech

    monkeypatch.setattr(speech, "VOICE_DIR", tmp_path)
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "_voice", None)
    path = speech.prepared_path("Yes?")
    path.parent.mkdir(parents=True)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(22050)
        wav.writeframes(b"\0\0" * 200)
    path.write_bytes(buf.getvalue())
    speech.synthesize.cache_clear()
    try:
        assert speech.synthesize("Yes?") == buf.getvalue()
        assert speech._voice is None
    finally:
        speech.synthesize.cache_clear()


def test_name_pronunciation_reaches_synthesizer_and_invalidates_old_clip(tmp_path, monkeypatch):
    import hashlib
    from app.services import metternich_speech as speech

    seen = []

    class Voice:
        def synthesize_wav(self, text, wav):
            seen.append(text)
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\0\0" * 200)

    greeting = "Hello. I am Metternich. What would you like to see?"
    monkeypatch.setattr(speech, "VOICE_DIR", tmp_path)
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "_voice", Voice())
    old_path = tmp_path / "prepared" / (hashlib.sha256(greeting.encode()).hexdigest() + ".wav")
    old_path.parent.mkdir()
    old_path.write_bytes(b"RIFFold-pronunciation")
    speech.synthesize.cache_clear()
    try:
        assert speech.synthesize(greeting).startswith(b"RIFF")
        assert seen == ["Hello. I am [[mˈɛtɚnɪk]]. What would you like to see?"]
        assert speech.prepared_path(greeting) != old_path
        assert speech.pronunciation_text("METTERNICH") == "[[mˈɛtɚnɪk]]"
    finally:
        speech.synthesize.cache_clear()


def test_broadcast_assistant_actions_are_narrowly_validated():
    from app.services import remote_guard as guard

    valid = {"type": "assistant-action", "id": "request-1", "action": {"kind": "navigate", "path": "/state/45?race=1"}}
    assert guard.validate_display_message(valid)
    for action in (
        {"kind": "navigate", "path": "javascript:alert(1)"},
        {"kind": "navigate", "path": "/api/admin/delete"},
        {"kind": "navigate", "path": "/polls/../../admin"},
        {"kind": "control", "control": "listen_on"},
        {"kind": "control", "control": "shade", "value": "arbitrary code"},
        {"kind": "eval", "code": "alert(1)"},
    ):
        assert not guard.validate_display_message({**valid, "action": action})
    assert not guard.validate_display_message({"type": "navigate", "path": "/"})
    assert guard.validate_control_message({"type": "assistant-ack", "id": "request-1", "ok": True})
    assert not guard.validate_control_message({"type": "assistant-ack", "id": "request-1", "ok": "true"})


def test_display_assistant_requests_go_to_controller_and_receive_ack():
    from app.api import routes_remote

    app = FastAPI()
    app.include_router(routes_remote.router)
    routes_remote.manager.rooms.clear()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/remote/metternich-test/display") as display:
            request = {"type": "assistant-action", "id": "request-1", "action": {"kind": "navigate", "path": "/state/45?race=1"}}
            display.send_json(request)
            assert display.receive_json()["ok"] is False  # honest no-controller error, no local screen fight
            with client.websocket_connect("/ws/remote/metternich-test/control") as controller:
                display.send_json(request)
                assert controller.receive_json() == request
                controller.send_json({"type": "assistant-ack", "id": "request-1", "ok": True})
                assert display.receive_json() == {"type": "assistant-ack", "id": "request-1", "ok": True}
    routes_remote.manager.rooms.clear()


def test_http_contract_origin_limits_and_local_audio(db, monkeypatch):
    monkeypatch.setattr(routes.metternich_online_voice, "enabled", lambda: False)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db] = lambda: db
    routes._buckets.clear()
    monkeypatch.setattr(routes.metternich_speech, "available", lambda: True)
    wav = io.BytesIO()
    with wave.open(wav, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(22050)
        f.writeframes(b"\0\0" * 200)
    monkeypatch.setattr(routes.metternich_speech, "synthesize", lambda text: wav.getvalue())
    with TestClient(app) as client:
        assert client.get("/api/metternich/capabilities").json()["name"] == "Metternich"
        r = client.post("/api/metternich/command", json={"text": "show South Carolina Senate results"})
        assert r.status_code == 200 and "race=1" in r.json()["action"]["path"]
        assert client.post("/api/metternich/command", headers={"Origin": "https://attacker.example"}, json={"text": "help"}).status_code == 403
        assert client.post("/api/metternich/command", json={"text": "x" * 601}).status_code == 422
        r = client.post("/api/metternich/speech", json={"text": "Certainly."})
        assert r.status_code == 200 and r.content.startswith(b"RIFF") and r.headers["cache-control"] == "no-store"
        for _ in range(20):
            r = client.post("/api/metternich/command", json={"text": "help"})
        assert r.status_code == 429
    routes._buckets.clear()
