"""A country's own sidebar panels must be hidden unless its map is showing: one left out of style.css's hidden-by-default rule stays on screen over every other election (Wales's results over Spain)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PANELS = re.compile(r'id="([a-z0-9-]+(?:-candidate-list|-detail-panel|-office-toggle|-round-toggle|-map-toggle|-seats-panel))"')
US_PANELS = {"county-detail-panel", "state-office-toggle"}          # the United States' own, shown and hidden by its views


def test_every_country_panel_is_hidden_until_its_own_map_shows_it():
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8"), flags=re.S)
    hidden = set()
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(r"display\s*:\s*none", body):
            hidden.update(s.strip()[1:] for s in selectors.split(",") if re.fullmatch(r"#[a-z0-9-]+", s.strip()))
    ids = set(PANELS.findall(html)) - US_PANELS
    classed = {i for i in ids if re.search(rf'class="[^"]*\bhidden\b[^"]*"[^>]*id="{i}"|id="{i}"[^>]*class="[^"]*\bhidden\b', html)}
    assert len(ids) > 100
    assert sorted(ids - hidden - classed) == []
