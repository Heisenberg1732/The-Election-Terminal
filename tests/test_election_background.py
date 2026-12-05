"""The "Background" note above an election's results (static/js/election_background.js): every election map names one, and the published file matches its sources."""
import json
import re
from pathlib import Path

from ingestion.build_election_backgrounds import FIPS, build

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"
DATA = ROOT / "app" / "static" / "data"
SCRIPT = (JS / "election_background.js").read_text(encoding="utf-8")


def published() -> dict:
    return json.loads((DATA / "election_backgrounds.json").read_text(encoding="utf-8"))["entries"]


def test_published_file_matches_its_sources():
    assert published() == build()["entries"], "run python -m ingestion.build_election_backgrounds"


def test_every_country_map_names_a_background():
    maps = set()
    for name in ("map_app.js", "taiwan.js"):
        maps |= set(re.findall(r'activeCountryMap = "([a-z]+)"', (JS / name).read_text(encoding="utf-8")))
    named = set(re.findall(r"^    ([a-z]+): \(\) =>", SCRIPT, re.M))
    assert maps - named == set(), f"country maps without a Background entry: {sorted(maps - named)}"


def test_every_named_country_note_exists():
    table = SCRIPT.split("const COUNTRY_BACKGROUNDS = {")[1].split("\n  };")[0] + SCRIPT.split("const GERMAN_STATES")[1].split("const COUNTRY_BACKGROUNDS")[0]
    keys = set(re.findall(r'"([A-Z]{3}(?:-[A-Za-z0-9]+)+)"', table)) | {"AUS-SA-2026", "AUS-VIC-2026"}
    assert len(keys) >= 45
    assert keys - set(published()) == set()


def test_every_upcoming_election_has_a_note():
    notes = published()
    for kind in ("legislative", "presidential", "combined"):
        events = json.loads((DATA / f"{kind}_manifest.json").read_text(encoding="utf-8"))["events"]
        missing = [e["key"] for e in events if f"EV-{e['key']}" not in notes]
        assert not missing, f"{kind} elections without a Background note: {missing}"


def test_united_states_contests_have_notes():
    notes = published()
    national = ["US-2026-SENATE", "US-2026-HOUSE", "US-2026-GOVERNOR", "US-2027-GOVERNOR", "US-2027-SENATE", "US-2028-PRES_GENERAL", "US-2028-PRES_DEM_PRIMARY",
                "US-2028-PRES_REP_PRIMARY", "US-2028-SENATE", "US-2028-HOUSE", "US-2028-GOVERNOR"]
    assert [k for k in national if k not in notes] == []
    senate = "AK AL AR CO DE FL GA IA ID IL KS KY LA MA ME MI MN MS MT NC NE NH NJ NM OH OK OR RI SC SD TN TX VA WV WY".split()
    governor = "AK AL AR AZ CA CO CT DC FL GA GU HI IA ID IL KS MA MD ME MI MN MP NE NH NM NV NY OH OK OR PA RI SC SD TN TX VI VT WI WY".split()
    missing = [f"{office} {s}" for office, states in (("SENATE", senate), ("GOVERNOR", governor)) for s in states if f"US-2026-{office}-{FIPS[s]}" not in notes]
    assert missing == []


def test_notes_are_plain_text_and_closed_by_default():
    assert not re.search(r"<[a-z/!]", json.dumps(published()))
    page = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    boxes = re.findall(r'<details id="election-background[^>]*>', page)
    assert len(boxes) == 2                    # one above the results sidebar, one for maps that have no sidebar
    assert all(" open" not in box and " hidden" in box for box in boxes)
    assert "innerHTML" not in SCRIPT
