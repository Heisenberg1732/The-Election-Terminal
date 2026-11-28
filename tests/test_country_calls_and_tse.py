"""Brazil/Israel live-results plan: TSE parser, fetch policy, hard-bound calling arithmetic, news classification and the updater's schedule. Fixture-only; no network."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import country_calls as cc
from app.services.brazil_results_updater import BLOCK_INTERVAL, COUNTING_INTERVAL, next_interval
from app.services.news_evidence import CALL, classify_text
from app.services.tse_fetch import TseFetcher
from app.services.tse_results import TseExpectation, TseIdentityError, parse_unified, result_url

FIX = Path(__file__).parent / "fixtures" / "tse"


def _read(name):
    return (FIX / name).read_bytes()


# ---- parser ---------------------------------------------------------------------------------------------------------------------------------------------------------
def test_round1_fixture_parses_final():
    result = parse_unified(_read("br_round1_final.json"), TseExpectation(election_code=6257, round=1))
    assert result.stage == "final" and result.candidates


def test_wrong_round_or_election_is_rejected():
    with pytest.raises(TseIdentityError):
        parse_unified(_read("br_round1_final.json"), TseExpectation(election_code=6258, round=2))


def test_result_url_shape():
    assert result_url(2026, 6258, "br").endswith("/ele2026/6258/dados/br/br-c0001-e006258-u.json")


# ---- fetch policy ---------------------------------------------------------------------------------------------------------------------------------------------------
class _Resp:
    def __init__(self, code, body=b"{}", headers=None):
        self.status_code, self.content, self.headers = code, body, headers or {}


class _Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, **kw):
        self.calls.append((url, kw["headers"]))
        return self.responses.pop(0)


def _fetcher(*responses):
    clock = [0.0]
    session = _Session(*responses)
    return TseFetcher(session, clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s)), session, clock


URL = result_url(2026, 6258, "br")


def test_fetch_rejects_foreign_host():
    f, session, _ = _fetcher()
    assert f.fetch("https://example.com/x.json").status == "skipped" and not session.calls


def test_conditional_request_gets_304():
    f, session, _ = _fetcher(_Resp(200, b"abc", {"ETag": "e1"}), _Resp(304))
    assert f.fetch(URL).status == "ok"
    out = f.fetch(URL)
    assert out.status == "not_modified" and out.body == b"abc" and session.calls[1][1]["If-None-Match"] == "e1"


def test_404_is_not_retried_immediately():
    f, session, _ = _fetcher(_Resp(404))
    assert f.fetch(URL).status == "not_found"
    assert f.fetch(URL).status == "skipped" and len(session.calls) == 1


def test_block_backs_off_all_requests():
    f, session, clock = _fetcher(_Resp(429))
    assert f.fetch(URL).status == "blocked"
    assert f.fetch(URL + "?x").status == "skipped" or f.fetch(URL).status == "blocked"
    assert len(session.calls) == 1 and f.is_blocked()


# ---- arithmetic -----------------------------------------------------------------------------------------------------------------------------------------------------
def test_strict_lead_needed_to_clinch():
    assert cc.hard_bound_clinched(100_001, 100_000) is True
    assert cc.hard_bound_clinched(100_000, 100_000) is False
    assert cc.hard_bound_clinched(500, None) is False


def test_comeback_share():
    assert cc.comeback_share(10_000, 50_000) == pytest.approx(0.6)
    assert cc.comeback_share(10_000, 0) is None


def test_majority_and_advancement_and_largest_list():
    assert cc.majority_guaranteed(60, 100, 10) is True        # 120 > 110
    assert cc.majority_guaranteed(55, 100, 10) is False       # 110 == 110
    assert cc.advancement_guaranteed([500, 400, 100, 90], 2, 50) == [0, 1]
    assert cc.advancement_guaranteed([500, 400, 380], 2, 50) == [0]
    assert cc.advancement_guaranteed([500, 400, 100], 2, None) == []
    assert cc.largest_list_clinched({"a": 300, "b": 100}, 50) == "a"
    assert cc.largest_list_clinched({"a": 300, "b": 260}, 50) is None


def test_remaining_votes_bounds():
    r = cc.remaining_from_brazil_inventory(1_000, 9_000, 7_200)
    assert r.hard_upper_bound == 1_000 and r.low < r.estimate < r.high
    assert cc.remaining_from_israel_electorate(None, 10).hard_upper_bound is None
    assert cc.remaining_from_israel_electorate(100, 60).hard_upper_bound == 40


# ---- news classification ---------------------------------------------------------------------------------------------------------------------------------------------
def test_news_classification_is_conservative():
    assert classify_text("Lula é eleito presidente do Brasil em 2026.", "pt") == CALL
    assert classify_text("TSE ainda nao pode declarar Lula eleito.", "pt") != CALL
    assert classify_text("Pesquisa de boca de urna indica que Lula foi eleito.", "pt") != CALL


# ---- updater schedule -----------------------------------------------------------------------------------------------------------------------------------------------
def test_next_interval_follows_stage_and_block():
    now = datetime(2026, 10, 25, 21, 0, tzinfo=timezone.utc)
    assert next_interval({2: "counting"}, {}, False, now) == COUNTING_INTERVAL
    assert next_interval({2: "counting"}, {}, True, now) == BLOCK_INTERVAL
    assert next_interval({2: "not_started"}, {}, False, now) < timedelta(minutes=2)
    assert next_interval({2: "final"}, {}, False, now + timedelta(days=30)) == timedelta(hours=6)
    assert next_interval({2: None}, {"x": "boom"}, False, now, failures=2) == timedelta(minutes=1)
