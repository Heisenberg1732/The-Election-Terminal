"""The U.S. map's menus (owner, 2026-12-24): Local Elections under State Legislative Elections, and the early voting map in Data Maps & Tools as "2026 Early Voting Map" (2026 only, as the 2026 Swing Map; the other data maps are on 2027 and 2028 too). Local Elections is also on the 2027 map,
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


def test_data_maps_that_keep_going_come_first_then_the_two_2026_maps():
    menu = _menu("nav-dropdown-dataviz")
    assert re.findall(r'data-office="([A-Z_]+)">([^<]+)</a>', menu) == [
        ("MARGIN_MAP", "Margin Maps"), ("VOTER_REGISTRATION", "Voter Registration Map"), ("DEMOGRAPHIC_MAP", "Demographic Maps"),
        ("EARLY_VOTE", "2026 Early Voting Map"), ("SWING_MAP", "2026 Swing Map")]


def test_later_years_maps():
    css = (APP / "static" / "css" / "style.css").read_text(encoding="utf-8")
    kept = {year: next(line for line in css.splitlines() if line.startswith(f"body.us-{year}-mode #national-office-toggle [data-office]")) for year in (2027, 2028)}
    for year in (2027, 2028):
        assert "LOCAL_ELECTIONS" in kept[year]                                                                # among that year's kept links
        for office in ("MARGIN_MAP", "VOTER_REGISTRATION", "DEMOGRAPHIC_MAP"):                               # the maps that are not tied to a year
            assert f':not([data-office="{office}"])' in kept[year]
        assert "EARLY_VOTE" not in kept[year] and "SWING_MAP" not in kept[year]                               # the 2026 maps stay on 2026
        assert f"body.us-{year}-mode #nav-dropdown-dataviz" not in css


def test_dc_mayor_is_on_the_local_elections_map_not_the_governor_map():
    script = (APP / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    arrange = script[script.index("function arrangeLocalStatus("):script.index("const hasLocalElection")]
    assert 'officeType === "GOVERNOR" && properties.fips === DC_FIPS' in arrange      # blank there ...
    assert 'officeType === "LOCAL_ELECTIONS" && properties.fips !== DC_FIPS' in arrange      # ... and the only place shaded here
    assert "usElectionYear === 2026" in arrange                                       # D.C. votes for mayor in 2026, not on a later year's maps
