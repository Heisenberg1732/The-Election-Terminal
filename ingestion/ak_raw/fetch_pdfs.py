"""Download Alaska Division of Elections result PDFs using a real browser
(Playwright/Chromium) to get past the elections.alaska.gov AWS WAF JS
challenge, which blocks plain requests/urllib GETs (returns HTTP 202 with
an empty JS-challenge page for GET, though HEAD oddly passes).
"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_DIR = Path(__file__).parent

URLS = {
    "02GENR_results.pdf": "https://www.elections.alaska.gov/results/02GENR/data/results.pdf",
    "04GENR_results.pdf": "https://www.elections.alaska.gov/results/04GENR/data/results.pdf",
    "06GENR_results.pdf": "https://www.elections.alaska.gov/results/06GENR/data/results.pdf",
    "08GENR_results.pdf": "https://www.elections.alaska.gov/results/08GENR/data/results.pdf",
    "10GENR_results.pdf": "https://www.elections.alaska.gov/results/10GENR/data/results.pdf",
}


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            ignore_https_errors=True,
        )
        page = context.new_page()

        # Visit the site's homepage first to let the WAF JS challenge run
        # and set its clearance cookie, then fetch each PDF via an
        # in-browser request so the cookie is attached.
        page.goto("https://www.elections.alaska.gov/", wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(3000)

        for fname, url in URLS.items():
            out_path = OUT_DIR / fname
            resp = context.request.get(url)
            print(fname, resp.status, len(resp.body()) if resp.ok else "N/A")
            if resp.ok and resp.headers.get("content-type", "").startswith("application/pdf"):
                out_path.write_bytes(resp.body())
                print("  saved", out_path, out_path.stat().st_size, "bytes")
            else:
                print("  SKIPPED (not a pdf / not ok)", resp.headers.get("content-type"))

        browser.close()


if __name__ == "__main__":
    main()
