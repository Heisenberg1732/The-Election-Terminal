"""Stage 5 (A06/A07), fast static guards; the behaviour itself is exercised in a real browser by tests/browser/test_stage5_navigation_races.py."""
import re
from pathlib import Path

JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
HANDLER = re.compile(r"^document\.querySelectorAll\('#(?P<key>[a-z]+)-office-toggle button\[data-office=\"[A-Z_]+\"\]'\)\.forEach\(\(btn\) => \{\n(?P<body>.*?)\n\}\);\n", re.M | re.S)


def test_every_country_election_button_checks_the_view_is_still_current_before_painting():
    handlers = list(HANDLER.finditer(JS))
    assert len(handlers) >= 25              # 26 until Vietnam was removed from the system (2026-11-18)
    for m in handlers:
        key, body = m.group("key"), m.group("body")
        if ".then(" in body:
            # The U.K.'s buttons ask ukElectionShowing, which checks countryViewCurrent("uk") and that this election is still the one chosen.
            assert f'countryViewCurrent("{key}")' in body or (key == "uk" and "ukElectionShowing(" in body), key


def test_country_layers_are_never_left_visible_while_inactive():
    assert "new MutationObserver((records) => records.forEach((r) => enforceCountryLayerOwnership(r.target)))" in JS


def test_same_race_results_use_request_ordering():
    body = JS[JS.index("function fetchRaceResults"): JS.index("function fetchRaceResults") + 1500]
    assert "requestSeq !== raceResultsRequestSeq" in body
