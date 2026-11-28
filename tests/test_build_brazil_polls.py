from app.services.brazil_polling_client import BrazilPoll
from ingestion import build_brazil_polls


def _poll(opponent):
    return BrazilPoll(
        pollster="X", field_date=None, field_date_raw="3 Oct", sample_size=1000,
        candidate_pct={"Lula": 45.0, opponent: 44.0}, blank_null_undecided_pct=None, margin_of_error="2 pp", source_url=f"https://x/{opponent}",
    )


def test_round_two_keeps_only_the_lula_vs_flavio_bolsonaro_matchup(monkeypatch):
    second = [_poll("Bolsonaro"), _poll("Caiado"), _poll("Zema"), _poll("Bolsonaro")]
    monkeypatch.setattr(build_brazil_polls.client, "fetch_and_parse", lambda: ([], second))
    data = build_brazil_polls.build()
    assert list(data["secondRound"]) == ["Bolsonaro"]
    assert len(data["secondRound"]["Bolsonaro"]["polls"]) == 2


def test_year_less_field_dates_take_their_range_end_in_2026():
    from datetime import date

    from app.services.brazil_polling_client import parse_field_date

    assert parse_field_date("3 Oct") == date(2026, 10, 3)
    assert parse_field_date("2–3 Oct") == date(2026, 10, 3)
    assert parse_field_date("30 Sep–3 Oct") == date(2026, 10, 3)
    assert parse_field_date("1 Mar 2025") == date(2025, 3, 1)
    assert parse_field_date("not a date") is None


def test_brazil_polymarket_only_lists_open_finalist_markets(monkeypatch):
    from app.services import polymarket_service

    def market(title, yes, closed):
        return {"groupItemTitle": title, "closed": closed, "outcomes": '["Yes","No"]', "outcomePrices": f'["{yes}","{1 - yes}"]', "volumeNum": 10}

    event = {"markets": [market("Luiz Inácio Lula da Silva", 0.145, False), market("Flávio Bolsonaro", 0.8595, False),
                         market("Jair Bolsonaro", 0.0, True), market("Ronaldo Caiado", 0.0, True)]}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return event

    monkeypatch.setattr(polymarket_service.httpx, "get", lambda *a, **k: FakeResp())
    odds = polymarket_service.fetch_brazil_odds()
    assert [o["candidate_name"] for o in odds["odds"]] == ["Flávio Bolsonaro", "Luiz Inácio Lula da Silva"]
    assert odds["odds"][0]["photo_url"].endswith("flavio.jpg") and odds["odds"][1]["photo_url"].endswith("lula.jpg")
