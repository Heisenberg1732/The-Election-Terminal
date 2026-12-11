"""A broadcast display's Hide/Show arrows are passed to the controller (remote_sync.js PANEL_TOGGLES, remote_guard.PANEL_TOGGLE_IDS)."""
from pathlib import Path

import pytest

from app.services import remote_guard as guard

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "app/templates/map.html").read_text(encoding="utf-8") + (ROOT / "app/static/js/country_key.js").read_text(encoding="utf-8")


def test_every_arrow_may_be_pressed_and_exists_on_the_page():
    for button in guard.PANEL_TOGGLE_IDS:
        assert guard.validate_display_message({"type": "panel-toggle", "id": button})
        assert f'id="{button}"' in PAGE


def test_the_script_and_the_server_name_the_same_arrows():
    script = (ROOT / "app/static/js/remote_sync.js").read_text(encoding="utf-8")
    block = script.split("const PANEL_TOGGLES = new Map([", 1)[1].split("]);", 1)[0]
    for button in guard.PANEL_TOGGLE_IDS:
        assert f'"{button}"' in block or f'"{button.removesuffix("-seats-toggle")}"' in block


@pytest.mark.parametrize("message", [
    {"type": "panel-toggle"}, {"type": "panel-toggle", "id": "fullscreen-btn"}, {"type": "panel-toggle", "id": ["map-tools-toggle-btn"]},
    {"type": "panel-toggle", "id": "map-tools-toggle-btn", "path": "/"},
])
def test_nothing_else_can_be_pressed(message):
    assert not guard.validate_display_message(message)


def test_only_a_display_sends_it():
    assert not guard.validate_control_message({"type": "panel-toggle", "id": "map-tools-toggle-btn"})
