"""The U.S. map's menus (owner, 2026-12-24): Local Elections under State Legislative Elections, and the early voting map in Data Maps & Tools as "2026 Early Voting Map" (2026 only). Local Elections is also on the 2027 map,
for the cities that vote that year, and on the 2028 map likewise."""
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
BASE = (APP / "templates" / "base.html").read_text(encoding="utf-8")


def _menu(dropdown_id):
    start = BASE.index(f'id="{dropdown_id}"')
    return re.split(r'<div class="nav-dropdown[ "]', BASE[start:])[0]        # up to the next menu (not this one's own "nav-dropdown-menu")


def test_local_elections_is_last_in_election_maps():
    menu = _menu("nav-dropdown-election")
    assert menu.index(">State Legislative Elections</a>") < menu.index('data-office="LOCAL_ELECTIONS">Local Elections</a>')
    assert "EARLY_VOTE" not in menu


def test_early_voting_map_is_in_data_maps_and_names_its_year():
    assert 'data-office="EARLY_VOTE">2026 Early Voting Map</a>' in _menu("nav-dropdown-dataviz")


def test_later_years_maps():
    css = (APP / "static" / "css" / "style.css").read_text(encoding="utf-8")
    hidden = {year: next(line for line in css.splitlines() if line.startswith(f"body.us-{year}-mode #national-office-toggle [data-office]")) for year in (2027, 2028)}
    for year in (2027, 2028):
        assert f"body.us-{year}-mode #nav-dropdown-dataviz" in css                                            # the early voting map goes with its menu
    assert "LOCAL_ELECTIONS" in hidden[2027]                                                                 # among that year's kept links
    assert "LOCAL_ELECTIONS" in hidden[2028]


def test_dc_mayor_is_on_the_local_elections_map_not_the_governor_map():
    script = (APP / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    arrange = script[script.index("function arrangeLocalStatus("):script.index("const hasLocalElection")]
    assert 'officeType === "GOVERNOR" && properties.fips === DC_FIPS' in arrange      # blank there ...
    assert 'officeType === "LOCAL_ELECTIONS" && properties.fips !== DC_FIPS' in arrange      # ... and the only place shaded here
    assert "usElectionYear === 2026" in arrange                                       # D.C. votes for mayor in 2026, not on a later year's maps
