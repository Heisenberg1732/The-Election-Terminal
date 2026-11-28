"""Pause recovery, grounded answer rendering and private account UI; simulated audio only."""

import json

from tests.browser.test_metternich import browser as browser, page as page, open_panel, command


def listen_with_panel_closed(page, pause="12"):
    open_panel(page)
    page.locator("#metternich-pause").select_option(pause)
    page.locator("#metternich-spoken").uncheck()
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts>0")
    page.locator("#metternich-close").click()
    page.evaluate('fakeRecognition.emit("Metternich")')
    page.wait_for_function('document.getElementById("metternich-status").textContent === "Listening for your request…"')
    page.wait_for_function("window.micStarts>1")


def sent_commands(page):
    sent = []
    page.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.url.endswith("/api/metternich/command") else None)
    return sent


def test_long_pause_combines_final_speech_fragments_before_navigation(page):
    sent = sent_commands(page)
    listen_with_panel_closed(page)
    page.clock.install()
    page.evaluate('fakeRecognition.emit("show the 2026")')
    page.clock.fast_forward(8000)
    assert sent == []
    page.evaluate('fakeRecognition.emit("South Carolina Senate results")')
    page.clock.fast_forward(9500)
    assert sent == []
    page.clock.fast_forward(3000)
    page.wait_for_function('currentStateFips === "45" && selectedRaceId === 1931', timeout=45000)
    assert sent[0]["text"] == "show the 2026 South Carolina Senate results"
    assert len(sent) == 1 and page.locator("#metternich-panel").is_hidden()


def test_recognition_restart_preserves_request_and_explicit_finish_sends_now(page):
    sent = sent_commands(page)
    listen_with_panel_closed(page)
    page.evaluate('fakeRecognition.emit("open")')
    starts = page.evaluate("window.micStarts")
    page.evaluate("fakeRecognition.onend()")
    page.wait_for_function("(starts) => window.micStarts>starts", arg=starts)
    page.evaluate('fakeRecognition.emit("the calendar, that\'s all")')
    page.locator("#calendar-overlay").wait_for(state="visible")
    assert sent[0]["text"] == "open the calendar,"
    assert len(sent) == 1


def test_interim_continuation_prevents_executing_an_earlier_fragment(page):
    sent = sent_commands(page)
    listen_with_panel_closed(page, "4")
    page.clock.install()
    page.evaluate('fakeRecognition.emit("open")')
    page.clock.fast_forward(3000)
    page.evaluate('fakeRecognition.emit("the cal",false)')
    page.clock.fast_forward(7000)
    assert sent == []
    page.evaluate('fakeRecognition.emit("the calendar, that\'s all")')
    page.locator("#calendar-overlay").wait_for(state="visible")
    assert len(sent) == 1 and "the cal the calendar" not in sent[0]["text"]


def test_manual_finish_waits_through_a_minute_of_silence(page):
    sent = sent_commands(page)
    listen_with_panel_closed(page, "0")
    page.clock.install()
    page.evaluate('fakeRecognition.emit("open the calendar")')
    page.clock.fast_forward(60000)
    assert sent == []
    page.evaluate('fakeRecognition.emit("that\'s all")')
    page.locator("#calendar-overlay").wait_for(state="visible")
    assert sent[0]["text"] == "open the calendar"


def test_question_answers_are_text_safe_and_follow_up_history_is_bounded(page):
    sent = []

    def answer(route):
        sent.append(json.loads(route.request.post_data))
        route.fulfill(
            status=200,
            json={
                "name": "Metternich",
                "message": "A sourced answer. <img src=x onerror=alert(1)>",
                "kind": "answer",
                "action": None,
                "choices": [],
                "model": "test-model",
                "sources": [{"url": "https://example.org/results", "title": "Official results"}, {"url": "javascript:alert(1)", "title": "Unsafe"}],
            },
        )

    page.route("**/api/metternich/command", answer)
    open_panel(page)
    page.locator("#metternich-spoken").uncheck()
    command(page, "Who won the previous election?")
    page.wait_for_function('document.getElementById("metternich-message").textContent.includes("A sourced answer")')
    assert page.locator("#metternich-message img").count() == 0
    assert page.locator("#metternich-sources a").count() == 1
    command(page, "What about Japan?")
    page.wait_for_function('document.getElementById("metternich-form").querySelector("button").disabled === false')
    assert len(sent) == 2 and len(sent[1]["history"]) == 2
    assert sent[0]["history"] == []


def test_api_key_field_is_cleared_after_connect_and_not_rendered_as_text(page):
    state = {"configured": False, "provider": "Anthropic", "model": "test-model", "can_configure": True}
    requests = []

    def route_account(route):
        if route.request.method == "POST":
            requests.append(json.loads(route.request.post_data))
            state["configured"] = True
        route.fulfill(status=200, json=state)

    page.route("**/api/metternich/account", route_account)
    page.reload(wait_until="domcontentloaded")
    open_panel(page)
    page.locator(".metternich-account summary").click()
    page.locator("#metternich-api-key").fill("sk-ant-test-not-a-real-key-12345")
    page.locator("#metternich-account-form button").click()
    page.wait_for_function('document.getElementById("metternich-account-status").textContent.startsWith("Connected")')
    assert page.locator("#metternich-api-key").input_value() == ""
    assert "sk-ant-test-not-a-real-key" not in page.locator("#metternich-panel").inner_text()
    assert len(requests) == 1


def test_long_answers_are_spoken_in_chunks_without_truncating_after_600_characters(page):
    speech = []

    def speech_route(route):
        speech.append(json.loads(route.request.post_data)["text"])
        route.fulfill(status=200, content_type="audio/wav", body=b"RIFFtest")

    message = " ".join(f"Sentence {i} gives a detailed explanation of result {i}." for i in range(25))
    page.route("**/api/metternich/speech", speech_route)
    page.route(
        "**/api/metternich/command",
        lambda route: route.fulfill(status=200, json={"name": "Metternich", "message": message, "kind": "answer", "action": None, "choices": [], "sources": [], "model": "test-model"}),
    )
    open_panel(page)
    command(page, "Explain these results")
    page.wait_for_function('document.getElementById("metternich-form").querySelector("button").disabled === false')
    assert len(speech) >= 3
    assert all(len(part) <= 450 for part in speech)
    assert " ".join(speech).split() == message.split()
