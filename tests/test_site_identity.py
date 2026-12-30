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
    page = client.get("/").text
    head = page.split("</head>")[0]
    for tag in ('<meta name="description" content="Interactive election maps', '<meta property="og:description"', '<meta property="og:title"',
                '<meta property="og:image" content="https://theelectionterminal.com/static/images/app/share.png', '<link rel="canonical" href="https://theelectionterminal.com/">',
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


def test_a_search_result_pointing_inside_the_app_opens_the_current_home_page():
    client = TestClient(app)

    def visit(path, referer=None):
        return client.get(path, headers={"referer": referer} if referer else {}, follow_redirects=False)

    for referer in ("https://www.google.com/", "https://www.google.co.uk/", "https://duckduckgo.com/", "android-app://com.google.android.googlequicksearchbox/"):
        answer = visit("/?year=2027", referer)
        assert (answer.status_code, answer.headers["location"]) == (302, "/"), referer
    assert visit("/?country=USA&year=2027&utm_source=x", "https://www.bing.com/").headers["location"] == "/?utm_source=x"
    # The app's own links, shared links, bookmarks, the plain home page and ordinary tracking tags stay where they are.
    for path, referer in (("/?year=2027", None), ("/?year=2027", "https://theelectionterminal.com/"), ("/?year=2027", "https://notgoogle.example/"),
                          ("/", "https://www.google.com/"), ("/?gclid=abc", "https://www.google.com/")):
        assert visit(path, referer).status_code == 200, (path, referer)


def test_search_engines_are_told_which_pages_there_are():
    client = TestClient(app)
    assert "Sitemap: https://theelectionterminal.com/sitemap.xml" in client.get("/robots.txt").text
    sitemap = client.get("/sitemap.xml").text
    assert "/faq" not in sitemap
    for path in ("/", "/polls"):
        assert f"<loc>https://theelectionterminal.com{path}</loc>" in sitemap
        assert client.get(path).status_code == 200


def test_views_inside_the_home_page_are_not_listed_by_search_engines():
    client = TestClient(app)
    home = client.get("/").text.split("</head>")[0]
    assert '<link rel="canonical" href="https://theelectionterminal.com/">' in home and "noindex" not in home
    view = client.get("/?country=GMB").text.split("</head>")[0]
    assert '<meta name="robots" content="noindex, follow">' in view and 'rel="canonical"' not in view


def test_the_faq_is_not_a_search_result_and_a_listed_one_opens_the_main_screen():
    client = TestClient(app)
    head = client.get("/faq").text.split("</head>")[0]
    assert '<meta name="robots" content="noindex, follow">' in head and 'rel="canonical"' not in head
    answer = client.get("/faq", headers={"referer": "https://www.google.com/"}, follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (302, "/")
    # The site's own FAQ link still opens the FAQ.
    assert client.get("/faq", headers={"referer": "https://theelectionterminal.com/"}, follow_redirects=False).status_code == 200
