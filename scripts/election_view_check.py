"""Opens a country's election in a headless browser and takes the same pictures for any country, so a new map can be held side by side with the one it
copies: national view (with its sidebar text), a hover, the drill-down, a clicked locality's card, multiselect, Votes Left, back, the polls link, and a phone
upright and sideways. Needs the site running (default http://127.0.0.1:8765) and Chrome. It starts its own headless browser and closes only that.

Usage:
  python scripts/election_view_check.py GMB --like SRB --like-office PRESIDENT --out WORK_FOLDER
  python scripts/election_view_check.py GMB --out WORK --fake gambia_presidential_results.json=WORK/sim_counting.json     (serve a made-up count; never save one into app/static/data)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"
# Result paths currently on screen: anything on the map whose datum is an area and that has a country class.
PATHS = """() => [...document.querySelectorAll('svg.app-svg g.zoom-layer path[class$="-path"], svg.app-svg g.zoom-layer path[class*="-path "]')]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 3 && getComputedStyle(e).display !== 'none' && !e.classList.contains('world-country-path'); })"""
POINT = """(index) => { const list = (""" + PATHS + """)(); const found = [];
  for (const e of list) { const r = e.getBoundingClientRect();
    for (const fx of [.5,.35,.65,.2,.8]) { for (const fy of [.5,.35,.65]) { const x = r.x + r.width*fx, y = r.y + r.height*fy; if (document.elementFromPoint(x,y) === e) { found.push([x, y, r.width*r.height]); break; } }
      if (found.length && found[found.length-1][2] === r.width*r.height) break; } }
  found.sort((a,b) => b[2]-a[2]); return found[Math.min(index, found.length-1)] || null; }"""
RIGHT = "() => (document.querySelector('#county-panel') || document.body).innerText.slice(0, 1400)"
LEFT = "() => (document.querySelector('#race-selector') || document.body).innerText.slice(0, 900)"


def button(page, text):
    return page.locator("button:visible, a:visible", has_text=text)


def serve(body: bytes):
    """A route handler with one parameter: Playwright hands a second one (the request) to any handler that can take it, which would replace a default."""
    return lambda route: route.fulfill(status=200, content_type="application/json", body=body)


def run(browser, base: str, iso3: str, out: Path, fakes: dict[str, bytes], office: str | None = None, year: int | None = None) -> list[str]:
    errors: list[str] = []

    def open_page(**options):
        context = browser.new_context(bypass_csp=True, **options)       # the checks run script text inside the page
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        for name, body in fakes.items():
            page.route(f"**/{name}*", serve(body))
        page.goto(f"{base}/?country={iso3}" + (f"&year={year}" if year else ""), wait_until="domcontentloaded")
        page.wait_for_function(f"({PATHS})().length > 0", timeout=90000)
        page.wait_for_timeout(3500)
        if office:                                               # a country with several elections: pick the one being compared
            page.locator(f"[id$='-office-toggle'] button[data-office='{office}']:visible").first.click(timeout=5000)
            page.wait_for_timeout(3500)
        return page

    def shot(page, step):
        page.screenshot(path=str(out / f"{iso3}_{step}.png"))

    def step(name, action):
        try:
            action()
        except Exception as problem:                              # a step the map does not have is a finding, not the end of the check
            print(f"[{iso3}] {name}: NOT DONE ({str(problem).splitlines()[0][:160]})")

    page = open_page(viewport={"width": 1440, "height": 900})
    shot(page, "1_national")
    print(f"\n[{iso3}] title: {page.title()}\n[{iso3}] areas on the map: {page.evaluate(f'({PATHS})().length')}\n[{iso3}] RIGHT SIDEBAR:\n{page.evaluate(RIGHT)}")

    def hover():
        x, y, _ = page.evaluate(POINT, 0)
        page.mouse.move(x, y)
        page.wait_for_timeout(500)
        shot(page, "2_hover")

    def drill():
        x, y, _ = page.evaluate(POINT, 0)
        page.mouse.click(x, y)
        page.wait_for_timeout(3500)
        shot(page, "3_drilldown")
        print(f"[{iso3}] after a click, areas: {page.evaluate(f'({PATHS})().length')}\n[{iso3}] RIGHT:\n{page.evaluate(RIGHT)}")

    def locality():
        x, y, _ = page.evaluate(POINT, 0)
        page.mouse.click(x, y)
        page.wait_for_timeout(1500)
        shot(page, "4_locality")
        print(f"[{iso3}] LEFT after clicking a locality:\n{page.evaluate(LEFT)}")

    def multiselect():
        page.locator("#county-select-mode-toggle button[data-select-mode='multi']:visible").click(timeout=4000)
        for index in range(3):
            point = page.evaluate(POINT, index)
            page.mouse.click(point[0], point[1])
            page.wait_for_timeout(300)
        shot(page, "5_multiselect")

    def votes_left():
        page.locator("#color-mode-toggle [data-mode='VOTES_LEFT']:visible").click(timeout=4000)
        page.wait_for_timeout(800)
        shot(page, "6_votes_left")

    def back():
        button(page, "National Map").first.click(timeout=4000)
        page.wait_for_timeout(2500)
        shot(page, "7_back")
        button(page, "World Map").first.click(timeout=4000)
        page.wait_for_timeout(4000)
        shot(page, "8_world")

    for name, action in (("hover", hover), ("drill-down", drill), ("locality card", locality), ("multiselect", multiselect), ("Votes Left", votes_left), ("back buttons", back)):
        step(name, action)
    page.context.close()
    for name, size in (("9_phone_upright", (390, 844)), ("9_phone_sideways", (844, 390))):
        step(name, lambda: shot(open_page(viewport={"width": size[0], "height": size[1]}, is_mobile=True, has_touch=True, device_scale_factor=2), name))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso3")
    parser.add_argument("--like", help="ISO3 of the election being copied")
    parser.add_argument("--like-office", help="the office button to press on the reference first, e.g. PRESIDENT")
    parser.add_argument("--year", type=int, help="the world-map year of an election after this one, e.g. 2027 (for the first country only)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--fake", action="append", default=[], metavar="DATAFILE=PATH")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fakes = {name: Path(path).read_bytes() for name, path in (item.split("=", 1) for item in args.fake)}
    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=CHROME, headless=True)
        for iso3 in filter(None, (args.iso3, args.like)):
            errors = run(browser, args.base, iso3, out, fakes, args.like_office if iso3 == args.like else None, args.year if iso3 == args.iso3 else None)
            print(f"[{iso3}] page errors: {errors[:6] or 'none'}")
        browser.close()
    print(f"\nPictures in {out.resolve()}: compare each {args.iso3}_* with its counterpart.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
