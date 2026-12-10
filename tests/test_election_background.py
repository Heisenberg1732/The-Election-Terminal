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
    for path in JS.glob("*.js"):                                  # a country map may live in its own file
        maps |= set(re.findall(r'activeCountryMap = "([a-z]+)"', path.read_text(encoding="utf-8")))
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
                "US-2028-PRES_REP_PRIMARY", "US-2028-SENATE", "US-2028-HOUSE", "US-2028-GOVERNOR", "US-2027-STATE_LEGISLATURE", "US-2028-STATE_LEGISLATURE"]
    assert [k for k in national if k not in notes] == []
    senate = "AK AL AR CO DE FL GA IA ID IL KS KY LA MA ME MI MN MS MT NC NE NH NJ NM OH OK OR RI SC SD TN TX VA WV WY".split()
    governor = "AK AL AR AZ CA CO CT DC FL GA GU HI IA ID IL KS MA MD ME MI MN MP NE NH NM NV NY OH OK OR PA RI SC SD TN TX VI VT WI WY".split()
    missing = [f"{office} {s}" for office, states in (("SENATE", senate), ("GOVERNOR", governor)) for s in states if f"US-2026-{office}-{FIPS[s]}" not in notes]
    assert missing == []


def test_united_states_primaries_have_their_own_notes():
    notes = published()
    senate = "AK AL AR CO DE FL GA IA ID IL KS KY LA MA ME MI MN MS MT NC NE NH NJ NM OH OK OR RI SC SD TN TX VA WV WY".split()
    governor = "AK AL AR AZ CA CO CT DC FL GA GU HI IA ID IL KS MA MD ME MI MN NE NH NM NV NY OH OK OR PA RI SC SD TN TX VI VT WI WY".split()
    house = "AK AL AR AZ CA CO CT DE FL GA HI IA ID IL IN KS KY LA MA MD ME MI MN MO MS MT NC ND NE NH NJ NM NV NY OH OK OR PA RI SC SD TN TX UT VA VT WA WI WV WY".split()
    for office, states in (("SENATE", senate), ("GOVERNOR", governor), ("HOUSE", house)):
        assert [s for s in states if f"US-2026-{office}_PRIMARY-{FIPS[s]}" not in notes] == [], office
    national = [f"US-2026-{o}_PRIMARY" for o in ("SENATE", "HOUSE", "GOVERNOR", "STATEWIDE", "STATE_LEGISLATURE")]
    national += ["US-2027-GOVERNOR_PRIMARY", "US-2028-SENATE_PRIMARY", "US-2028-HOUSE_PRIMARY", "US-2028-GOVERNOR_PRIMARY", "US-2027-STATE_LEGISLATURE_PRIMARY",
                 "US-2028-STATE_LEGISLATURE_PRIMARY"]
    assert [k for k in national if k not in notes] == []
    # The offices and cycles drafted from the database (ingestion.draft_primary_backgrounds).
    for key in ("US-2026-ATTORNEY_GENERAL_PRIMARY-48", "US-2026-SECRETARY_OF_STATE_PRIMARY-04", "US-2026-STATE_LEGISLATURE_PRIMARY-02", "US-2026-HOUSE_SPECIAL_PRIMARY-34",
                "US-2027-GOVERNOR_PRIMARY-21", "US-2028-SENATE_PRIMARY-06", "US-2028-HOUSE_PRIMARY-11", "US-2028-GOVERNOR_PRIMARY-37",
                "US-2027-STATE_LEGISLATURE_PRIMARY-51", "US-2028-STATE_LEGISLATURE_PRIMARY-06"):
        assert key in notes, key


def test_a_primary_view_asks_only_for_primary_notes():
    assert 'named = offices.map((o) => (primary ? `${o}_PRIMARY` : o));' in SCRIPT
    assert "currentElectionType" in SCRIPT and "currentHouseElectionType" in SCRIPT          # the statewide list's switch and the district lists' switch


def test_notes_carry_no_links():
    for key, note in published().items():
        assert set(note) == {"title", "summary", "asOf"}, key
    assert not re.search(r"https?://|www\.", json.dumps(published()))
    assert "createElement(\"a\"" not in SCRIPT and '"a",' not in SCRIPT and ".href" not in SCRIPT


def test_notes_are_plain_text_behind_a_closed_summary_line():
    """Owner, 2026-12-05 and 2026-12-07: a "Summary" line with an arrow, closed until the reader opens it."""
    assert not re.search(r"<[a-z/!]", json.dumps(published()))
    page = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    for box in ("election-background", "election-background-map"):                              # in the results sidebar, and over a map with none
        assert re.search(rf'<details id="{box}"[^>]* hidden>\s*<summary>Summary</summary>', page), box
    assert "used.open = false" in SCRIPT and "used.open = true" not in SCRIPT
    assert "innerHTML" not in SCRIPT


def test_notes_read_as_a_short_standfirst():
    for key, note in published().items():
        assert len(note["summary"]) <= 420, key
        assert note["summary"].endswith((".", "?")), key


def test_the_background_box_shows_no_as_of_date():
    """Owner, 2026-12-06: no "As of" line under a background note."""
    assert "As of" not in SCRIPT


def test_the_3d_map_hover_card_is_the_flat_maps_own():
    """Owner, 2026-12-07: the geographic and 3D maps say exactly the same thing on hover; nothing is rewritten or added."""
    three = (ROOT / "app" / "static" / "js" / "population_3d.js").read_text(encoding="utf-8")
    assert "No results" not in three and "tooltip.innerHTML" not in three and "card.append" not in three and "p3d-figure" not in three
