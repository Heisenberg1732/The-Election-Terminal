"""Record which versioned data files each country's map asks for, into app/static/js/country_preload.js (fetched when the pointer rests on the country).

Run against a running copy of the site, after adding a country or renaming its files:  python scripts/record_country_preload.py --base http://127.0.0.1:8000
"""
import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

TARGET = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "country_preload.js"
YEARS = (2026, 2027, 2028)
SKIP = ("navigation/", "world_countries.geojson", "world_lakes.geojson", "election_backgrounds.json")   # prepared boundary bundles, and what the world map already holds
IDS = """(y) => { const own = y === 2026 ? [...new Set([...WORLD_2026_COUNTRIES, ...Object.keys(WORLD_2026_SHELLS)])] : Object.keys(WORLD_YEAR_COUNTRIES[y] || {});
  return own.filter(i => [...document.querySelectorAll('#map svg.app-svg g.world-layer path')].some(n => n.__data__?.id === i)).sort(); }"""
CLICK = "(iso) => [...document.querySelectorAll('#map svg.app-svg g.world-layer path')].find(n => n.__data__?.id === iso).dispatchEvent(new MouseEvent('click', {bubbles: true}))"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    base = parser.parse_args().base.rstrip("/")
    table: dict[str, dict[str, list[str]]] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        def open_home(year):
            context = browser.new_context(viewport={"width": 1280, "height": 720})    # a fresh one each time: nothing already cached
            context.route("**/*google*", lambda route: route.abort())
            page = context.new_page()
            page.goto(base + "/", wait_until="load")
            page.wait_for_timeout(1500)
            page.evaluate("(y) => { if (worldYear !== y) setWorldYear(y); }", year)
            page.wait_for_timeout(1200)
            return context, page

        for year in YEARS:
            context, page = open_home(year)
            countries = page.evaluate(IDS, year)
            context.close()
            for iso in countries:
                context, page = open_home(year)
                asked = []
                page.on("request", lambda request: asked.append((request.url, request.headers.get("cache-control", ""))))
                page.evaluate(CLICK, iso)
                page.wait_for_timeout(2500)
                versioned = set(page.evaluate("Object.keys(window.STATIC_DATA_VERSIONS)"))
                names = []
                for url, cache_control in asked:
                    path = urlsplit(url).path
                    if not path.startswith("/static/data/") or "no-cache" in cache_control:   # a file asked for afresh every time cannot be fetched ahead
                        continue
                    name = path[len("/static/data/"):]
                    if name in versioned and not name.startswith(SKIP) and name not in names:
                        names.append(name)
                if names:
                    table.setdefault(str(year), {})[iso] = names
                print(year, iso, len(names), flush=True)
                context.close()
        browser.close()
    text = TARGET.read_text(encoding="utf-8")
    block = "/* recorded */ " + json.dumps(table, separators=(",", ":")) + " /* end recorded */"
    TARGET.write_text(re.sub(r"/\* recorded \*/.*?/\* end recorded \*/", lambda _: block, text, flags=re.S), encoding="utf-8", newline="\n")
    print({year: len(rows) for year, rows in table.items()})


if __name__ == "__main__":
    main()
