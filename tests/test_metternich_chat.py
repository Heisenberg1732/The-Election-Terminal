"""Question answering, sourced context, account isolation and spend bounds; no paid calls."""

from datetime import datetime, timezone, timedelta
import json
import os
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from tests.test_metternich import db as db
from app.api import routes_metternich as routes
from app.db import get_db
from app.models.election import Candidate, HistoricalCountyResult, HistoricalOfficeType, ResultSnapshot
from app.services import metternich_account as account, metternich_chat as chat, metternich_speech as speech


@pytest.fixture(autouse=True)
def enable_archived_assistant(monkeypatch):
    monkeypatch.setenv("METTERNICH_ENABLED", "1")


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Who won the 2024 Texas presidential election?", True),
        ("Explain proportional representation", True),
        ("Why is the sky blue?", True),
        ("What were the previous results in Japan?", True),
        ("Show the previous results in Texas", True),
        ("Show the twenty twenty four Texas results", True),
        ("Show the 2024 world map", False),
        ("Show the South Carolina Senate results", False),
        ("Can you please show the 2027 Kentucky election", False),
        ("shade by party strength", False),
        ("what can you do", False),
        ("are you there", False),
    ],
)
def test_questions_are_separate_from_local_navigation(text, expected):
    assert chat.is_question(text, [{"role": "user", "content": "Earlier question"}]) is expected


def test_evidence_uses_latest_totals_and_requested_state_instead_of_previous(db):
    db.add_all([Candidate(id=1, race_id=4, name="Test A", party="DEM"), Candidate(id=2, race_id=4, name="Test B", party="REP")])
    start = datetime(2026, 11, 4, tzinfo=timezone.utc)
    for cid, votes, delta in [(1, 10, 0), (1, 25, 10), (2, 30, 10)]:
        db.add(ResultSnapshot(race_id=4, candidate_id=cid, votes=votes, pct_reporting=80, timestamp=start + timedelta(seconds=delta), is_final=False))
    db.commit()
    facts, sources = chat.evidence(db, "Who is leading Texas House district 9 in 2026?", state_fips="45", race_id=1)
    assert [r["id"] for r in facts["races"]] == [4]
    assert sorted(r["votes"] for r in facts["races"][0]["results"]) == [25, 30]
    assert sources[0]["url"].startswith("/state/48?race=4")
    assert not db.new and not db.dirty


def test_historical_inputs_disclose_that_statewide_coverage_is_unverified(db):
    db.add(
        HistoricalCountyResult(
            state_fips="48",
            source_county_fips="48001",
            office_type=HistoricalOfficeType.PRESIDENT,
            year=2024,
            race_label="",
            rep_votes=100,
            dem_votes=90,
            other_votes=5,
            source_url="https://example.org/official-results",
        )
    )
    db.commit()
    facts, sources = chat.evidence(db, "Who won the 2024 presidential election in Texas?")
    assert facts["races"] == []
    row = facts["historical_county_inputs"][0]
    assert row["republican_votes"] == 100 and row["records"] == 1
    assert "not established" in row["coverage"]
    assert sources[0]["url"] == "https://example.org/official-results"


def test_country_adjectives_and_national_questions_do_not_reuse_previous_state(db):
    facts, sources = chat.evidence(db, "Who won the Canadian election in 2025?", state_fips="48", race_id=4)
    assert facts["view"]["country"] == "CAN" and sources == []
    facts, sources = chat.evidence(db, "Who won the 2024 U.S. presidential election?", state_fips="48", race_id=4)
    assert facts["view"]["state"] is None and not facts["races"]
    facts, _ = chat.evidence(db, "Who won the twenty twenty four presidential election in Texas?")
    assert facts["view"]["year"] == 2024


@pytest.fixture
def configured(monkeypatch, tmp_path):
    monkeypatch.setattr(account, "credentials", lambda: ("sk-ant-fixture-secret", account.MODEL))
    monkeypatch.setattr(chat, "USAGE_FILE", tmp_path / "usage.json")


def test_answer_passes_bounded_facts_and_history_and_returns_safe_citations(db, configured, monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs)
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": "Here is a sourced answer.",
                        "citations": [{"url": "https://example.org/results", "title": "Official source"}, {"url": "javascript:alert(1)", "title": "Bad"}],
                    }
                ],
                "stop_reason": "end_turn",
            },
        )

    monkeypatch.setattr(chat.httpx, "post", post)
    result = chat.answer("What is proportional representation?", db, history=[{"role": "user", "content": "A previous question"}])
    payload = calls[0]["json"]
    assert payload["max_tokens"] == 600 and payload["tools"][0]["max_uses"] == 2
    assert calls[0]["headers"]["x-api-key"] == "sk-ant-fixture-secret"
    assert "sk-ant-fixture-secret" not in json.dumps(payload)
    assert result["action"] is None and result["kind"] == "answer"
    assert result["sources"] == [{"url": "https://example.org/results", "title": "Official source"}]


def test_missing_key_and_daily_limit_make_no_api_call(db, configured, monkeypatch):
    monkeypatch.setattr(chat.httpx, "post", lambda *a, **k: pytest.fail("Must not make a paid call"))
    monkeypatch.setattr(account, "credentials", lambda: (None, account.MODEL))
    assert chat.answer("Who won?", db)["needs_account"] is True
    monkeypatch.setattr(account, "credentials", lambda: ("sk-ant-fixture-secret", account.MODEL))
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    chat.USAGE_FILE.write_text(json.dumps(dict(date=today, count=100)))
    assert "limit" in chat.answer("Who won?", db)["message"]


@pytest.mark.parametrize("code", [401, 403, 429, 500])
def test_api_failure_does_not_reflect_credentials(db, configured, monkeypatch, code):
    monkeypatch.setattr(chat.httpx, "post", lambda *a, **k: httpx.Response(code, json={"error": {"message": "sk-ant-fixture-secret"}}))
    result = chat.answer("What is a runoff?", db)
    assert result["kind"] == "answer" and result["action"] is None
    assert "sk-ant-fixture-secret" not in json.dumps(result)


def test_unsourced_historical_winner_claim_is_withheld(db, configured, monkeypatch):
    monkeypatch.setattr(chat.httpx, "post", lambda *a, **k: httpx.Response(200, json={"content": [{"type": "text", "text": "An invented candidate won with 12345 votes."}], "stop_reason": "end_turn"}))
    result = chat.answer("Who won the 2024 Texas presidential election?", db)
    assert "couldn't verify" in result["message"]
    assert "12345" not in result["message"] and "invented candidate" not in result["message"]


def test_account_configuration_is_localhost_only_and_never_returns_key(db, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db] = lambda: db
    routes._buckets.clear()
    monkeypatch.setattr(account, "status", lambda: dict(configured=True, provider="Anthropic", model=account.MODEL, key_source="local"))
    monkeypatch.setattr(account, "save", lambda key: account.status())
    with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 1234)) as client:
        assert client.get("/api/metternich/account").json()["can_configure"] is True
        r = client.post("/api/metternich/account", json={"api_key": "sk-ant-fixture-secret"})
        assert r.status_code == 200 and "fixture-secret" not in r.text
        assert client.post("/api/metternich/account", headers={"Origin": "https://evil.example"}, json={"api_key": "sk-ant-fixture-secret"}).status_code == 403
    with TestClient(app, base_url="http://192.168.1.10:8000", client=("192.168.1.20", 1234)) as client:
        assert client.get("/api/metternich/account").json()["can_configure"] is False
        assert client.post("/api/metternich/account", json={"api_key": "sk-ant-fixture-secret"}).status_code == 403
    with TestClient(app, base_url="http://evil.example:8000", client=("127.0.0.1", 1234)) as client:
        assert client.post("/api/metternich/account", json={"api_key": "sk-ant-fixture-secret"}).status_code == 403


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_key_is_encrypted_at_rest_and_model_validation_is_not_inference(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(account, "FOLDER", tmp_path)
    monkeypatch.setattr(account, "ACCOUNT_FILE", tmp_path / "account.json")
    urls = []

    def get(url, **kwargs):
        urls.append(url)
        return httpx.Response(200, json={"data": [{"id": account.MODEL}]})

    monkeypatch.setattr(account.httpx, "get", get)
    key = "sk-ant-test-only-12345678901234567890"
    assert account.save(key)["configured"]
    assert key not in account.ACCOUNT_FILE.read_text()
    assert account.credentials() == (key, account.MODEL)
    assert urls == [account.API + "/models"]
    assert account.forget()["configured"] is False


def test_natural_speech_worker_is_bounded_and_released(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "VOICE_DIR", tmp_path)
    monkeypatch.setattr(speech, "engine", lambda: "kokoro-bm-george-v1")
    monkeypatch.setattr(speech, "available", lambda: True)
    calls = []

    def run(args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(returncode=0, stdout=b"RIFFfixture", stderr=b"")

    monkeypatch.setattr(speech.subprocess, "run", run)
    speech.synthesize.cache_clear()
    try:
        assert speech.synthesize("A natural answer.") == b"RIFFfixture"
        assert calls[0]["timeout"] == 60
        assert json.loads(calls[0]["input"])["text"] == "A natural answer."
        assert speech.synthesize("A natural answer.") == b"RIFFfixture" and len(calls) == 1
    finally:
        speech.synthesize.cache_clear()


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_concurrent_credential_encryption_uses_stable_native_types():
    from concurrent.futures import ThreadPoolExecutor

    def round_trip(i):
        data = f"fixture-{i}".encode()
        return account.protect(account.protect(data), decrypt=True) == data

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert all(executor.map(round_trip, range(20)))
