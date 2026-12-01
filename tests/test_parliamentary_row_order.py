"""A parliamentary party row shows its seats line above its votes line in every view (owner's experiment, 2026-12-02). Only the display order changes (CSS `order`): the
markup still lists votes first, so selectors and screen readers see what they always saw."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
GATE = ".candidate-row:has(> .parl-votes):has(> :is(.parl-seats, .seat-line))"


def test_the_seats_line_is_displayed_above_the_votes_line_then_the_bar():
    assert f"{GATE} > :is(.parl-seats, .seat-line) {{ order: 1; }}" in CSS
    assert f"{GATE} > .parl-votes {{ order: 2; }}" in CSS
    assert f"{GATE} > .candidate-row-bar {{ order: 3; }}" in CSS
    assert f"{GATE} > :not(:first-child) {{ order: 4; }}" in CSS               # anything else a row carries stays under its bar
    assert CSS.index(f"{GATE} > :not(:first-child)") < CSS.index(f"{GATE} > :is(.parl-seats, .seat-line)")      # equal weight: the later rules win


def test_the_shared_row_still_writes_votes_first():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "rightText: votesLine, note: seatsLine" in js and 'rightClass: " parl-votes", noteClass: " parl-seats"' in js
