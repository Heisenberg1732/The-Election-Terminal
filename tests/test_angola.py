"""Angola's 2027 general election: the law's seat rules against the real 2022 result, the CNE reader, the results file before, during and after a count (made-up 2027 figures; no network)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import angola_projection, angola_results_client as client, election_calendar_service as calendar, seat_projection as sp
from app.services.angola_results_updater import refresh_interval
from ingestion import angola_parties as roster
from ingestion import build_angola_election_results as build
from ingestion.build_angola_geography import PROVINCES

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
BASELINE = json.loads(build.BASELINE_PATH.read_text(encoding="utf-8"))
SCHEDULE = {"electionDate": "2027-08-25", "pollsOpen": "07:00", "pollsClose": "17:00", "timezone": "Africa/Luanda", "resultsBase": "https://resultados.cne.ao/"}
CLOSE = build.polls_close(SCHEDULE)
AFTER = CLOSE + timedelta(hours=4)


def _scope(name, votes, *, stations=100, counted=100, stamp="2027-08-25T21:00:00"):
    valid = sum(votes.values())
    return {
        "name": name, "date": stamp, "census": {"nac": valid * 3}, "numStation": {"nac": stations}, "pollingNumStation": {"nac": counted}, "votosPartidos": {"nac": valid},
        "votosBlancos": {"nac": 0}, "votosNulos": {"nac": 0}, "votosTotales": {"nac": valid},
        "partidos": [{"siglas": k, "name": k, "color": "#123456", "votos": {"nac": v}} for k, v in votes.items()],
    }


def _count(mpla=6000, unita=4000, *, counted=100, stamp="2027-08-25T21:00:00"):
    """Made-up figures: the same split in every province, nothing abroad but a consulates row."""
    places = [_scope(name, {"MPLA": mpla, "UNITA": unita}, counted=counted, stamp=stamp) for name in PROVINCES.values()]
    places.append(_scope("Consulados", {"MPLA": mpla, "UNITA": unita}, counted=counted, stamp=stamp))
    nation = _scope("Angola", {"MPLA": mpla * len(places), "UNITA": unita * len(places)}, stations=100 * len(places), counted=counted * len(places), stamp=stamp)
    return client.arrange([nation, *places])


def _skeleton():
    return build.skeleton(SCHEDULE, BASELINE)


# ---------------------------------------------------------------- the law's rules and the real 2022 result

def test_the_seat_rules_reproduce_every_real_2022_seat():
    rows = [client.parse_scope(item["scope"]) for item in BASELINE["scopes"]]
    national, places = rows[0], [r for r in rows[1:] if r["name"] != "Consulados" and "consul" not in r["name"].lower()]
    assert len(places) == 18
    for row in places:
        held = sp.angola_province({p["id"]: p["votes"] for p in row["parties"]})
        assert held == {p["id"]: p["provincialSeats"] for p in row["parties"] if p["provincialSeats"]}, row["name"]
    held = sp.angola_national({p["id"]: p["votes"] for p in national["parties"]})
    assert held == {"MPLA": 67, "UNITA": 57, "PRS": 2, "FNLA": 2, "PHA": 2}


def test_a_seat_never_goes_by_remainder_to_a_list_with_no_full_quota():
    held = sp.angola_national({"a": 995, "b": 5}, seats=100)           # quota 10: "b" has no seat, so no remainder seat either
    assert held == {"a": 100}
    assert sp.angola_national({}) == {} and sp.angola_province({}) == {}


def test_the_assembly_has_235_seats_and_21_provinces():
    assert (angola_projection.TOTAL_SEATS, angola_projection.MAJORITY, len(PROVINCES)) == (235, 118, 21)


def test_a_complete_count_gives_the_exact_seats_and_a_part_count_a_range():
    snapshot = _count()
    done = angola_projection.project_assembly(snapshot["provinces"], snapshot["abroad"])
    assert done["final"] and sum(v["seats"] for v in done["lists"].values()) == 235
    assert done["lists"]["MPLA"]["low"] == done["lists"]["MPLA"]["high"]
    part = _count(counted=40)
    open_count = angola_projection.project_assembly(part["provinces"], part["abroad"], samples=60)
    assert not open_count["final"] and all(v["low"] <= v["seats"] <= v["high"] for v in open_count["lists"].values())


def test_no_projection_while_a_province_has_no_count():
    snapshot = _count()
    snapshot["provinces"]["AO-LUA"]["stationsCounted"] = 0
    assert angola_projection.project_assembly(snapshot["provinces"]) is None


# ---------------------------------------------------------------- the CNE reader

def test_a_file_that_does_not_add_up_is_refused():
    bad = _scope("Bengo", {"MPLA": 10, "UNITA": 5})
    bad["votosPartidos"] = {"nac": 16}
    with pytest.raises(client.SourceError):
        client.parse_scope(bad)
    with pytest.raises(client.SourceError):
        client.parse_scope(_scope("Bengo", {"MPLA": 10}, stations=5, counted=6))


def test_all_21_provinces_must_be_published():
    scopes = [_scope("Angola", {"MPLA": 10}), _scope("Bengo", {"MPLA": 10})]
    with pytest.raises(client.SourceError):
        client.arrange(scopes)


def test_only_the_commission_s_own_https_addresses_are_asked():
    asked = []
    for address in ("http://resultados.cne.ao/", "https://example.com/", "https://cne.ao.example.com/", "https://user@cne.ao/"):
        with pytest.raises(client.SourceError):
            client.fetch_scopes(address, get=lambda url: asked.append(url) or b"")
    assert not asked


# ---------------------------------------------------------------- the results file

def test_before_the_election_is_called_there_is_no_date_and_no_number():
    data = json.loads((DATA / "angola_election_results.json").read_text(encoding="utf-8"))
    schedule = build.load_schedule()
    assert data["meta"]["status"] == "SCHEDULED" or schedule.get("electionDate")
    if not schedule.get("electionDate"):
        assert data["national"]["parties"] == [] and data["pollsClose"] is None and data["dateNote"]
    assert data["seats"]["total"] == 235 and len(data["provinces"]) == 21
    shapes = json.loads((DATA / "angola_provinces.geojson").read_text(encoding="utf-8"))
    assert {f["id"] for f in shapes["features"]} == set(data["provinces"]) == set(PROVINCES)


def test_the_2022_comparison_is_only_given_where_the_borders_are_the_same():
    previous = build.previous_election(BASELINE)
    assert len(previous["provinces"]) == 15 and len(previous["formerProvinces"]) == 6
    assert not set(previous["provinces"]) & set(previous["formerProvinces"])
    assert sum(p["seats"] for p in previous["national"]["parties"]) == 220


def test_nothing_is_taken_before_polls_close(tmp_path):
    data = _skeleton()
    assert build.apply_count(data, _count(), SCHEDULE, CLOSE - timedelta(minutes=1), state_dir=tmp_path) is False
    with pytest.raises(client.SourceError):                             # a test publication
        build.apply_count(data, _count(stamp="2027-08-20T12:00:00"), SCHEDULE, AFTER, state_dir=tmp_path)
    assert data["meta"]["status"] == "SCHEDULED" and data["national"]["votes"] == 0


def test_a_part_count_is_counting_and_a_full_one_final_with_every_seat(tmp_path):
    data = _skeleton()
    assert build.apply_count(data, _count(counted=3), SCHEDULE, AFTER, state_dir=tmp_path)
    assert data["meta"]["status"] == "COUNTING" and data["national"]["callCharacterization"]["state"] == "too_early"
    assert data["national"]["pctCounted"] == 3.0 and data["national"]["votesLeft"] > 0
    assert build.apply_count(data, _count(), SCHEDULE, AFTER + timedelta(hours=9), state_dir=tmp_path)
    block = data["national"]
    assert data["meta"]["status"] == "FINAL" and block["votesLeft"] == 0 and block["callCharacterization"] is None
    assert sum(p["seats"] for p in block["parties"]) == 235 and sum(p["nationalSeats"] for p in block["parties"]) == 130
    assert all(sum(p["seats"] for p in province["parties"]) == 5 for province in data["provinces"].values())
    assert block["projection"]["state"] == "PROJECTED" and block["projection"]["candidate"] == "MPLA"


def test_an_emptied_or_failed_read_keeps_the_count_held(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "load_schedule", lambda: SCHEDULE)
    out = tmp_path / "angola.json"

    def fetch(_base):
        raise OSError("down")

    data = _skeleton()
    build.apply_count(data, _count(counted=40), SCHEDULE, AFTER, state_dir=tmp_path)
    out.write_text(json.dumps(data), encoding="utf-8")
    assert build.main(AFTER + timedelta(hours=1), out_path=out, fetch=fetch, state_dir=tmp_path) is True
    assert json.loads(out.read_text(encoding="utf-8"))["national"]["votes"] == data["national"]["votes"]
    empty = _count(mpla=0, unita=0, counted=0)
    assert build.apply_count(data, empty, SCHEDULE, AFTER, state_dir=tmp_path) is False


def test_the_updater_looks_hourly_until_the_day_and_quickly_around_the_close():
    now = datetime(2027, 8, 25, 15, 30, tzinfo=timezone.utc)
    assert refresh_interval(False, None, now) == 3600
    assert refresh_interval(False, CLOSE, now) == 30
    assert refresh_interval(True, CLOSE, CLOSE + timedelta(days=5)) == 60
    assert refresh_interval(False, CLOSE, CLOSE - timedelta(days=30)) == 3600


# ---------------------------------------------------------------- the rest of the site

def test_the_calendar_lists_the_election_without_a_date():
    if build.load_schedule().get("electionDate"):
        pytest.skip("the election has a date now")
    _, undated = calendar._manifest_events()
    rows = [e for e in undated if e.get("iso3") == "AGO"]
    assert len(rows) == 1 and rows[0]["date"] is None and "2027" in rows[0]["note"]


def test_the_parties_have_the_fields_the_page_reads():
    for party in [*roster.PARTIES, *roster.PREVIOUS_ONLY]:
        assert set(party) >= {"id", "abbr", "name", "leader", "color", "photo"}
        if party["photo"]:
            assert (ROOT / "app" / party["photo"].lstrip("/")).is_file(), party["photo"]


def test_no_list_is_named_before_the_commission_admits_it():
    rosters = json.loads((ROOT / "ingestion" / "ballot_rosters_2027.json").read_text(encoding="utf-8"))
    assert "angola_election_results.json" in json.dumps(rosters)
