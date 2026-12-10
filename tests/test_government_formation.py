"""Governments after parliamentary elections: the record file, reading a cabinet page, and the daily check. Nothing here goes on the network."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services import government_formation as g

ROOT = Path(__file__).resolve().parents[1]
ROW = {"key": "DEU:2026-09-20:DE8", "article": "2026 Example state election",
       "parties": {"SPD": ["Social Democratic Party of Germany"], "Linke": ["The Left (Germany)"], "AfD": ["Alternative for Germany"], "CDU": ["Christian Democratic Union"]}}
TODAY = date(2026, 12, 10)


def cabinet(parties, *, formed="{{Start date|2026|11|16|df=y}}", election="[[2026 Example state election|2026]]", status="[[Majority government]]"):
    return f"""{{{{Infobox government cabinet
| cabinet_name = Example cabinet
| date_formed = {formed}
| political_parties = {parties}
| legislature_status = {status}
| opposition_parties = [[Alternative for Germany]]
| election = {election}
}}}}
Text."""


COALITION = ("{{ubl|{{Color box|{{party color|Social Democratic Party of Germany}}}} [[Social Democratic Party of Germany|Social Democrats]]"
             "|{{Legend|#800|[[The Left (Germany)|The Left]]}}|[[Independent politician|Independent]]}}{{efn|One minister.}}<hr>'''[[Confidence and supply]]'''<br>[[Christian Democratic Union]]")


def test_a_coalition_is_read_without_its_outside_supporters():
    kind, answer = g.read_cabinet("Example cabinet", cabinet(COALITION), ROW, TODAY)
    assert (kind, answer["government"], answer["formedOn"]) == ("ok", ["SPD", "Linke"], "2026-11-16")


def test_an_unrecognised_governing_party_is_never_dropped_silently():
    for extra in ("<br>[[Garden Party]]", "<br>Garden Party", "<br>{{Mystery template|x}}"):
        kind, why = g.read_cabinet("Example cabinet", cabinet("[[Social Democratic Party of Germany]]" + extra), ROW, TODAY)
        assert kind == "review", why


def test_other_pages_are_ignored():
    parties = "[[Social Democratic Party of Germany]]"
    assert g.read_cabinet("Example shadow cabinet", cabinet(parties), ROW, TODAY) is None
    assert g.read_cabinet("Future cabinet", cabinet(parties, formed="16 January 2027"), ROW, TODAY) is None
    assert g.read_cabinet("Other cabinet", cabinet(parties, election="[[2021 Example state election]]"), ROW, TODAY) is None
    assert g.read_cabinet("Stopgap cabinet", cabinet(parties, status="[[Caretaker government]]"), ROW, TODAY) is None


def test_a_cabinet_that_carries_on_is_flagged_for_a_person():
    kind, why = g.read_cabinet("Old cabinet", cabinet("[[Social Democratic Party of Germany]]", formed="16 November 2021"), ROW, TODAY)
    assert kind == "review" and "2021-11-16" in why


def test_checked_daily_published_on_the_second_agreeing_look_then_left_alone(tmp_path):
    asked = []
    page = cabinet(COALITION)

    def search(article):
        asked.append(article)
        return ["Example cabinet"]

    def check(now):
        return g.check_pass(now, registry={"elections": [ROW]}, status_path=tmp_path / "status.json", search=search,
                            fetch=lambda titles: {t: (t, page) for t in titles})

    election_night = datetime(2026, 9, 20, 22, tzinfo=timezone.utc)
    assert check(election_night) == [] and asked == []                  # not before the day after
    first = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    assert check(first) == [] and len(asked) == 1                       # seen once: not yet published
    assert check(first + timedelta(hours=3)) == [] and len(asked) == 1  # once a day
    assert check(first + timedelta(hours=24)) == [ROW["key"]]
    assert check(first + timedelta(days=30)) == [] and len(asked) == 2  # found: never looked up again
    found = g.overview({"elections": [ROW]}, g.load_status(tmp_path / "status.json"))
    assert found[ROW["key"]]["government"] == ["SPD", "Linke"]


def test_the_record_file_is_complete():
    registry = g.load_registry()
    rows = registry["elections"]
    assert len({r["key"] for r in rows}) == len(rows)
    for row in rows:
        assert row["article"] and g.election_date(row["key"])
        if row.get("formedOn"):
            assert row["government"] and row["sources"], row["key"]
            assert g.election_date(row["key"]) < date.fromisoformat(row["formedOn"]) <= date.fromisoformat(registry["checkedOn"]), row["key"]
        else:
            assert g.party_aliases(row), f"{row['key']} has no parties the check could recognise"


def test_every_dated_parliamentary_election_to_come_is_watched():
    events = json.loads((ROOT / "app/static/data/legislative_manifest.json").read_text(encoding="utf-8"))["events"]
    watched = {row["key"] for row in g.load_registry()["elections"]}
    # Mexico's president forms the government whatever Congress looks like; the Northwest Territories have no parties.
    missing = [e["key"] for e in events if e.get("date") and e["key"] not in ("mexico", "canada_nwt") and f"{e['iso3']}:{e['date']}" not in watched]
    assert not missing, f"add these to ingestion/government_formations.json: {missing}"


def test_the_map_is_told_which_parties_govern():
    found = TestClient(app).get("/api/governments").json()["elections"]
    assert found["SWE:2026-09-13"]["government"] == ["M", "C", "KD", "L"]
