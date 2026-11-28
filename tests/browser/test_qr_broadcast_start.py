"""Broadcast role selection must show the pairing QR on hybrid laptops."""
import pytest
from playwright.sync_api import sync_playwright


@pytest.mark.parametrize("hybrid", [False, True])
def test_start_and_resume_display_show_qr(server, hybrid):
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe"
        )
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            if hybrid:
                page.add_init_script("""
                    const nativeMatchMedia = window.matchMedia.bind(window);
                    window.matchMedia = query => {
                        const media = nativeMatchMedia(query);
                        if (['(pointer: coarse)', '(hover: none)',
                             '(any-hover: hover)', '(any-pointer: fine)'].includes(query)) {
                            Object.defineProperty(media, 'matches', {value: true});
                        }
                        return media;
                    };
                """)
            page.goto(server + "/faq", wait_until="domcontentloaded")
            page.wait_for_function("typeof toggleRemoteBroadcast === 'function'")
            page.evaluate("toggleRemoteBroadcast()")
            page.locator("#remote-qr-modal svg").wait_for(timeout=10000)
            room = page.evaluate("sessionStorage.getItem('electionTerminalRemoteDisplayRoom')")
            assert room
            page.get_by_role("button", name="Close", exact=True).click()
            page.evaluate("toggleRemoteBroadcast(); toggleRemoteBroadcast()")
            page.locator("#remote-qr-modal svg").wait_for(timeout=10000)
            assert page.evaluate("sessionStorage.getItem('electionTerminalRemoteDisplayRoom')") == room
            assert not errors
        finally:
            browser.close()


def test_touch_only_start_also_shows_qr(server):
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe"
        )
        try:
            page = browser.new_page(user_agent="Mozilla/5.0 (Linux; Android 14; Tablet)")
            page.add_init_script("""
                const nativeMatchMedia = window.matchMedia.bind(window);
                window.matchMedia = query => {
                    const media = nativeMatchMedia(query);
                    if (['(pointer: coarse)', '(hover: none)'].includes(query)) {
                        Object.defineProperty(media, 'matches', {value: true});
                    } else if (['(any-hover: hover)', '(any-pointer: fine)'].includes(query)) {
                        Object.defineProperty(media, 'matches', {value: false});
                    }
                    return media;
                };
            """)
            discoveries = []
            page.route("**/api/remote/rooms", lambda route: (
                discoveries.append(route.request.url), route.fulfill(json={"rooms": []})
            ))
            page.goto(server + "/faq", wait_until="domcontentloaded")
            page.wait_for_function("typeof toggleRemoteBroadcast === 'function'")
            page.evaluate("toggleRemoteBroadcast()")
            page.locator("#remote-qr-modal svg").wait_for(timeout=10000)
            assert not discoveries
            assert page.evaluate("sessionStorage.getItem('electionTerminalRemoteDisplayRoom')")
        finally:
            browser.close()
