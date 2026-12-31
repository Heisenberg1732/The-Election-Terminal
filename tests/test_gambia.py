"""The Gambia's 2026 presidential election: the live count's checks and the rules that call it. No network: the feed is built here in The Standard's shape."""
import json
from datetime import timedelta

import pytest

from app.services import gambia_alkamba_client as alkamba
from app.services import gambia_relay as relay
from app.services import gambia_standard_client as standard
from app.services import kalshi_service as kalshi
from app.services.gambia_presidential_updater import next_wait
from ingestion import build_gambia_presidential_results as build
from ingestion.build_gambia_baseline_2021 import AREA_OF

CANDIDATES = {c["id"] for c in build.roster.CANDIDATES}
REGISTERED = 20_000
AFTER = build.POLLS_CLOSE + timedelta(hours=6)


def payload(reported=(), status="provisional", leader=("adama-barrow", 7_000), second=("ousainu-darboe", 3_000), election="gm-presidential-2026", note=None):
    rows = []
    for key in sorted(AREA_OF):
        counted = key in reported
        votes = {leader[0]: leader[1], second[0]: second[1]} if counted else None
        rows.append({"id": key, "registered": REGISTERED, "polling_centres": 20, "status": status if counted else "awaiting", "updated_at": "2026-12-05T22:00:00Z" if counted else None,
                     "votes": votes, "total": sum(votes.values()) if votes else None, "note": note if counted else None})
    return {"election": {"id": election}, "generated_at": "2026-12-05T22:00:00Z", "last_result_at": "2026-12-05T22:00:00Z" if reported else None, "constituencies": rows}


def parsed(data):
    return standard.parse(data, candidate_ids=CANDIDATES, constituency_ids=set(AREA_OF))


def baseline():
    return build.load_json(build.BASELINE_PATH)


def built(data, tmp_path, previous=None, now=AFTER):
    return build.build(parsed(data) if data else None, previous or {}, baseline(), {}, now, state_dir=tmp_path)


def test_the_map_has_every_constituency_in_one_of_seven_areas():
    assert len(AREA_OF) == 53 and set(AREA_OF.values()) == set(build.roster.AREAS)
    assert set(build.constituency_names()) == set(AREA_OF)


def test_another_election_or_an_unknown_candidate_is_rejected():
    with pytest.raises(ValueError):
        parsed(payload(election="gm-presidential-2021"))
    with pytest.raises(ValueError):
        parsed(payload(reported=("bakau",), leader=("someone-else", 5)))


def test_figures_that_cannot_be_true_are_withheld():
    data = payload(reported=("bakau", "jeshwang"))
    next(r for r in data["constituencies"] if r["id"] == "bakau")["total"] = 1
    feed = parsed(data)
    assert feed.withheld == ["bakau"] and feed.constituencies["bakau"].votes is None and feed.constituencies["jeshwang"].votes


def test_votes_stamped_before_polls_close_are_not_shown(tmp_path):
    out = built(payload(reported=("bakau",)), tmp_path, now=build.POLLS_CLOSE - timedelta(minutes=1))
    assert out["status"] == "SCHEDULED" and out["national"]["total"] == 0 and out["national"]["winner"] is None and out["national"]["votesLeft"] is None


def test_one_constituency_is_too_early_to_call(tmp_path):
    out = built(payload(reported=("bakau",)), tmp_path)
    national = out["national"]
    assert out["status"] == "COUNTING" and national["reporting"] == 1 and national["winner"] is None
    assert national["callCharacterization"]["state"] == build.characterization.TOO_EARLY
    last = baseline()["constituencies"].values()
    turnout_2021 = sum(r["cast"] for r in last) / sum(r["electorate"] for r in last)
    # one small constituency says nothing about national turnout: the 2021 figure is used for what is still to come
    assert national["expectedFraction"] == pytest.approx(1 / 53, abs=1e-4) and national["votesLeft"] == 52 * round(REGISTERED * turnout_2021)
    assert national["mostOutstanding"] == 52 * REGISTERED


def test_turnout_is_taken_from_this_count_once_enough_of_it_is_finished(tmp_path):
    national = built(payload(reported=sorted(AREA_OF)[:5]), tmp_path)["national"]
    assert national["votesLeft"] == 48 * 10_000


def test_a_partial_count_is_never_a_finished_constituency(tmp_path):
    # one polling centre in every constituency, Barrow far ahead: nothing may be called, because nearly every vote is still to come
    out = built(payload(reported=sorted(AREA_OF), leader=("adama-barrow", 450), second=("ousainu-darboe", 50), note="Partial: 1 of 20 polling centres"), tmp_path)
    national = out["national"]
    assert national["reporting"] == national["partial"] == 53 and national["winner"] is None and out["status"] == "COUNTING"
    assert national["expectedFraction"] < 0.05 and national["mostOutstanding"] == 53 * (REGISTERED - 500)
    row = out["constituencies"]["bakau"]
    assert row["partial"] and row["note"].startswith("Partial") and 0 < row["fraction"] < 0.05 and row["votesLeft"] > 16_000


def test_an_emptied_feed_keeps_the_last_count(tmp_path):
    held = built(payload(reported=("bakau",)), tmp_path)
    out = built(payload(), tmp_path, previous=held)
    assert out["national"]["total"] == 10_000 and out["constituencies"]["bakau"]["votes"]
    assert built(None, tmp_path, previous=held)["national"]["total"] == 10_000


def test_a_lead_nobody_can_overtake_wins(tmp_path):
    reported = sorted(AREA_OF)[:45]
    national = built(payload(reported=reported, leader=("adama-barrow", 9_000), second=("ousainu-darboe", 1_000)), tmp_path)["national"]
    assert national["winner"] == {"candidate": "adama-barrow", "basis": "unreachable"} and national["callCharacterization"] is None


def test_the_polls_page_odds_list_only_candidates_on_the_ballot(monkeypatch):
    def market(title, price):
        return {"ticker": "K-" + title[:3], "yes_sub_title": title, "status": "active", "volume_fp": "10", "yes_bid_dollars": str(price), "yes_ask_dollars": str(price),
                "last_price_dollars": str(price)}

    markets = [market("Ousainou Darboe", 0.4), market("Adama Barrow", 0.5), market("Somebody Notstanding", 0.02)]
    monkeypatch.setattr(kalshi, "_get", lambda *a, **k: {"event": {"event_ticker": "KXTHEGAMBIAPRES-26", "series_ticker": "KXTHEGAMBIAPRES"}, "markets": markets})
    odds = kalshi.fetch_gambia_odds()["odds"]
    assert [(o["candidate_name"], o["probability"]) for o in odds] == [("Adama Barrow", 0.5), ("Ousainou Darboe", 0.4)]


def test_all_declared_is_final(tmp_path):
    out = built(payload(reported=sorted(AREA_OF), status="declared"), tmp_path)
    assert out["status"] == "FINAL" and out["national"]["winner"]["basis"] == "declared" and out["national"]["votesLeft"] == 0


BALLOT = [{"order": 1, "name": "Modou Lamin Sima", "status": "Withdrawn"}, *({"order": n, "name": name, "status": "Standing"} for n, name in
          zip((2, 4, 5, 6, 7, 8, 9), alkamba.THEIR_NAMES))]


def desk(*rows, showing="showing"):
    return alkamba.parse({"showing": showing, "rows": list(rows), "generated_at": "2026-12-05T22:00:00Z"}, BALLOT, registered={k: (REGISTERED, 20) for k in AREA_OF})


def desk_row(name="BAKAU", state="declared", barrow=6_000, darboe=4_000):
    return {"constituency": name, "state": state, "at": "2026-12-05T21:30:00Z", "v_7": barrow, "v_6": darboe, "stations_in": 1, "stations_total": 9}


def test_the_second_source_marks_partial_counts():
    feed = desk(desk_row(), desk_row("FONI BINTANG", state="counting"), desk_row("JESHWANG", barrow=REGISTERED, darboe=1))
    assert feed.constituencies["bakau"].votes["adama-barrow"] == 6_000 and feed.constituencies["bakau"].votes["ousainu-darboe"] == 4_000
    assert feed.constituencies["bakau"].status == "provisional" and not feed.constituencies["bakau"].partial and feed.withheld == ["jeshwang"]
    counting = feed.constituencies["foni-bintang"]
    assert counting.partial and counting.note == "Partial: 1 of 9 polling stations" and counting.votes
    assert desk(desk_row(), showing="complete").constituencies["bakau"].status == "declared"
    assert not any(c.votes for c in desk(showing="closed").constituencies.values())
    for bad in (lambda: desk(showing="paused"), lambda: desk(desk_row("ATLANTIS")), lambda: alkamba.parse({"showing": "closed"}, BALLOT[:-1], registered={})):
        with pytest.raises(ValueError):
            bad()


def test_the_two_sources_fill_each_other_in_and_neither_blanks_the_other(tmp_path):
    first = parsed(payload(reported=("jeshwang",)))
    both = build.merge(first, desk(desk_row(), desk_row("JESHWANG", barrow=1)))
    assert both.constituencies["jeshwang"].votes["adama-barrow"] == 7_000 and both.constituencies["bakau"].votes
    held = build.build(both, {}, baseline(), {}, AFTER, state_dir=tmp_path)
    assert held["national"]["reporting"] == 2 and "The Standard" in held["source"] and "Alkamba" in held["source"]
    only_first = build.build(first, held, baseline(), {}, AFTER, state_dir=tmp_path)               # the desk could not be read: its constituency stays
    assert only_first["national"]["reporting"] == 2
    withdrawn = build.build(build.merge(first, desk()), only_first, baseline(), {}, AFTER, state_dir=tmp_path)     # the desk was read and took its row down
    assert withdrawn["national"]["reporting"] == 1


def test_a_refusal_is_accepted_and_not_repeated(monkeypatch):
    calls = []

    class Session:
        def get(self, *args, **kwargs):
            calls.append(1)
            return type("Answer", (), {"status_code": 403})()

    monkeypatch.setattr(standard, "_refused_until", 0.0)
    for _ in range(3):
        with pytest.raises(standard.Refused):
            standard.fetch(Session())
    assert len(calls) == 1


def test_the_relayed_copy_is_checked_and_expires(tmp_path):
    feed = parsed(payload(reported=("bakau",), note="Partial: 1 of 20 polling centres"))
    path = tmp_path / "gambia_relay.json"
    path.write_text(json.dumps(relay.to_json(feed, AFTER)), encoding="utf-8")
    ids = dict(candidate_ids=CANDIDATES, constituency_ids=set(AREA_OF))
    assert relay.read(now=AFTER, path=path, **ids).constituencies == feed.constituencies
    assert relay.read(now=AFTER + relay.MAX_AGE + timedelta(seconds=1), path=path, **ids) is None
    bad = relay.to_json(feed, AFTER)
    bad["constituencies"]["bakau"]["votes"]["adama-barrow"] = REGISTERED * 2
    path.write_text(json.dumps(bad), encoding="utf-8")
    assert relay.read(now=AFTER, path=path, **ids) is None


def test_figures_from_a_source_not_read_give_way_only_to_better_ones(tmp_path):
    whole = build.build(parsed(payload(reported=("bakau",))), {}, baseline(), {}, AFTER, state_dir=tmp_path)
    smaller = desk(desk_row(state="counting", barrow=100, darboe=10))                       # the first source's copy has expired: only the desk is read
    kept = build.build(smaller, whole, baseline(), {}, AFTER, state_dir=tmp_path)["constituencies"]["bakau"]
    assert kept["total"] == 10_000 and not kept["partial"]
    better = build.build(desk(desk_row()), whole, baseline(), {}, AFTER, state_dir=tmp_path)["constituencies"]["bakau"]
    assert better["votes"]["adama-barrow"] == 6_000


def test_the_updater_wakes_when_polls_close():
    assert next_wait(True, build.POLLS_CLOSE) == timedelta(minutes=1)
    assert next_wait(False, build.POLLS_CLOSE - timedelta(minutes=10)) == timedelta(minutes=10, seconds=5)
    assert next_wait(False, build.POLLS_CLOSE - timedelta(days=2)) == timedelta(hours=1)

def test_the_commissions_own_figures_are_what_is_posted():
    import json
    from ingestion import build_gambia_presidential_results as results
    official = json.loads(results.OFFICIAL_PATH.read_text(encoding="utf-8"))
    assert len(official["constituencies"]) == 53
    assert sum(sum(votes.values()) for votes in official["constituencies"].values()) == official["nationalTotal"] == 789134
    assert official["constituencies"]["foni-brefet"]["ebrima-tabora-manneh"] == 14          # a newspaper's copy read 41
