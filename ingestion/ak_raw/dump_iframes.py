import sys
from playwright.sync_api import sync_playwright

url = sys.argv[1]

with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()
    page.goto(url, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(3000)
    for f in page.frames:
        print("FRAME:", f.url)
    html = page.content()
    with open("dump.html", "w", encoding="utf-8") as fh:
        fh.write(html)
    browser.close()
