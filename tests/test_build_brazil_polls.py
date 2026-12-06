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


def test_brazil_kalshi_lists_only_the_finalists_with_the_map_pictures(monkeypatch):
    from app.services import kalshi_service

    def market(title, yes, result=""):
        return {"ticker": "K-" + title[:3], "yes_sub_title": title, "status": "finalized", "result": result, "volume_fp": "10", "last_price_dollars": str(yes)}

    markets = [market("Luiz Inácio Lula da Silva", 0.996, "yes"), market("Flávio Bolsonaro", 0.004, "no"), market("Jair Bolsonaro", 0.001, "no"), market("Ronaldo Caiado", 0.0, "no")]
    monkeypatch.setattr(kalshi_service, "_get", lambda *a, **k: {"event": {"event_ticker": "KXBRPRES-26", "series_ticker": "KXBRPRES"}, "markets": markets})
    odds = kalshi_service.fetch_brazil_odds()
    assert [o["candidate_name"] for o in odds["odds"]] == ["Luiz Inácio Lula da Silva", "Flávio Bolsonaro"]
    assert odds["odds"][0]["photo_url"].endswith("lula_cut.png") and odds["odds"][1]["photo_url"].endswith("flavio_cut.png")
