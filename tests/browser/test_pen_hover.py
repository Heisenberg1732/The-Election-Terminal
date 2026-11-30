import pytest
from tests.browser.test_metternich import browser as browser


def hover(page, x=0.6, y=0.4):
    page.evaluate(
        """([x,y])=>{
      const canvas=document.getElementById("pen-canvas"),r=canvas.getBoundingClientRect();
      canvas.dispatchEvent(new PointerEvent("pointermove",{bubbles:true,pointerId:42,pointerType:"pen",buttons:0,pressure:0,clientX:r.left+r.width*x,clientY:r.top+r.height*y}));
    }""",
        [x, y],
    )


@pytest.mark.parametrize("tool", ["pen", "eraser", "laser"])
def test_stylus_hover_without_enter_shows_preview_and_does_not_edit_ink(browser, server, tool):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(server + "/?office=MARGIN_MAP", wait_until="domcontentloaded")
        page.wait_for_function('nationalLayer.selectAll("path").size()>0')
        page.locator("#" + tool + "-tool-btn").click()
        page.evaluate('penStrokes=[{points:[[300,300],[400,400]],color:"#00c853"}];redrawPenCanvas();')
        hover(page)
        assert page.locator("#pen-cursor-dot").is_visible()
        if tool != "pen":
            assert tool in page.locator("#pen-cursor-dot").get_attribute("class")
        assert page.evaluate("penStrokes.length") == 1
        assert not page.evaluate("penDrawing")
        page.locator("#pen-canvas").dispatch_event("pointerleave", {"pointerType": "pen"})
        assert not page.locator("#pen-cursor-dot").is_visible()
        hover(page)
        assert page.locator("#pen-cursor-dot").is_visible()
        page.evaluate('window.dispatchEvent(new Event("blur"))')
        assert not page.locator("#pen-cursor-dot").is_visible()
        assert not errors
    finally:
        context.close()


def test_one_tool_is_always_selected_and_only_the_mouse_button_returns_to_the_mouse(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    try:
        page.goto(server + "/?office=MARGIN_MAP", wait_until="domcontentloaded")
        page.wait_for_function('nationalLayer.selectAll("path").size()>0')
        selected = """()=>[[...document.querySelectorAll('.map-tool-btn.active, .map-tool-btn[aria-pressed="true"]')].map(b=>b.id),
          document.getElementById('pen-canvas').classList.contains('active')]"""
        assert page.evaluate(selected) == [["mouse-tool-btn"], False]
        for tool in ("pen", "pen", "laser", "eraser", "eraser"):
            page.locator(f"#{tool}-tool-btn").click()
            assert page.evaluate(selected) == [[f"{tool}-tool-btn"], True]
        page.locator("#mouse-tool-btn").click()
        assert page.evaluate(selected) == [["mouse-tool-btn"], False]
        assert page.evaluate("currentPenTool") is None
    finally:
        context.close()


def test_stylus_hover_broadcasts_both_directions_without_losing_fullscreen(browser, server):
    dc = browser.new_context(viewport={"width": 1440, "height": 1000})
    cc = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True, is_mobile=True)
    try:
        display, controller = dc.new_page(), cc.new_page()
        errors = []
        for page in (display, controller):
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(server + "/?office=MARGIN_MAP", wait_until="domcontentloaded")
            page.wait_for_function('nationalLayer.selectAll("path").size()>0')
        display.locator("#settings-btn").click()
        display.locator("#remote-toggle-btn").click()
        display.wait_for_function('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')
        # A second device joins by the pairing link (the QR code), not by pressing the toggle.
        room = display.evaluate('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')
        controller.goto(server + "/?office=MARGIN_MAP&remote=" + room, wait_until="domcontentloaded")
        controller.wait_for_function('nationalLayer.selectAll("path").size()>0')
        controller.wait_for_function('sessionStorage.getItem("electionTerminalRemoteControlRoom")')
        display.wait_for_function("!document.getElementById('remote-qr-modal')", timeout=15000)      # the pairing dialog closes itself once the controller has joined
        display.locator("#fullscreen-btn").click()
        controller.locator("#laser-tool-btn").click()
        display.wait_for_function('document.getElementById("laser-tool-btn").classList.contains("active")')
        hover(controller, 0.7, 0.4)
        display.wait_for_function('!document.getElementById("pen-cursor-dot").classList.contains("hidden")')
        ratio = display.evaluate('parseFloat(document.getElementById("pen-cursor-dot").style.left)/dims().width')
        assert ratio == pytest.approx(0.7, abs=0.002)
        controller.locator("#pen-canvas").dispatch_event("pointerleave", {"pointerType": "pen"})
        display.wait_for_function('document.getElementById("pen-cursor-dot").classList.contains("hidden")')
        hover(display, 0.3, 0.6)
        controller.wait_for_function('Math.abs(parseFloat(document.getElementById("pen-cursor-dot").style.left)/dims().width-.3)<.002')
        assert display.evaluate("!!document.fullscreenElement")
        assert controller.evaluate("penStrokes.length") == 0
        assert display.evaluate("penStrokes.length") == 0
        assert not errors
    finally:
        dc.close()
        cc.close()
