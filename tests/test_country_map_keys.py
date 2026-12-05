"""Every country map must have a Map Key (static/js/country_key.js): a provider for each `activeCountryMap` value."""
import re
from pathlib import Path

JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js"


def test_every_country_map_has_a_key_provider():
    app = "".join(p.read_text(encoding="utf-8") for p in sorted(JS.glob("*.js")))     # a country map may live in its own file
    key = (JS / "country_key.js").read_text(encoding="utf-8")
    maps = set(re.findall(r'activeCountryMap = "([a-z]+)"', app))
    providers = set(re.findall(r"^    ([a-z]+): \(\) =>", key, re.M))
    assert len(maps) >= 30
    assert maps - providers == set(), f"country maps without a Map Key provider: {sorted(maps - providers)}"
