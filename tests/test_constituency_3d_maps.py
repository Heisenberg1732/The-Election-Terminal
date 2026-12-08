"""Owner, 2026-12-07: the 3D Population Map on the parliamentary maps that open into constituencies and smaller areas; no ballot line on a list that is not yet settled."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/static/css/style.css").read_text(encoding="utf-8")


def test_the_map_type_switch_is_on_each_constituency_map():
    for rule in (".hungary-mode.hungary-election-selected", ".sweden-mode.sweden-election-selected", ".denmark-mode.denmark-election-selected",
                 ".latvia-mode.latvia-election-selected", ".bulgaria-mode.bulgaria-election-selected", ".germany-mode:not(.germany-states-view)",
                 ".canada-mode.canada-province-selected"):
        assert f"{rule} #map-type-toggle" in CSS, rule


def test_no_list_says_the_ballot_is_unconfirmed():
    for script in (ROOT / "app/static/js").glob("*.js"):
        assert "Official ballot not confirmed" not in script.read_text(encoding="utf-8"), script.name
