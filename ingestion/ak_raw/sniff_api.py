"""Load a page with playwright and print all XHR/fetch network request URLs
seen, to discover the backend API a JS results viewer uses.
"""
import sys
from playwright.sync_api import sync_playwright

url = sys.argv[1]

seen = []

with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()

    def on_response(resp):
        ct = resp.headers.get("content-type", "")
        if "json" in ct or "api" in resp.url.lower():
            seen.append((resp.status, ct, resp.url))

    page.on("response", on_response)
    page.goto(url, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(3000)
    browser.close()

for s in seen:
    print(s)
