"""The files fetched when the pointer rests on a country (static/js/country_preload.js) must be the site's own versioned files."""
import json
import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"


def recorded_table():
    text = (APP / "static" / "js" / "country_preload.js").read_text(encoding="utf-8")
    return json.loads(re.search(r"/\* recorded \*/(.*?)/\* end recorded \*/", text, re.S).group(1))


def test_every_listed_file_exists_and_has_a_version():
    versioned = (APP / "templates" / "map.html").read_text(encoding="utf-8")
    table = recorded_table()
    assert "CHE" in table["2027"] and "ESP" in table["2026"]
    for countries in table.values():
        for names in countries.values():
            for name in names:
                assert (APP / "static" / "data" / name).is_file(), name
                looped = re.match(r"(leg|pres|com)_", name)                # listed in map.html by a loop over the election manifests
                assert looped or f'"{name}"' in versioned, name            # without a version the browser would not keep it
                assert not name.startswith("navigation/"), name            # never the large boundary bundles


def test_the_page_loads_the_script():
    assert "js/country_preload.js" in (APP / "templates" / "map.html").read_text(encoding="utf-8")
