"""Rhode Island's general-election candidates carry the party spelling "DEMOCRAT" (and names like "John F. Reed (DEM)"): the map must colour them blue and must not print the party twice."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")


def _table(name: str) -> str:
    start = JS.index(f"const {name} = {{")
    return JS[start: JS.index("\n};", start)]


@pytest.mark.parametrize("table", ["PARTY_COLORS", "PARTY_RGB"])
def test_every_major_party_spelling_the_data_uses_has_a_colour(table):
    body = _table(table)
    for spelling in ("DEM", "DEMOCRATIC", "DEMOCRAT", "REP", "REPUBLICAN"):
        assert re.search(rf"^\s*{spelling}:", body, re.M), f"{table} has no {spelling}: that party's counties would be drawn in the neutral gray"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_party_already_in_the_ballot_name_is_not_printed_twice():
    a = JS.index("function abbreviateParty(")
    b = JS.index("function shouldShowPartyLabel(")
    script = JS[a:b] + """
const label = (name, party, show = true) => partyLabelAfterName({name, party}, show);
console.log(JSON.stringify([
  label("John F. Reed (DEM)", "DEMOCRAT"),
  label("Raymond T. McKay (REP)", "REPUBLICAN"),
  label("Michael Bahry (Ind)", "IND"),
  label("Jack Reed", "DEM"),
  label("Seth Magaziner", "Democratic"),
  label("Jane Doe (Jr.)", "REP"),
  label("Jack Reed", "DEM", false),
  label("Yes", "YES"),
]));
"""
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out == ["", "", "", " (DEM)", " (DEM)", " (REP)", "", ""]
