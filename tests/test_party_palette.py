"""U.S. party colours in both themes (static/js/party_palette.js, owner 2026-12-18) and their dark-mode counterparts in the derived stylesheet (app/services/dark_theme.py)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services import dark_theme

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "app" / "static" / "js" / "party_palette.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


def node(expression: str):
    script = f"const P = require({json.dumps(str(MODULE))}); const D = P.build(true); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)


@needs_node
def test_third_parties_have_their_own_colours_and_other_independents_are_grey():
    c = node("P.colors")
    assert node("[P.hexFor('LIB',''), P.hexFor('Libertarian','Jo Jorgensen'), P.hexFor('GRN',''), P.hexFor('Pacific Green','')]") == [c["LIB"], c["LIB"], c["GRN"], c["GRN"]]
    assert len({c["DEM"], c["REP"], c["LIB"], c["GRN"], c["MAJOR_IND"], c["IND"]}) == 6
    for party in ("IND", "Independent", "Unaffiliated", "No Party Preference", "NPP", "Write-In", "U.S. Taxpayers", "Forward", ""):
        assert node(f"P.hexFor({json.dumps(party)}, 'Some Candidate')") == c["IND"], party


@needs_node
@pytest.mark.parametrize("name", ["Dan Osborn", "Seth Bodnar", "Brian Bengs", "Todd Achilles", "Rick Bennett", "dan osborn", "Dan Osborn (Ind)"])
def test_named_major_independents_share_one_purple(name):
    assert node(f"[P.hexFor('IND', {json.dumps(name)}), P.hexFor('Independent', {json.dumps(name)})]") == [node("P.colors.MAJOR_IND")] * 2


@needs_node
def test_a_major_independents_name_never_recolours_a_democrat_or_republican():
    assert node("[P.hexFor('DEM', 'Dan Osborn'), P.hexFor('REP', 'Dan Osborn')]") == [node("P.colors.DEM"), node("P.colors.REP")]


@needs_node
def test_every_spelling_of_the_two_big_parties():
    assert node("['DEM','Democratic','Democrat','Dem'].map(p => P.key(p))") == ["DEM"] * 4
    assert node("['REP','Republican','Rep'].map(p => P.key(p))") == ["REP"] * 3


def _luminance(hex_color: str) -> float:
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


@needs_node
def test_dark_mode_colours_are_readable_on_the_dark_page_and_stay_their_colour():
    page = _luminance("#14161f")
    dark = node("D.colors")
    flips = node("D.flip")
    for name in ("DEM", "REP", "LIB", "GRN", "MAJOR_IND", "IND"):
        assert (_luminance(dark[name]) + 0.05) / (page + 0.05) >= 3.0, name
    for family, hue_ok in (("DEM", lambda r, g, b: b > r and b > g), ("REP", lambda r, g, b: r > g and r > b), ("OTHER", lambda r, g, b: r > g and b > g)):
        r, g, b = (int(flips[family][i:i + 2], 16) for i in (1, 3, 5))
        assert hue_ok(r, g, b), family                          # a flip is still blue, red, purple
        assert (_luminance(flips[family]) + 0.05) / (page + 0.05) >= 2.4, family     # and not near-black
    r, g, b = (int(dark["DEM"][i:i + 2], 16) for i in (1, 3, 5))
    assert b > r and b > g
    r, g, b = (int(dark["REP"][i:i + 2], 16) for i in (1, 3, 5))
    assert r > g and r > b


@needs_node
def test_light_mode_keeps_the_original_blue_red_and_flip_shades():
    assert node("[P.colors.DEM, P.colors.REP, P.flip.DEM, P.flip.REP]") == ["#2166ac", "#b2182b", "#053061", "#67001f"]


@needs_node
def test_dark_stylesheet_uses_the_scripts_dark_party_colours():
    light = node("P.colors")
    dark = node("D.colors")
    for key in ("DEM", "REP", "MAJOR_IND", "LIB", "GRN"):
        assert dark_theme.PARTY_DARK[light[key].lower()] == dark[key].lower(), key
        for role in ("surface", "fill", "stroke", "line"):
            assert dark_theme.dark_color(light[key], role) == dark[key].lower()


def test_winner_row_highlight_is_stronger_in_dark_mode():
    css = dark_theme.stylesheet(dark_theme.version())
    assert ".candidate-row.winner { background-image: linear-gradient(var(--winner-bg" in css
    assert css.count("var(--winner-bg") >= 8                                      # the party colour laid down four times
