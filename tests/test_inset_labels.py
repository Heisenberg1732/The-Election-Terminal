"""Every inset map carries a small grey caption (like France's overseas departments)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")

INSET_SVGS = [
    "spain-ceuta-svg", "spain-melilla-svg", "spain-laspalmas-svg", "spain-santacruz-svg",
    "denmark-faroe-svg", "denmark-greenland-svg",
    "angola-abroad-svg",
]


def test_every_corner_inset_card_has_a_caption():
    for sid in INSET_SVGS:
        assert re.search(rf'<svg id="{sid}"></svg>\s*<div class="inset-box-label">[^<]+</div>', HTML), sid
    assert re.search(r'japan-okinawa-outlying-svg"></svg>\s*<div class="inset-box-label">Okinawa</div>', HTML)


def test_france_overseas_insets_are_captioned_and_us_insets_are_not():
    assert "france-inset-label" in JS
    dc = JS.split("function syncDcInset")[1].split("function ")[0]
    assert "District of Columbia" not in dc and "map-inset-label" not in dc                      # DC inset: no caption
    assert "renderNationalInsetLabels" not in JS and "us-inset-label" not in JS                  # Alaska / Hawaii: none


def test_presidential_insets_are_part_of_the_map_like_frances():
    """Peru/Colombia/Brazil/Portugal/Costa Rica/El Salvador: every inset is drawn inside the zoom layer (captioned frame),
    not as a floating corner card, so it zooms with the map and is never hidden."""
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert "function renderBakedInsets" in JS and ".baked-inset-frame" in css
    for layer, labels in {
        "peruLayer": ["Overseas"], "colombiaLayer": ["Overseas", "San Andrés y Providencia"], "brazilLayer": ["Overseas"],
        "portugalLayer": ["Overseas (Estrangeiro)"], "costaRicaLayer": ["Overseas (Extranjero)", "Isla del Coco"],
        "elsalvadorLayer": ["Overseas"],
    }.items():
        call = re.search(rf"renderBakedInsets\({layer}, insetColumn\.boxes, \[(.*?)\]\);", JS, re.S)
        assert call, layer
        for label in labels:
            assert label in call.group(1), (layer, label)
    for old in ("peru-overseas-inset", "brazil-overseas-inset", "colombia-overseas-panel", "portugal-overseas-panel",
                "costarica-overseas-panel", "elsalvador-overseas-inset"):
        assert old not in HTML and old not in JS, old
    for old in (".peru-overseas-inset", ".brazil-overseas-inset", ".colombia-overseas-panel", ".portugal-overseas-panel",
                ".costarica-overseas-panel", ".elsalvador-overseas-inset"):
        assert old not in css, old


def test_parliamentary_insets_and_seat_lists_ride_on_the_map():
    """Overseas-constituency insets and national seat lists live in #map-widget-layer, whose transform follows the zoom
    transform, instead of hiding once the map is zoomed."""
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    layer = HTML.split('id="map-widget-layer"')[1].split("</aside>")[0].split('<aside class="county-panel"')[0]
    for wid in ("spain-overseas-panel", "algeria-overseas-panel", "denmark-overseas-panel",
                "japan-okinawa-inset", "malta-gender-corrective-seats-panel", "thailand-partylist-seats-panel",
                "nepal-partylist-seats-panel", "germany-partylist-seats-panel", "sweden-leveling-seats-panel",
                "morocco-partylist-seats-panel", "russia-partylist-seats-panel", "nz-partylist-panel",
                "angola-national-seats-panel", "angola-abroad-panel"):
        assert f'id="{wid}"' in layer, wid
    assert "mapWidgetLayerEl.style.transform" in JS
    assert "map-zoomed .spain-overseas-panel" not in css and "map-zoomed #thailand-partylist-seats-panel" not in css


def test_denmark_bornholm_inset_and_grid_layout():
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert 'id="denmark-bornholm-svg"' in HTML and "renderDenmarkBornholmInset" in JS
    assert "f.id !== DENMARK_BORNHOLM_ID" in JS                       # the main map is fit to Denmark without Bornholm
    assert re.search(r"\.denmark-overseas-insets \{\s*display: flex;", css)   # one row: the insets can never overlap each other
    assert "grid-template-columns: repeat(14, 1fr)" in css                   # the leveling-seat array runs the full width of that row
