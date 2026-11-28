"""Tests for Serbia's RIK results client, the polling parser, name matching and
the generated boundary/results files. Fixtures are real: RIK's 2023 results
(national and the municipality of Ada) and the 2026 section of the polling page.
No 2026 result row exists yet, so nothing here covers one."""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services import serbia_polling_client as polls
from app.services import serbia_rik_client as rik
from app.services import serbia_updater
from ingestion import build_serbia_election_results as build
from ingestion import build_serbia_polls
from ingestion.serbia_lists import LISTS_2026
from ingestion.serbia_names import fold_key, to_latin

FIX = Path(__file__).parent / "fixtures"
DATA = Path(__file__).parent.parent / "app" / "static" / "data"


def _json(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_rik_parses_the_real_2023_national_result():
    r = rik.parse_results(_json("serbia_rik_2023_national.json"))
    assert (r.electors, r.voted) == (6500666, 3820746)
    assert (r.stations_total, r.stations_processed) == (8273, 8273)
    assert r.as_of == "09.01.2024 20:21:00"
    assert (r.valid, r.invalid) == (3710978, 104029)
    assert len(r.lists) == 18
    first = r.lists[0]
    assert (first.number, first.votes, first.pct) == (1, 1783701, 46.75)
    assert first.name.startswith("ИЗБОРНА ЛИСТА АЛЕКСАНДАР ВУЧИЋ")
    assert sum(l.votes for l in r.lists) == r.valid


def test_rik_parses_a_municipality_result():
    r = rik.parse_results(_json("serbia_rik_2023_ada.json"))
    assert (r.electors, r.voted, r.stations_total) == (14610, 7608, 29)
    assert r.lists[5].votes == 3647 and r.lists[5].pct == 47.94  # the Hungarian alliance leads in Ada


def test_rik_empty_2026_result_has_no_data():
    empty = {"stat_sum_numbers": {"available": "0", "number_of_stations": "0", "datetime": "-", "total_voters": "0", "processed_stations": "0"}, "table_data": []}
    r = rik.parse_results(empty)
    assert not r.has_data and r.as_of is None and r.lists == []


def test_rik_units_html():
    units = rik.parse_units((FIX / "serbia_rik_units_vojvodina_2023.html").read_text(encoding="utf-8"), 2)
    assert [(u.id, u.name) for u in units[:3]] == [(26, "Ада"), (32, "Алибунар"), (40, "Апатин")]


def test_names_transliterate_and_fold():
    assert to_latin("Београд Ђорђе Љубовија") == "Beograd Đorđe Ljubovija"
    assert fold_key("Инђија") == fold_key("Indjija") == "indjija"
    assert fold_key("Град Нови Сад") == "gradnovisad"
    assert fold_key("Мали Иђош") == fold_key("Mali Idjos")


def test_rik_units_map_to_boundary_units():
    u = lambda name, region: rik.Unit(id=1, name=name, region=region)  # noqa: E731
    assert build.rik_shape_key(u("Градска општина Вождовац", 1)) == "belgrade"
    assert build.rik_shape_key(u("Градска општина Палилула (Ниш)", 4)) == "nis"
    assert build.rik_shape_key(u("Градска општина Врањска Бања", 4)) == "vranje"
    assert build.rik_shape_key(u("Град Нови Сад", 2)) == "novisad"
    assert build.rik_shape_key(u("Вучитрн", 5)) == "kosovo-vucitrn"  # each of the 22 Kosovo and Metohija units has its own shape
    assert build.rik_shape_key(u("Иностранство", 101)) is None


def test_summed_units_use_riks_share_of_voters_who_voted():
    a = build.Agg()
    a.add(rik.Results(electors=100, voted=60, stations_total=2, stations_processed=2, as_of="x", lists=[rik.ListResult(1, "a", 30, 50.0)]))
    a.add(rik.Results(electors=100, voted=40, stations_total=1, stations_processed=1, as_of="y", lists=[rik.ListResult(1, "a", 10, 25.0)]))
    out = a.to_json()
    assert (out["electors"], out["voted"], out["turnoutPct"]) == (200, 100, 50.0)
    assert out["lists"] == {"1": 40} and out["pct"]["1"] == 40.0
    assert out["stationsProcessed"] == 3


def test_lists_are_the_18_declared_in_ballot_order():
    assert [l["number"] for l in LISTS_2026] == list(range(1, 19))
    assert sum(1 for l in LISTS_2026 if l["minority"]) == 9
    assert all(l["color"].startswith("#") for l in LISTS_2026)


def test_generated_files_agree():
    shapes = json.loads((DATA / "serbia_municipalities.geojson").read_text(encoding="utf-8"))
    results = json.loads((DATA / "serbia_election_results.json").read_text(encoding="utf-8"))
    features = {f["id"]: f for f in shapes["features"]}
    serbia = {k for k in features if not k.startswith("kosovo-")}
    kosovo_units = {k for k, f in features.items() if k.startswith("kosovo-") and not f["properties"].get("noUnit") and not f["properties"].get("outline")}
    no_unit = {k for k, f in features.items() if f["properties"].get("noUnit")}
    assert len(serbia) == 145
    assert len(kosovo_units) == 22 and len(no_unit) == 12  # 22 RIK units; 12 municipalities RIK lists no unit for
    assert "kosovo-outline" in features and features["kosovo-outline"]["properties"]["outline"] is True
    # every shape RIK counts has a 2023 baseline, and nothing else does
    assert serbia | kosovo_units == set(results["previous"]["municipalities"])
    assert results["previous"]["municipalities"]["kosovo-pristina"]["voted"] > 0
    assert sum(results["previous"]["municipalities"][k]["voted"] for k in kosovo_units) == 23878  # RIK's 2023 count of Kosovo-registered voters
    assert set(results["previous"]["other"]) == {"penal", "abroad"}
    assert results["previous"]["national"]["lists"]["1"]["votes"] == 1783701
    assert results["totalSeats"] == 250 and results["thresholdPct"] == 3.0


def test_kosovo_unit_mapping_is_complete():
    from ingestion.kosovo_municipalities import NAMES, RIK_UNIT_SHAPES

    mapped = [name for names in RIK_UNIT_SHAPES.values() for name in names]
    assert len(RIK_UNIT_SHAPES) == 22 and len(mapped) == len(set(mapped))  # no municipality joined twice
    assert set(mapped) <= set(NAMES) and len(NAMES) == 38


# ---------------- polls


def _polls():
    return polls.parse_2026_polls((FIX / "serbia_polls_2026_sample.wiki").read_text(encoding="utf-8"))


def test_polls_parse_the_real_2026_table():
    ps = _polls()
    assert len(ps) == 7
    newest = ps[0]
    assert newest.pollster == "Faktor Plus" and newest.field_date.isoformat() == "2026-09-21"
    assert newest.list_pct == {1: 48.6, 2: 4.9, 3: 37.1, 9: 3.6, 8: 2.8}  # SNS, SPS, Student List, PES, NADA


def test_polls_do_not_attribute_a_merged_figure_to_pes():
    april = next(p for p in _polls() if p.field_date.isoformat() == "2026-04-30")
    assert 9 not in april.list_pct  # one figure covered PES together with other parties
    assert april.list_pct[1] == 46.4 and april.list_pct[3] == 28.7


def test_polls_skip_dashes_rather_than_filling_in():
    nspm = next(p for p in _polls() if p.field_date.isoformat() == "2026-09-30")
    assert nspm.list_pct == {1: 41.7, 3: 44.4}


def test_poll_average_covers_the_recent_window_only():
    out = build_serbia_polls.build_from_polls(_polls())
    assert out["averageWindow"]["nPolls"] == 3  # Sep 30, Sep 21, Sep 4 are within 60 days of Sep 30
    sns = next(a for a in out["averaged"] if a["party"] == "SNS")
    assert sns["pollCount"] == 3 and sns["avgPct"] == round((41.7 + 48.6 + 47.2) / 3, 2)
    assert sns["listNumber"] == 1 and sns["leader"] == "Aleksandar Vučić"
    assert {p["pollster"] for p in out["polls"]} >= {"Faktor Plus", "NSPM", "CRTA"}


def test_refresh_cadence_follows_the_election_calendar():
    tz = ZoneInfo("Europe/Belgrade")
    assert serbia_updater.refresh_interval(datetime(2026, 10, 15, 12, tzinfo=tz)).total_seconds() == 3600
    assert serbia_updater.refresh_interval(datetime(2026, 10, 25, 21, tzinfo=tz)).total_seconds() == 120
    assert serbia_updater.refresh_interval(datetime(2026, 11, 2, 12, tzinfo=tz)).total_seconds() == 600


# ---------------- presidential election (no real 2026 event exists yet: the
# client below is a hand-written stand-in for RIK, so only the shape of what is
# built is tested, not RIK's real wording)

from ingestion import build_serbia_presidential_results as pres  # noqa: E402


class _FakeRik:
    def __init__(self, rounds, with_data):
        self._rounds, self._with_data = rounds, with_data

    def presidential_rounds(self):
        return self._rounds

    def results(self, round_id, region=0, municipality=0, election_type=2):
        if not self._with_data:
            return rik.Results(electors=0, voted=0, stations_total=0, stations_processed=0, as_of=None)
        return rik.Results(
            electors=100, voted=60, stations_total=4, stations_processed=2, as_of="25.12.2026 21:00:00",
            lists=[rik.ListResult(1, "1. ПРЕДСЕДНИЧКИ КАНДИДАТ ПЕТАР ПЕТРОВИЋ", 40, 66.7), rik.ListResult(2, "2. МАРКО МАРКОВИЋ", 20, 33.3)],
        )

    def units(self, round_id, election_type=2):
        return [rik.Unit(id=1, name="Град Нови Сад", region=2), rik.Unit(id=2, name="Иностранство", region=101)]


def test_presidential_scheduled_has_the_date_and_no_candidates():
    data = pres.build(_FakeRik({}, with_data=False))
    assert data["status"] == "SCHEDULED" and data["round"] is None and data["electionDate"] == "2026-12-25"
    assert "previous" not in data


def test_presidential_listed_but_empty():
    data = pres.build(_FakeRik({7: (4, "Председнички 2026")}, with_data=False))
    assert data["status"] == "SCHEDULED"
    assert data["round"]["national"] is None and data["round"]["lists"] == []


def test_presidential_counting_builds_candidates_and_municipalities():
    data = pres.build(_FakeRik({7: (4, "Председнички 2026")}, with_data=True))
    assert data["status"] == "COUNTING"
    r = data["round"]
    assert [c["short"] for c in r["lists"]] == ["Petar Petrović", "Marko Marković"]
    assert r["lists"][0]["color"] != r["lists"][1]["color"]
    assert r["national"]["lists"]["1"]["votes"] == 40
    assert r["municipalities"]["novisad"]["lists"] == {"1": 40, "2": 20}
    assert set(r["other"]) == {"abroad"}
