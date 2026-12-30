"""The Settings page and its place in the gear menu."""
from fastapi.testclient import TestClient

from app.main import app


def test_settings_page_and_menu_order():
    page = TestClient(app).get("/settings")
    assert page.status_code == 200
    assert "<h1>Settings</h1>" in page.text
    assert 'content="noindex, follow"' in page.text
    menu = page.text.split('id="settings-menu"')[1]
    assert menu.index('id="remote-toggle-btn"') < menu.index('href="/settings"') < menu.index('href="/faq"')


def test_theme_choice_and_dark_stylesheet():
    client = TestClient(app)
    page = client.get("/settings").text
    assert 'data-theme-choice="light"' in page and 'data-theme-choice="dark"' in page
    assert page.index('href="/static/css/style.css') < page.index('href="/theme-dark.css')
    sheet = client.get("/theme-dark.css")
    assert sheet.status_code == 200 and sheet.headers["content-type"].startswith("text/css")
    assert ':where(html[data-theme="dark"]) .settings-menu {' in sheet.text
