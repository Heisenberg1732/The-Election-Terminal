"""What search engines and shared links show for the site: base.html's head and the logo pictures in static/images/app."""
import struct
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

APP = Path(__file__).resolve().parents[1] / "app"


def png_size(name: str) -> tuple[int, int]:
    data = (APP / "static" / "images" / "app" / name).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_pictures_are_square_and_large_enough():
    assert png_size("share.png") == (1200, 1200)
    for name, side in (("favicon-48.png", 48), ("favicon-96.png", 96), ("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        assert png_size(name) == (side, side)


def test_pages_describe_themselves_for_search_and_link_previews():
    client = TestClient(app)
    page = client.get("/faq").text
    head = page.split("</head>")[0]
    for tag in ('<meta name="description" content="Interactive election maps', '<meta property="og:description"', '<meta property="og:title"',
                '<meta property="og:image" content="https://theelectionterminal.com/static/images/app/share.png', '<link rel="canonical" href="https://theelectionterminal.com/faq">',
                '<link rel="icon" href="/favicon.ico"'):
        assert tag in head, tag
    icon = client.get("/favicon.ico")
    assert icon.status_code == 200 and icon.content[:4] == b"\x00\x00\x01\x00"


def test_menus_and_headlines_cannot_become_the_search_snippet():
    client = TestClient(app)
    home = client.get("/").text
    assert '<div class="topbar-contents" data-nosnippet>' in home
    assert '<div id="ticker-bar" class="ticker-bar" data-nosnippet>' in home
    assert '<div class="app-layout" id="app-layout" data-nosnippet>' in home


def test_views_inside_the_home_page_are_not_listed_by_search_engines():
    client = TestClient(app)
    home = client.get("/").text.split("</head>")[0]
    assert '<link rel="canonical" href="https://theelectionterminal.com/">' in home and "noindex" not in home
    view = client.get("/?country=GMB").text.split("</head>")[0]
    assert '<meta name="robots" content="noindex, follow">' in view and 'rel="canonical"' not in view
